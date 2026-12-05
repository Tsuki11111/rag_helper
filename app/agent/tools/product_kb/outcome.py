"""
RAG 子图的「结果解读」：结局口径 + 候选兜底文案

（2026-10-12 M4-T3 从 query_service 搬来，搬运本身零改动、仅换了家）
为什么在这里：这些是**对检索图产出物**的解读，随图走；主 agent 的适配层
（`_rag_task`）要用它们算子图结局、拼候选文案 —— 留在服务层会造成
main_agent ↔ query_service 的循环依赖。
"""
from app.core.error_policy import CONTENT_REJECTED_ANSWER
from app.core.input_guard import INPUT_GUARD_ANSWER

# ── 本轮结局（运行记录 query_runs 的核心字段）──
# `waiting_user` 不在 evaluation-plan 最初列的五个值里：图因缺信息**把候选带回来**时
# （2026-10-11 无状态化前是「中断挂起、等用户选」，现在是「直接结束、候选交调用方」——
# 这一段同样是终点，用户不接着问就没有下文），归进另外五个里任何一个都是说谎。
OUTCOME_ANSWERED = "answered"
OUTCOME_NO_MATCH = "no_match"
OUTCOME_REJECTED = "rejected"
OUTCOME_BLOCKED = "blocked"
OUTCOME_PAUSED = "paused"
OUTCOME_WAITING_USER = "waiting_user"
OUTCOME_ERROR = "error"

# 产品目录/向量库依赖不可用时给用户的固定答复。
# 与 no_match 分开：服务不可用不是「知识库没有这条」，不能记成知识缺口。
SERVICE_UNAVAILABLE_ANSWER = "产品资料服务暂时不可用，这次没能完成检索。请稍后再试。"

# 一片都没检索到时的兜底答复（此时调 LLM 只会让它凭空编）。
# 放 domain 是 2026-12-04 的分层修正：原先从 application/nodes 反向 import，
# 导入本模块会连带加载提示词与 Milvus/LLM 客户端（约 11 秒），且堵死节点回头 import。
FALLBACK_ANSWER = "抱歉，没有检索到与该问题相关的内容。可以换个说法，或确认一下产品型号。"

# 模型没有走预设 sentinel、而是用自然语言礼貌拒答时的识别标记。
# 只放明确的「拒绝回答」措辞，不放泛化的「抱歉/没有找到」——后者属于 no_match。
_REFUSAL_MARKERS = (
    "这个问题我没办法帮到您",
    "我没办法帮到您",
    "我没办法提供",
    "这个问题我不能回答",
    "我不能回答这个问题",
    "无法回答这个问题",
    "无法提供这方面的信息",
    "不便回答",
    "我不便回答",
)


def _looks_like_refusal(text: str) -> bool:
    return any(marker in text for marker in _REFUSAL_MARKERS)


def judge_outcome(state: dict) -> str:
    """
    从检索图的最终状态判断**这一段**的结局（纯函数，离线可测）

    判定顺序有意义：先看「要不要用户确认 / 被暂停」，再按答案的形态分类。依据都核实过：
    - 审核拒绝时 `node_item_name_confirm` 把 `CONTENT_REJECTED_ANSWER` 直接写进 answer
    - 输入护栏命中时同一个节点把 `INPUT_GUARD_ANSWER` 写进 answer（第三层护栏）
    - 一条参考都没有时 `node_answer_output` 用 `FALLBACK_ANSWER` 兜底，且**不调模型**
    - 认不出产品那条路**刻意不写 answer**（候选走 `clarify`、图直接结束），
      所以「有答案但没参考」只可能是上面几种
    """
    state = state or {}
    if state.get("need_confirm"):
        return OUTCOME_WAITING_USER
    if state.get("cancelled"):
        return OUTCOME_PAUSED
    answer = (state.get("answer") or "").strip()
    if answer == CONTENT_REJECTED_ANSWER:
        return OUTCOME_REJECTED
    # 输入护栏拦下的那类：答案同样是预设文本、参考切片也是空的 —— 不先判它就会被记成 no_match，
    # 而「有人往里打注入」和「库里没这个内容」是两件事，混在一起就没法统计了
    if answer == INPUT_GUARD_ANSWER:
        return OUTCOME_BLOCKED
    # 安全层/模型用自然语言拒答时，不能再按「有参考 = answered」记 ——
    # 这会把一次合规拒答统计成正常作答
    if _looks_like_refusal(answer):
        return OUTCOME_REJECTED
    if answer == SERVICE_UNAVAILABLE_ANSWER:
        return OUTCOME_ERROR
    if not (state.get("reranked_docs") or []):
        return OUTCOME_NO_MATCH
    if not answer:
        # 有参考内容却没答案：生成那一环降级成了空答案（degraded_list 里能看到它）
        return OUTCOME_ERROR
    return OUTCOME_ANSWERED


def clarify_fallback_text(clarify: dict) -> str:
    """
    认不出产品时，给自用路径（SSE / 非流式）的一句人话。

    优先用 `clarify.question`（规格追问已经写好了问题）；只有候选模式才拼候选名。
    """
    question = ((clarify or {}).get("question") or "").strip()
    if question:
        return question
    options = [o.get("item_name") for o in ((clarify or {}).get("options") or [])
               if isinstance(o, dict) and o.get("item_name")]
    names = " / ".join(options[:5])
    if names:
        return f"没能锁定到具体产品。可能是：{names} —— 请带上产品型号重新提问。"
    return "没能锁定到具体产品，请带上产品型号重新提问。"
