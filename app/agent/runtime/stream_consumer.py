"""主 agent 流消费：把 LangGraph chunk 映射成执行流事件与最终消息。"""
import time

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from app.agent.runtime.stream_buffer import DeltaBuffer
from app.agent.runtime.trace_labels import TRACE_MAIN_AGENT
from app.conf.budget_config import budget_config
from app.core.logger import logger

NODE_NAME = "main_agent"


class PausedByUser(Exception):
    """用户点了暂停；由上层收尾成 paused。"""


class FormInterrupted(Exception):
    """表单工具在 interrupt 处挂起；payload 里带 prompt 与 form。"""

    def __init__(self, payload: dict):
        super().__init__("form interrupted")
        self.payload = payload


def _text_content(message) -> str:
    """LangChain 1.x 的 content 可能是字符串或内容块列表；执行流只关心纯文本。"""
    content = getattr(message, "content", "")
    return content if isinstance(content, str) else ""


def consume_stream(agent, messages: list, on_event, deadline: float = None,
                   stop_check=None, stream_output: bool = False,
                   fact_ledger: list = None, context=None,
                   thread_id: str = None, resume: dict = None) -> list:
    """
    消费主 agent 的流：每一步映射成事件（step 事件是 M5 灰字 / gRPC Trace 的原料），
    返回最终 messages。两处中断：deadline 到点、stop_check() 为真。

    2026-12-05 起主循环是 `create_agent`，没有 subagent；仍用 `subgraphs=True` 拿
    3 元 chunk（namespace, mode, data），这样代价是统一的，且以后若再挂子图不用改
    解析口径。namespace 非空的一律跳过 —— 执行流只展示主层动作。

    `resume` 非空时走 `Command(resume=...)`（表单从断点恢复），否则送本轮消息。
    表单挂起时抛 `FormInterrupted`，由 `runtime/turn.py` 收尾成「请填写表单」。
    """
    final_messages = messages or []
    tool_names_by_id = {}
    delta_buffer = DeltaBuffer()
    modes = ["updates", "values", "custom"] + (
        ["messages"] if stream_output else [])
    config = {"recursion_limit": 9999}
    if thread_id:
        # 接 checkpointer 后每次调用都必须带 thread_id；无 saver 时该键被忽略。
        config["configurable"] = {"thread_id": thread_id}
    stream_input = Command(resume=resume) if resume is not None else {"messages": messages}
    for chunk in agent.stream(stream_input,
                              config=config,
                              context=context,
                              stream_mode=modes,
                              subgraphs=True):
        if deadline and time.time() > deadline:
            raise TimeoutError(f"本轮已超出预算 {budget_config.query_wall_clock_budget} 秒")
        if stop_check and stop_check():
            raise PausedByUser()
        if isinstance(chunk, tuple):
            if len(chunk) == 3:
                ns, mode, data = chunk
            elif len(chunk) == 2:
                ns, (mode, data) = (), chunk
            else:
                continue
        else:
            ns, mode, data = (), "updates", chunk
        if ns:
            continue
        if mode == "messages":
            try:
                msg_chunk, _meta = data
            except Exception:
                continue
            delta_buffer.feed(msg_chunk)
            continue
        if mode == "values":
            if isinstance(data, dict) and "messages" in data:
                final_messages = data["messages"]
            continue
        if mode == "custom":
            # TraceToolMiddleware 写的 tool/result 事件；原样交给 SSE/gRPC 适配层
            if isinstance(data, dict):
                on_event(data)
            continue
        if mode != "updates":
            continue
        if not isinstance(data, dict):
            continue
        interrupts = data.get("__interrupt__")
        if interrupts:
            for item in interrupts:
                value = getattr(item, "value", None)
                if isinstance(value, dict) and isinstance(value.get("form"), dict):
                    # 表单挂起：本轮到这里结束，等用户提交后 resume
                    raise FormInterrupted(value)
            # 不认识的中断类型不参与 messages 解析
            continue
        for upd in data.values():
            if not isinstance(upd, dict):
                continue
            for m in upd.get("messages") or []:
                tool_calls = getattr(m, "tool_calls", None) or []
                if tool_calls:
                    # 只维护 tool_call_id → name 映射（事实台账用）；
                    # 工具开始/结束的 step 事件由 TraceToolMiddleware 发。
                    for tc in tool_calls:
                        name = tc.get("name")
                        tool_names_by_id[tc.get("id")] = name or "tool"
                elif isinstance(m, ToolMessage):
                    if fact_ledger is not None:
                        fact_ledger.append({
                            "tool": tool_names_by_id.get(
                                getattr(m, "tool_call_id", None), "tool"),
                            "content": str(m.content or ""),
                        })
                elif isinstance(m, AIMessage) and _text_content(m).strip():
                    on_event({"type": "step", "kind": "reply",
                              "agent": TRACE_MAIN_AGENT,
                              "detail": f"生成回复（{len(_text_content(m))} 字符）"})
    for piece in delta_buffer.finish():
        on_event({"type": "delta", "text": piece})
    return final_messages


def last_reply(messages: list, since: int = 0) -> str:
    """只在本轮新增消息里取最后一条「有文本、无工具调用」的 AIMessage。"""
    for m in reversed((messages or [])[since:]):
        if isinstance(m, AIMessage) and _text_content(m).strip() and not (m.tool_calls or []):
            return _text_content(m)
    return ""
