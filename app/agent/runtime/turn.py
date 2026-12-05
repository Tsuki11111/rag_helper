"""一轮对话的执行骨架（HTTP / gRPC / CLI 共用）。

`run_main_agent`（`main_agent.py`）只做身份校验与路由，具体分支在这里：
输入护栏 / 敏感主题 / 表单回传 / 普通问答；普通问答再拆「跑一轮」与「收尾落库」。
"""
import time
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage

from app.agent.common.events import build_turn_result
from app.agent.context import (
    TurnContext,
    close_collectors,
    merge_forms,
    open_collectors,
)
from app.agent.memory.anchors import load_prior_answer, save_prior_answer
from app.agent.memory.session import build_messages, safe_save
from app.agent.runtime.answer_reconcile import (
    _merge_products,
    _merge_sub_images,
    _reconcile_reply_images,
    _reconcile_reply_products,
)
from app.agent.runtime.forms import dispatch_form_result
from app.agent.runtime.grounding import ground_reply
from app.agent.runtime.stream_consumer import (
    PausedByUser as _PausedByUser,
    consume_stream as _consume_stream,
    last_reply as _last_reply,
)
from app.agent.runtime.trace_labels import TRACE_MAIN_AGENT as _TRACE_MAIN_AGENT
from app.agent.tools.product_kb.product_resolver import resolve_product
from app.clients.mongo_history_clients import get_recent_messages
from app.clients.mongo_run_clients import save_query_run
from app.conf.budget_config import budget_config
from app.conf.minio_config import normalize_image_url
from app.core.input_guard import INPUT_GUARD_ANSWER
from app.core.logger import logger
from app.core.safety_guard import SENSITIVE_REFUSAL_ANSWER
from app.core.tool_context import reset_tool_context, set_tool_context
from app.core.usage_tracker import usage_context
from app.utils.task_utils import (
    clear_active_run,
    is_stop_requested,
    set_active_run,
)

NODE_NAME = "main_agent"


@dataclass
class _TurnContext:
    """一轮对话的不可变输入 + 事件出口（拆掉 run_main_agent 的 11 个参数）。"""

    session_id: str
    message: str
    run_id: str
    emit: object
    tenant_id: str = None
    user_id: str = None
    on_usage: object = None
    enable_web_search: bool = True
    capture_evidence: bool = False
    tool_ticket: str = ""
    stream_output: bool = False
    trace_events: list = field(default_factory=list)


def _run_guard_branch(ctx: _TurnContext, guard_reason: str) -> dict:
    """输入护栏命中：拒答、不调模型，仍写用户消息与固定回答。"""
    logger.warning(f"[{NODE_NAME}] 输入护栏命中（{guard_reason}），拒答、不调模型")
    safe_save(ctx.session_id, "user", ctx.message, user_id=ctx.user_id,
               tenant_id=ctx.tenant_id)
    safe_save(ctx.session_id, "assistant", INPUT_GUARD_ANSWER,
               user_id=ctx.user_id, tenant_id=ctx.tenant_id)
    ctx.emit({"type": "final", "text": INPUT_GUARD_ANSWER})
    save_query_run({
        "trace_id": ctx.run_id, "segment": "start", "session_id": ctx.session_id,
        "tenant_id": ctx.tenant_id or "", "question": ctx.message, "outcome": "blocked",
        "answer_chars": len(INPUT_GUARD_ANSWER), "sub_outcomes": [],
        "done_list": [], "degraded_list": [], "ts": time.time(),
    })
    return build_turn_result(
        outcome="blocked", run_id=ctx.run_id, reply=INPUT_GUARD_ANSWER)


def _run_safety_branch(ctx: _TurnContext, reason: str) -> dict:
    """敏感主题命中：固定拒答、不派发 RAG 子图，结局记 rejected。

    与输入护栏的 ``blocked`` 区分：这里不是注入攻击，而是业务上不回答的政策主题。
    """
    logger.warning(f"[{NODE_NAME}] 敏感主题命中（{reason}），拒答且不派发 RAG 子图")
    safe_save(ctx.session_id, "user", ctx.message, user_id=ctx.user_id,
               tenant_id=ctx.tenant_id)
    safe_save(ctx.session_id, "assistant", SENSITIVE_REFUSAL_ANSWER,
               user_id=ctx.user_id, tenant_id=ctx.tenant_id)
    ctx.emit({"type": "final", "text": SENSITIVE_REFUSAL_ANSWER})
    save_query_run({
        "trace_id": ctx.run_id, "segment": "start", "session_id": ctx.session_id,
        "tenant_id": ctx.tenant_id or "", "question": ctx.message, "outcome": "rejected",
        "answer_chars": len(SENSITIVE_REFUSAL_ANSWER), "sub_outcomes": [],
        "done_list": [], "degraded_list": [], "ts": time.time(),
    })
    return build_turn_result(
        outcome="rejected", run_id=ctx.run_id, reply=SENSITIVE_REFUSAL_ANSWER)


def _run_form_branch(ctx: _TurnContext, form_result: dict) -> dict:
    """表单回传：按 form_type 直接调工具，不跑主 agent、不烧模型。"""
    fid = str((form_result or {}).get("form_id") or "").strip()
    values = (form_result or {}).get("values") or {}
    history_raw = get_recent_messages(ctx.session_id, limit=50, user_id=ctx.user_id)
    # 表单回传也要走 Java 工具回调（prepare_refund / 改地址），票据必须先进 ContextVar
    tool_token = set_tool_context(ctx.tool_ticket, ctx.user_id)
    try:
        dispatch = dispatch_form_result(fid, values, history_raw)
    finally:
        reset_tool_context(tool_token)
    reply = dispatch.get("answer") or "表单处理失败，请重新发起一次。"
    kind = dispatch.get("kind") or "invalid"
    ok = bool(dispatch.get("ok"))
    # 只有工具真正成功才消费表单；失败时保留，用户可原样重新提交
    consumed = fid if ok and kind == "dispatched" else ""
    user_text = (ctx.message or "").strip() or "（提交表单）"
    ctx.emit({"type": "step", "kind": "form", "agent": _TRACE_MAIN_AGENT,
              "detail": "整理表单信息"})
    safe_save(ctx.session_id, "user", user_text, user_id=ctx.user_id,
               tenant_id=ctx.tenant_id)
    safe_save(ctx.session_id, "assistant", reply,
               trace=[{"kind": "form", "agent": _TRACE_MAIN_AGENT,
                       "detail": "整理表单信息"}],
               form_result_for=consumed,
               user_id=ctx.user_id, tenant_id=ctx.tenant_id)
    ctx.emit({"type": "final", "text": reply, "images": [], "products": [], "forms": []})
    save_query_run({
        "trace_id": ctx.run_id, "segment": "start", "session_id": ctx.session_id,
        "tenant_id": ctx.tenant_id or "", "question": user_text,
        "outcome": "answered" if ok else "error",
        "answer_chars": len(reply), "form_result": {"form_id": fid, "kind": kind},
        "sub_outcomes": [], "done_list": [],
        "degraded_list": [] if ok else [f"form:{kind}"],
        "ts": time.time(),
    })
    return build_turn_result(outcome="answered", run_id=ctx.run_id, reply=reply)


def _find_history_product(messages: list) -> dict:
    """
    从真实会话历史里找最近一个能确认的产品主体（不读工具 query 里的自然语言推断）。

    只看用户消息、从最近一条往前找；最后一条是当前问题，跳过。用 product_resolver
    而不是型号正则，纯中文产品名（如「万用表RS-12」）也能命中。
    """
    user_texts = []
    for m in messages or []:
        if isinstance(m, HumanMessage):
            text = str(m.content or "").strip()
            if text:
                user_texts.append(text)
    for text in reversed(user_texts[:-1]):
        try:
            resolved = resolve_product(text)
        except Exception as e:
            logger.warning(f"[{NODE_NAME}] 解析历史产品失败（跳过）：{type(e).__name__}: {e}")
            continue
        if resolved.get("status") == "confirmed" and resolved.get("item_names"):
            return {
                "item_name": resolved["item_names"][0],
                "target_model": resolved.get("target_model") or "",
                "manual_id": resolved.get("manual_id") or "",
                "source_question": text[:200],
            }
    return {}


def _grounding_user_text(messages: list) -> str:
    """终稿接地用的用户侧事实来源：最近几轮用户原话 + 本轮问题。

    只看本轮会把「上一轮用户给的订单号/型号」当成无依据而删掉；多轮复述是
    正常客服场景。工具台账仍以本轮为准，这里只补用户亲口说过的事实。
    """
    texts = [
        str(m.content or "").strip()
        for m in messages
        if isinstance(m, HumanMessage) and str(m.content or "").strip()
    ]
    return "\n".join(texts[-5:])[-4000:]


def _aggregate_sub_evidence(sub_outcomes: list) -> tuple:
    """
    合并多次派发的证据：chunk_id 去重保序，累计 local/web/total。

    返回 `(topk_chunk_ids, topk_local, topk_web, topk_total)`；chunk_id 用字符串存
    （P0 的既有约定，便于和 gold 做集合比对）。
    """
    ids = []
    seen = set()
    local = web = total = 0
    for item in sub_outcomes or []:
        if not isinstance(item, dict):
            continue
        for cid in item.get("topk_chunk_ids") or []:
            key = str(cid)
            if key not in seen:
                seen.add(key)
                ids.append(key)
        local += int(item.get("topk_local") or 0)
        web += int(item.get("topk_web") or 0)
        total += int(item.get("topk_total") or 0)
    if not total:
        total = local + web
    return ids, local, web, total


def _strip_sub_outcome_evidence(sub_outcomes: list) -> list:
    """运行记录里不存证据正文（评测通过返回值拿），避免把切片正文写进 query_runs"""
    return [{k: v for k, v in item.items() if k != "evidence"}
            for item in (sub_outcomes or []) if isinstance(item, dict)]


def _has_checkpointer(agent) -> bool:
    """编译图是否接了 saver（测试里的假 agent 没有该属性）。"""
    return getattr(agent, "checkpointer", None) is not None


def _prepare_agent_input(agent, session_id: str, messages: list) -> list:
    """本轮真正送给 agent 的消息。

    - 无 checkpointer：整段历史 + 本轮问题（旧行为）；
    - 有 checkpointer：只送本轮问题，历史由 thread 状态维护；
      首次接入（或旧会话没有检查点）时用 `chat_message` 最近历史播种一次。
    """
    if not _has_checkpointer(agent):
        return messages
    config = {"configurable": {"thread_id": session_id}}
    prior = []
    try:
        state = agent.get_state(config)
        prior = list((getattr(state, "values", None) or {}).get("messages") or [])
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 读取会话检查点失败（按首次接入处理）：{e}")
    if not prior and len(messages) > 1:
        try:
            agent.update_state(config, {"messages": messages[:-1]})
        except Exception as e:
            logger.warning(f"[{NODE_NAME}] 播种会话检查点失败（本轮只带问题）：{e}")
    return [messages[-1]]


def _reply_since(messages: list, question: str) -> int:
    """终稿扫描起点：找到本轮用户原话之后的位置。

    摘要中间件可能压缩历史，不能再用 `len(输入)` 推算；从后往前找最后一条
    内容等于本轮问题的 HumanMessage。找不到时退回 0（取最后一条 AI 文本）。
    """
    target = (question or "").strip()
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, HumanMessage) and str(message.content or "").strip() == target:
            return index + 1
    return 0


def _execute_turn(ctx: _TurnContext, messages: list, t0: float, agent) -> dict:
    """跑一轮主 agent：暂停登记、子图收集器、整轮归因/预算、流消费。"""
    reply, error_msg, outcome = "", "", "answered"
    fact_ledger = [{"tool": "user", "content": ctx.message or ""}]
    grounding_meta: dict = {}
    collected_forms: list = []   # 本轮下发的表单：必须在 finally 复位收集器**之前**取走
    collectors = open_collectors()
    turn_context = TurnContext(
        enable_web_search=ctx.enable_web_search,
        user_question=ctx.message or "",
        # 上一轮产品主体：从真实会话历史解析，供续问补主体（纯中文名也覆盖）
        history_product=_find_history_product(messages),
        # 重复提问：取同一会话内该问题的**首次**回答做一致性参考（没有则为空）
        prior_answer=load_prior_answer(ctx.session_id, ctx.message or ""),
        capture_evidence=ctx.capture_evidence,
    )
    input_messages = _prepare_agent_input(agent, ctx.session_id, messages)
    tool_token = set_tool_context(ctx.tool_ticket, ctx.user_id)
    set_active_run(ctx.session_id, ctx.run_id)
    try:
        with usage_context(trace_id=ctx.run_id, session_id=ctx.session_id,
                           tenant_id=ctx.tenant_id, node=NODE_NAME,
                           on_usage=ctx.on_usage, user_id=ctx.user_id,
                           wall_clock_budget=budget_config.query_wall_clock_budget,
                           token_budget=budget_config.query_token_budget,
                           # 整轮起点：子图复用父 acc，但墙钟预算仍以整轮 t0 为基准
                           turn_started_at=t0) as acc:
            try:
                final_messages = _consume_stream(
                    agent, input_messages, ctx.emit,
                    deadline=t0 + budget_config.query_wall_clock_budget,
                    stop_check=lambda: is_stop_requested(ctx.session_id),
                    stream_output=ctx.stream_output,
                    context=turn_context,
                    thread_id=ctx.session_id,
                    fact_ledger=fact_ledger)
                reply = _last_reply(final_messages,
                                    since=_reply_since(final_messages, ctx.message))
                if not reply:
                    outcome, error_msg = "error", "主 agent 没有产出回复"
                # 终稿接地校验：只在这一轮确实有用户可见回复时跑；校验/修复都在
                # 本轮 usage_context 内，调用会入账并受整轮预算约束。
                if reply and outcome == "answered":
                    try:
                        reply, grounding_meta = ground_reply(
                            reply, fact_ledger, _grounding_user_text(messages))
                    except Exception as e:
                        # 校验器自身异常绝不能把能答的题拖成错误（fail-open）
                        logger.warning(
                            f"[{NODE_NAME}] 终稿接地校验异常（保留原文）："
                            f"{type(e).__name__}: {e}")
                        grounding_meta = {"error": f"{type(e).__name__}: {e}"}
                # 表单收集器在这里取走（下面 finally 会复位 ContextVar，复位后就读不到了）
                collected_forms = merge_forms(collectors.forms)
            except _PausedByUser:
                outcome = "paused"
                logger.info(f"[{NODE_NAME}] 本轮被用户暂停（run={ctx.run_id}）")
            except Exception as e:
                outcome = "error"
                error_msg = f"{type(e).__name__}: {e}"
                logger.error(f"[{NODE_NAME}] 本轮执行失败：{error_msg}", exc_info=True)
                ctx.emit({"type": "error", "detail": error_msg})
    finally:
        clear_active_run(ctx.session_id, ctx.run_id)
        reset_tool_context(tool_token)
        close_collectors(collectors)
    return {"reply": reply, "outcome": outcome, "error_msg": error_msg,
            "forms": collected_forms, "sub_outcomes": collectors.sub_outcomes,
            "sub_images": collectors.sub_images, "sub_products": collectors.product_cards,
            "acc": acc, "grounding": grounding_meta}


def _finalize_turn(ctx: _TurnContext, turn: dict) -> dict:
    """落库 + 收尾事件 + 运行记录（暂停轮不存半截回复 —— 本轮作废）。

    子图派发过、且全部判 no_match 的轮次，顶层结局提升为 no_match ——
    知识缺口报表读的是 `query_runs.outcome`（2026-12-04 决策）。
    """
    reply = turn["reply"]
    outcome = turn["outcome"]
    error_msg = turn["error_msg"]
    sub_outcomes = turn["sub_outcomes"]
    # 子图判定「一条参考都没有」时提升为顶层结局：知识缺口报表读的是
    # `query_runs.outcome`，只把 no_match 留在 sub_outcomes 里等于没记录
    # （2026-12-04 决策）。只提升正常作答、且**全部**派发都是 no_match 的轮次：
    # 有一次检索答上了就说明知识库有这块内容；暂停/错误保持原结局。
    if outcome == "answered" and sub_outcomes and all(
            isinstance(o, dict) and o.get("outcome") == "no_match"
            for o in sub_outcomes):
        outcome = "no_match"
    grounding = turn.get("grounding") or {}
    # 图片 URL 统一按当前 MINIO_PUBLIC_ENDPOINT 重写：知识库导入时固化的主机名
    # 可能在部署换 IP 后失效，但对象路径不变（见 minio_config.normalize_image_url）
    images = [
        {**img, "url": normalize_image_url(img.get("url") or "")}
        for img in _merge_sub_images(turn["sub_images"]) if isinstance(img, dict)
    ]
    products = _reconcile_reply_products(reply, _merge_products(turn["sub_products"]))
    forms = turn["forms"]
    web_only = any(bool(o.get("web_only")) for o in sub_outcomes if isinstance(o, dict))
    topk_ids, topk_local, topk_web, topk_total = _aggregate_sub_evidence(sub_outcomes)
    # 转述对账（2026-10-14）：检索侧对齐还不够，主 agent 改写句子时会漏掉部分
    # 「如图 N」—— 按**最终回复**的引用再裁一次图、重编号（见 _reconcile_reply_images）。
    # 多次派发两轮编号空间不同、按编号对不上，跳过（留给将来：让编号带轮次前缀）
    if images:
        if len(sub_outcomes) > 1:
            logger.warning(
                f"[{NODE_NAME}] 本轮派发过 {len(sub_outcomes)} 次 product-kb，"
                f"图卡跳过转述对账（编号可能对不上，见 HANDOFF §3.48）")
        else:
            reply, images = _reconcile_reply_images(reply, images)
    if outcome == "paused":
        ctx.emit({"type": "paused", "detail": "本轮已被暂停"})
    else:
        if reply:
            # 回复连配图、商品卡、表单与**执行流**一起存档：重开历史能还原答案与过程（M5.1）
            safe_save(ctx.session_id, "assistant", reply, images=images, products=products,
                       forms=forms, trace=ctx.trace_events,
                       user_id=ctx.user_id, tenant_id=ctx.tenant_id)
            # 首次回答写入锚点（SETNX：后续轮次只读不覆盖），
            # 同一问题再问时用它核对口径，避免多轮滚动传答案造成的漂移
            if outcome == "answered":
                save_prior_answer(ctx.session_id, ctx.message or "", reply)
        ctx.emit({"type": "final", "text": reply, "images": images,
                  "products": products, "forms": forms, "web_only": web_only})
    acc = turn["acc"]
    save_query_run({
        "trace_id": ctx.run_id, "segment": "start", "session_id": ctx.session_id,
        "tenant_id": ctx.tenant_id or "", "question": ctx.message, "rewritten_query": "",
        "item_names": [], "enable_web_search": bool(ctx.enable_web_search), "is_stream": True,
        "outcome": outcome, "error": error_msg,
        "answer_chars": len(reply), "images_count": len(images),
        "products_count": len(products), "web_only": web_only,
        "topk_total": topk_total, "topk_local": topk_local, "topk_web": topk_web,
        "topk_chunk_ids": topk_ids,
        "sub_outcomes": _strip_sub_outcome_evidence(sub_outcomes),
        "grounding": grounding,
        "done_list": [], "degraded_list": [],
        "usage": acc.summary(), "ts": time.time(),
    })
    return build_turn_result(
        outcome=outcome, run_id=ctx.run_id, reply=reply, error=error_msg,
        usage_text=acc.text(), usage=acc.summary(), images=images,
        products=products, forms=forms, web_only=web_only,
        sub_outcomes=sub_outcomes, grounding=grounding)


def _run_conversation(ctx: _TurnContext, agent) -> dict:
    """普通问答路径：读历史 → 落用户消息 → 跑主 agent → 收尾。"""
    messages = build_messages(ctx.session_id, ctx.user_id, ctx.message)
    # 用户消息先落库（哪怕这轮随后失败，历史里也看得见问了什么）
    safe_save(ctx.session_id, "user", ctx.message, user_id=ctx.user_id,
               tenant_id=ctx.tenant_id)
    # 跑一轮（暂停登记 + 子图收集器 + 整轮归因/预算）
    t0 = time.time()
    turn = _execute_turn(ctx, messages, t0, agent)
    return _finalize_turn(ctx, turn)
