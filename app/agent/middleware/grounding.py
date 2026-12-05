"""终稿接地中间件（D48 Phase 6）。

以前 `_execute_turn` 在流消费结束后手动调 `ground_reply`；现在挂到 LangGraph
的 `after_agent`：主 agent 循环真正结束后跑一次，改写最后一条 AI 消息，并把
grounding metadata 塞进 `additional_kwargs`，由收尾写 `query_runs`。

**只在 agent 正常结束时运行**：表单工具 interrupt 时 `after_agent` 不会触发；
用户暂停/超时中断也不会触发 —— 与旧实现「只有拿到回复才校验」一致。
"""
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage
from langgraph.runtime import Runtime

from app.agent.context import TurnContext
from app.agent.runtime.grounding import ground_reply
from app.core.logger import logger

NODE_NAME = "grounding"


def _text(message: Any) -> str:
    """LangChain 1.x 的 content 可能是字符串或内容块列表；这里只取纯文本。"""
    content = getattr(message, "content", "")
    return content if isinstance(content, str) else ""


def grounding_user_text(messages: list) -> str:
    """终稿接地用的用户侧事实来源：最近几轮用户原话（上限 4000 字）。

    只看本轮会把「上一轮用户给的订单号/型号」当成无依据而删掉；多轮复述是
    正常客服场景。工具台账仍以本轮为准，这里只补用户亲口说过的事实。
    """
    texts = [
        _text(m).strip()
        for m in messages
        if isinstance(m, HumanMessage) and _text(m).strip()
    ]
    return "\n".join(texts[-5:])[-4000:]


def _fact_ledger(messages: list) -> list:
    """从最后一条用户消息之后取事实台账：用户原话 + 本轮工具返回。"""
    last_user = 0
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage):
            last_user = index

    ledger = [{"tool": "user", "content": _text(messages[last_user])}]
    names_by_id = {}
    for message in messages[last_user + 1:]:
        for call in getattr(message, "tool_calls", None) or []:
            names_by_id[call.get("id")] = call.get("name") or "tool"
        if isinstance(message, ToolMessage):
            ledger.append({
                "tool": names_by_id.get(message.tool_call_id, "tool"),
                "content": str(message.content or ""),
            })
    return ledger


class GroundingMiddleware(AgentMiddleware):
    """主 agent 结束后做终稿接地校验/一次修复（fail-open）。"""

    def after_agent(self, state, runtime: Runtime[TurnContext]):
        messages = list(state.get("messages") or [])
        if not messages:
            return None
        last = messages[-1]
        if not isinstance(last, AIMessage) or (last.tool_calls or []):
            return None
        reply = _text(last)
        if not reply.strip():
            return None

        try:
            grounded, meta = ground_reply(
                reply, _fact_ledger(messages), grounding_user_text(messages))
        except Exception as e:
            # 校验器自身异常绝不能把能答的题拖成错误（fail-open）
            logger.warning(f"[{NODE_NAME}] 终稿接地校验异常（保留原文）："
                           f"{type(e).__name__}: {e}")
            return None

        # 没改写也要挂 metadata，收尾要把它写进 query_runs.grounding
        updated = last.model_copy(update={
            "content": grounded,
            "additional_kwargs": {
                **(last.additional_kwargs or {}),
                "grounding": meta,
            },
        })
        updates = [updated]
        if last.id:
            # 用同 id 替换原消息，避免检查点里出现两条连续 AI 消息
            updates.insert(0, RemoveMessage(id=last.id))
        return {"messages": updates}
