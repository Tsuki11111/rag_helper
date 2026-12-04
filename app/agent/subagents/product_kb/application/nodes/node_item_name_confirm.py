"""
产品确认节点 (node_item_name_confirm)

节点作用：判断用户问的是**哪个产品**，以便定位到对应手册。

流程（2026-11-16 实体链接改造）：
1. LLM 只做 query 改写（代词消解），不再让模型从 catalog 里挑产品名
2. 产品身份交给 product_resolver：别名/型号/部件映射 + BM25 候选
3. confirmed → 写入 state 继续检索；candidates → 候选卡片结束本轮；
   none → NO_MATCH_ANSWER 按 no_match 结束；缺规格 → 询问规格。

**子图不读写会话历史**（无状态化收尾，2026-10-12）：历史归主 agent，
本轮上下文由主 agent 在 task 描述里携带。
"""
import json
import re
import sys
import unicodedata
from typing import Any, Dict, List

from langchain.messages import HumanMessage, SystemMessage

from app.core.load_prompt import load_prompt
from app.core.error_policy import (
    CONTENT_REJECTED_ANSWER,
    degrade,
    is_content_rejected,
)
from app.core.input_guard import INPUT_GUARD_ANSWER, check_user_input
from app.core.retry import invoke_with_retry
from app.core.logger import logger
from app.lm.lm_utils import get_llm_client
from app.agent.subagents.product_kb.domain.outcome import SERVICE_UNAVAILABLE_ANSWER
from app.agent.subagents.product_kb.domain.state import QueryGraphState
from app.agent.subagents.product_kb.application.product_resolver import (
    ResolvedProduct,
    resolve_product,
)
from app.utils.task_utils import add_running_task, add_done_task

# 节点名，与 main_graph.py 中 add_node 注册的名称保持一致，用于日志前缀
NODE_NAME = "node_item_name_confirm"

# 认不出产品时的提示语（有候选时由调用方展示给用户）
CLARIFY_QUESTION = "「{query}」没能锁定到具体产品，你想问的是下面哪一个？"
# 连近似候选都没有时的固定答复：未知产品直接按 no_match 结束，不再伪装成「等用户确认」
NO_MATCH_ANSWER = "抱歉，没有找到与该问题匹配的产品资料。你可以确认一下产品名称或型号，或换个说法再问。"


# 型号识别：字母开头 + 2~4 位数字（`HAK 180` / `Z35` / `hl3040` / `RS-12` / `CB304n`）。
# 纯中文产品名（如只写「烫金机」）不在守卫范围，那部分交给 prompt 约束。
_MODEL_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,6}[\s\-]?\d{2,4}[A-Za-z0-9]*(?![A-Za-z0-9])")


def _model_tokens(text: str) -> List[str]:
    """抽出文本里出现的产品型号（只认字母+数字形态，避免把普通词当型号）"""
    return [m.group(0).strip() for m in _MODEL_TOKEN_RE.finditer(text or "")]


def _keep_history_subject(rewritten_query: str, query: str, history_text: str) -> str:
    """
    改写结果丢了历史里的产品型号时，把型号原样补回句首（纯函数，离线可测）

    规则（三条，任一不满足就不改）：
    1. 当前问题自己写了型号 → 不干预（用户显式指定的产品优先，见 D21）
    2. 历史里没有型号 → 不干预（没有可搬的东西）
    3. 改写结果已含历史型号 → 不干预（模型自己保住了）

    :return: 处理后的改写问题；只做「从历史原文搬运型号」，不猜产品、不补品牌
    """
    rewritten = (rewritten_query or "").strip()
    if not rewritten:
        return rewritten
    if _model_tokens(query):
        return rewritten
    history_models = _model_tokens(history_text)
    if not history_models:
        return rewritten
    norm = lambda t: unicodedata.normalize("NFKC", t).casefold()
    if {norm(t) for t in _model_tokens(rewritten)} & {norm(t) for t in history_models}:
        return rewritten
    # 历史里最后一次出现的型号最贴近当前轮
    return f"{history_models[-1]} {rewritten}"


def _history_product_subject(history_product: Dict[str, Any]) -> str:
    """结构化历史产品主体的检索用写法：优先型号，其次标准名（纯中文名也可用）"""
    if not isinstance(history_product, dict):
        return ""
    return str(history_product.get("target_model")
               or history_product.get("item_name") or "").strip()


def _with_history_product(rewritten_query: str, history_product: Dict[str, Any],
                          current_status: str = "none") -> str:
    """
    当前问题没有锁定产品时，把上一轮的真实产品主体前置到检索问题。

    只在当前问题 `resolve_product` 返回 none 时生效；当前问题已确认产品或出现候选，
    说明用户可能在问新产品/存在歧义，不能拿历史产品覆盖。
    """
    if current_status != "none":
        return rewritten_query
    subject = _history_product_subject(history_product)
    if not subject:
        return rewritten_query
    if subject.casefold() in (rewritten_query or "").casefold():
        return rewritten_query
    return f"{subject} {rewritten_query}"


def _history_subject_hint(rewritten_query: str, query: str, history_text: str) -> str:
    """
    当前问题没有型号时，从主 agent 的任务描述里补回历史产品型号。

    与 `_keep_history_subject` 的区别：这里**不要求**出现代词或改写发生变化，
    覆盖「怎么进行烫金」这类省略主语的续问。只在当前问题自身没有型号时生效；
    用户显式写了型号就一律以当前问题为准。
    """
    if _model_tokens(rewritten_query):
        return rewritten_query
    return _keep_history_subject(rewritten_query, query, history_text)


def _rewrite_resolution_wins(original: Dict[str, Any], rewritten: Dict[str, Any]) -> bool:
    """
    改写结果是否该覆盖原话的解析结果（纯函数，离线可测）

    只在两种情况同时成立时为真：原话没锁到型号（部件映射/模糊/无命中），
    且改写结果给出**显式型号命中**。原话已经是型号命中时一律保留原话 ——
    用户说的产品不能被模型改写出来的产品替换（D21、D28）。
    """
    if original.get("provenance") == "model":
        return False
    return rewritten.get("provenance") == "model" and rewritten.get("status") == "confirmed"


def step_3_rewrite_query(query: str, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    步骤 3: 只做 query 改写（代词消解）

    产品身份不在这里决定：LLM 不再看 catalog、也不再输出 item_names。
    下游由 product_resolver 用别名/型号/部件映射 + BM25 做实体链接。

    :return: {"rewritten_query": "..."}；失败时回退为原问题。
        被模型服务内容审核拒绝时额外带 `"rejected": True`，由入口决定短路
    """
    function_name = sys._getframe().f_code.co_name
    fallback = {"rewritten_query": query}

    # 拼历史为「角色: 内容」的文本，供 LLM 做指代消解
    history_text = "".join(f"{m.get('role', '')}: {m.get('text', '')}\n" for m in history)

    try:
        # temperature=0：改写结果是检索输入，同一问题必须稳定
        client = get_llm_client(json_mode=True, temperature=0)
        prompt = load_prompt("rewrite_query", history_text=history_text, query=query)
        messages = [
            SystemMessage(content=load_prompt("rewrite_query_system").strip()),
            HumanMessage(content=prompt),
        ]
        response = invoke_with_retry(client, messages, "改写问题")
        content = (response.content or "").strip()

        # 兜底：部分模型仍会用 ```json 包裹
        if content.startswith("```"):
            content = content.replace("```json", "").replace("```", "").strip()

        result = json.loads(content)
        if not result.get("rewritten_query"):
            result["rewritten_query"] = query
        # 规则守卫：模型丢了历史里的产品型号时补回来（多轮指代最常见的失败，
        # 丢了型号就会退化成部件名，下游只能反问型号）
        kept = _keep_history_subject(result.get("rewritten_query") or "", query, history_text)
        if kept != result.get("rewritten_query"):
            logger.warning(
                f"[{NODE_NAME}] [{function_name}] 改写丢了历史产品主体，已补回："
                f"{result.get('rewritten_query')!r} → {kept!r}"
            )
        result["rewritten_query"] = kept

        logger.info(
            f"[{NODE_NAME}] [{function_name}] LLM改写完成："
            f"rewritten_query={result['rewritten_query']!r}"
        )
        return result

    except Exception as e:
        # LLM 失败或 JSON 解析失败都退化为原问题，保证流程不中断。
        # 内容审核拒绝要多带一个 `rejected` 标记：它不是「改写失败」而是模型服务合规拒答，
        # 入口看到就短路给用户一句人话。
        result = degrade(NODE_NAME, "LLM 改写问题", fallback, e)
        if is_content_rejected(e):
            return {**result, "rejected": True}
        return result


def _align_result_from_resolved(resolved: ResolvedProduct) -> Dict[str, Any]:
    """把 resolver 结果翻译成 step_6 的对齐结果（唯一一处键名转换）。

    - `item_names` → `confirmed_item_names`：沿用既有键名，step_6 与 3 个测试文件
      都按它断言；
    - `corrections` 由本节点维护（当前恒为空），不来自 resolver；
    - 其余字段一一对应，缺省值在这里补齐。
    """
    return {
        "status": resolved.get("status") or "none",
        "confirmed_item_names": resolved.get("item_names") or [],
        "manual_id": resolved.get("manual_id") or "",
        "target_model": resolved.get("target_model") or "",
        "candidates": resolved.get("candidates") or [],
        "near": resolved.get("near") or [],
        "corrections": {},
        "variant_options": resolved.get("variant_options") or [],
        "needs_variant": bool(resolved.get("needs_variant")),
    }


def step_6_check_confirmation(
    align_result: Dict[str, Any],
    session_id: str,
    rewritten_query: str,
    original_query: str,
) -> Dict[str, Any]:
    """
    步骤 6: 按对齐结果决定流程走向

    分支 A 有确认产品：回填 state，继续检索
    分支 B 有候选：置 `need_confirm`、把候选写进 `state['clarify']`，**本轮就此结束**
    —— 由调用方去问用户（无状态化后不再图内中断）。
    分支 C 连候选都没有：写固定 `NO_MATCH_ANSWER` 结束，按 no_match 处理 ——
    未知产品不该伪装成「等用户确认」，否则 outcome 会误判成 waiting_user。

    另外修正一处不一致：step3 的 rewritten_query 是基于 LLM 当时提取的名字写的，
    若 step5 把名字对齐成了标准名（如 "HAK" → "Brother HAK 180 烫金机"），
    就把改写问题里的旧名换成标准名，避免后续检索用错名字。

    :return: 供 LangGraph 合并进 state 的字段字典
    """
    function_name = sys._getframe().f_code.co_name
    status = align_result.get("status") or "none"
    confirmed = align_result.get("confirmed_item_names") or []
    manual_id = align_result.get("manual_id") or ""
    target_model = align_result.get("target_model") or ""
    candidates = align_result.get("candidates") or []
    near = align_result.get("near") or []
    corrections = align_result.get("corrections") or {}

    # 用对齐后的标准名替换改写问题里的旧名
    for old, new in corrections.items():
        if old in rewritten_query:
            rewritten_query = rewritten_query.replace(old, new)
    if corrections:
        logger.info(f"[{NODE_NAME}] [{function_name}] 改写问题已同步纠正：{rewritten_query!r}")

    # 依赖不可用：没有真正完成实体解析，不能按「目录里没这个产品」结束
    if status == "unavailable":
        logger.warning(
            f"[{NODE_NAME}] [{function_name}] 产品目录不可用，本轮按服务故障结束")
        return {
            "item_names": [],
            "rewritten_query": rewritten_query,
            "answer": SERVICE_UNAVAILABLE_ANSWER,
        }

    # 分支 A：确认了产品，继续走检索；但部件命中的产品可能还缺规格
    # （例如「烫金膜盒」只指向 HAK180，全幅/半幅步骤不同）。先问规格，
    # 不要直接拿通用步骤作答，也不要让模型自己猜。
    variant_options = align_result.get("variant_options") or []
    if confirmed and align_result.get("needs_variant"):
        question = f"您用的是{'还是'.join(variant_options)}？"
        logger.info(f"[{NODE_NAME}] [{function_name}] 产品已确认但缺规格：{confirmed}，"
                    f"询问 {variant_options}")
        return {
            "item_names": [],
            "manual_id": manual_id,
            "target_model": target_model,
            "rewritten_query": rewritten_query,
            "need_confirm": True,
            "clarify": {
                "question": question,
                "options": [],
                "allow_custom": True,
            },
        }

    if confirmed:
        logger.info(f"[{NODE_NAME}] [{function_name}] 分支A：已确认产品 {confirmed}")
        return {
            "item_names": confirmed,
            "manual_id": manual_id,
            "target_model": target_model,
            "rewritten_query": rewritten_query,
            "answer": "",   # 清空，避免残留答案让条件边误判为「已有答案」
        }

    # 分支 C：连候选都没有 —— 未知产品直接结束，按 no_match 处理。
    # 不再置 need_confirm，避免把「查无产品」误记成 waiting_user。
    options = [{**c, "near": False} for c in candidates] + [{**c, "near": True} for c in near]
    if not options:
        logger.info(
            f"[{NODE_NAME}] [{function_name}] 无候选产品，按 no_match 直接结束："
            f"{original_query!r}"
        )
        return {
            "item_names": [],
            "rewritten_query": rewritten_query,
            "answer": NO_MATCH_ANSWER,
        }

    # 分支 B：有候选（≥0.6 排前面，近似项 <0.6 标 near 让前端区别显示）—— 交给调用方问用户
    question = CLARIFY_QUESTION.format(query=original_query)
    logger.info(
        f"[{NODE_NAME}] [{function_name}] 认不出产品，转去询问用户："
        f"候选{len(candidates)}个、近似{len(near)}个"
    )
    return {
        "item_names": [],
        "rewritten_query": rewritten_query,
        "need_confirm": True,
        "clarify": {
            "question": question,
            "options": options,
            "allow_custom": True,
        },
    }


def node_item_name_confirm(state: QueryGraphState) -> QueryGraphState:
    """
    节点入口：串联 7 个步骤

    :param state: 需包含 session_id / original_query / is_stream
    :return: 更新的字段（item_names / rewritten_query / answer / history）
    """
    function_name = sys._getframe().f_code.co_name
    logger.info(f"[{NODE_NAME}] [{function_name}] 开始处理")
    session_id = state["session_id"]
    original_query = state.get("original_query", "")
    is_stream = state.get("is_stream", False)
    add_running_task(session_id, function_name, is_stream)

    # 会话历史归主 agent（无状态化收尾，2026-10-12）：子图不读不写 chat_message，
    # 本轮上下文由主 agent 在 task 描述里携带 —— history 恒为空，防未来误用
    history: List[Dict[str, Any]] = []

    # ★ 输入护栏（纵深第二层，见 app/core/input_guard.py；第一层在主 agent 入口）：
    # 问题里像在「给模型下指令」（伪造的 role 结构、`<|...|>` 特殊 token、越狱模板）
    # 就直接拒答 —— **连提取那一次模型调用都不发**。
    # 历史存档归主 agent（无状态化），这里不再写库
    guard_reason = check_user_input(original_query)
    if guard_reason:
        logger.warning(
            f"[{NODE_NAME}] [{function_name}] 输入护栏命中（{guard_reason}），"
            f"跳过全部模型调用、直接拒答"
        )
        guarded: Dict[str, Any] = {
            "item_names": [],
            "rewritten_query": original_query,
            "answer": INPUT_GUARD_ANSWER,
        }
        add_done_task(session_id, function_name, is_stream)
        return guarded

    # 本轮用户原话优先；主 agent 透传的 original_query 可能是带上下文的 task 描述。
    # 产品实体链接只认用户原话，避免把 task 里被推断出的产品当成用户说的。
    user_question = (state.get("user_question") or "").strip() or original_query

    # 3. LLM 只改写问题，不再提取/裁决产品名
    extract_res = step_3_rewrite_query(user_question, history)
    rewritten_query = extract_res.get("rewritten_query") or user_question
    rejected = bool(extract_res.get("rejected"))
    history_product = state.get("history_product") or {}
    current_resolved = None
    # 结构化历史主体优先：主 agent 从真实会话历史解析出的产品，不采信 task 描述的推断。
    if not rejected and history_product and not _model_tokens(rewritten_query):
        current_resolved = resolve_product(user_question, context=original_query)
        hinted = _with_history_product(
            rewritten_query, history_product, current_resolved.get("status", "none"))
        if hinted != rewritten_query:
            logger.warning(
                f"[{NODE_NAME}] [{function_name}] 续问缺产品主体，从历史产品补回："
                f"{rewritten_query!r} → {hinted!r}"
            )
            rewritten_query = hinted
    # 兼容旧路径：主 agent 没给结构化主体时，仍可从 task 描述搬型号（只认型号形态）。
    if (not rejected and not history_product
            and not _model_tokens(rewritten_query)):
        hinted = _history_subject_hint(rewritten_query, user_question, original_query)
        if hinted != rewritten_query:
            logger.warning(
                f"[{NODE_NAME}] [{function_name}] 续问缺产品主体，从任务描述补回："
                f"{rewritten_query!r} → {hinted!r}"
            )
            rewritten_query = hinted

    # 4. 产品身份：别名/型号/部件映射 + BM25，不再走 LLM 选 catalog
    align_result: Dict[str, Any] = {}
    if rejected:
        # 内容审核拒绝：**本轮到此为止**，别再往下检索 —— 检索回来的东西照样递不到用户手里，
        # 生成节点的 LLM 调用会被同样拒一次，最后只剩一顿空答案
        logger.info(f"[{NODE_NAME}] [{function_name}] 提问被模型服务内容审核拒绝，跳过检索")
    else:
        # 规格追问（“全幅/半幅”）需要上一轮上下文兜底，但上下文只在该短回答时参与，
        # 避免把 task 描述里被推断出的产品重新带进来。
        resolved = current_resolved or resolve_product(user_question, context=original_query)
        # 用户原话是代词（「那它怎么装？」）时，原话里根本没有产品可认：
        # 改写结果已按历史补全了主体，只有当它给出**显式型号命中**才采信 —— 型号比
        # 部件映射确定（D21），也比「反问全幅/半幅」更接近用户本意。原话自带型号时不走这条
        # （先判 provenance 再决定要不要多花一次解析，正常提问不会被拖慢）。
        if (resolved.get("status") != "unavailable"
                and resolved.get("provenance") != "model"
                and rewritten_query != user_question):
            retried = resolve_product(rewritten_query, context=original_query)
            if _rewrite_resolution_wins(resolved, retried):
                logger.info(
                    f"[{NODE_NAME}] [{function_name}] 原话无法锁定产品（provenance="
                    f"{resolved.get('provenance')!r}），改用改写结果的显式型号："
                    f"{retried.get('target_model') or retried.get('item_names')}"
                )
                resolved = retried
        align_result = _align_result_from_resolved(resolved)
        logger.info(
            f"[{NODE_NAME}] [{function_name}] 产品解析：status={resolved.get('status')}，"
            f"确认={align_result['confirmed_item_names']}，"
            f"候选={[c.get('item_name') for c in align_result['candidates']]}，"
            f"缺规格={align_result['needs_variant']}"
        )

    # 5. 按解析结果决定分支；被拒绝时不走分支判断，直接置 answer 让条件边短路到输出节点
    if rejected:
        updates: Dict[str, Any] = {
            "item_names": [],
            "rewritten_query": rewritten_query,
            "answer": CONTENT_REJECTED_ANSWER,
        }
    else:
        updates = step_6_check_confirmation(
            align_result, session_id, rewritten_query, user_question,
        )

    # 持久化已随无状态化退役（2026-10-12）：历史归主 agent，子图不写库。
    # 旧注记保留一条教训：Mongo 文档（`_id` 是 ObjectId）**不能塞进 state** ——
    # 检查点走 msgpack 序列化，ObjectId 不是可序列化类型，会话一有历史整轮就报错。
    # 要往下游传什么，只传纯标量。

    add_done_task(session_id, function_name, is_stream)
    logger.info(
        f"[{NODE_NAME}] [{function_name}] 处理结束："
        f"item_names={updates.get('item_names')}，"
        f"是否直接出答案={bool(updates.get('answer'))}，"
        f"是否要问用户={bool(updates.get('need_confirm'))}"
    )
    return updates
