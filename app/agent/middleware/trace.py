"""工具执行流中间件（D48 Phase 3）。

`wrap_tool_call` 在工具前后写 LangGraph custom stream，替代 `stream_consumer`
从 `updates` 推断 tool/result 事件的做法。只输出中文标签，不暴露工具名/参数/原文。
"""
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langgraph.config import get_stream_writer
from langgraph.errors import GraphBubbleUp

from app.agent.runtime.trace_labels import TRACE_MAIN_AGENT, trace_tool_label

ToolHandler = Callable[[ToolCallRequest], Any]
AsyncToolHandler = Callable[[ToolCallRequest], Awaitable[Any]]


def _emit(kind: str, detail: str) -> None:
    """写一条 custom stream 事件；SSE 层原样转成 trace。"""
    writer = get_stream_writer()
    writer({"type": "step", "kind": kind, "agent": TRACE_MAIN_AGENT, "detail": detail})


def _result_detail(result: Any) -> str:
    # ToolMessage 的错误状态只对用户说「遇到问题」，不暴露错误原文
    return "遇到问题" if getattr(result, "status", "success") == "error" else "已完成"


class TraceToolMiddleware(AgentMiddleware):
    """把工具开始 / 结束写成 SSE 的 step 事件。"""

    def wrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler):
        _emit("tool", trace_tool_label(request.tool.name))
        try:
            result = handler(request)
        except GraphBubbleUp:
            # 表单 interrupt：不是工具出错，只是挂起等用户提交，不发「遇到问题」
            raise
        except Exception:
            _emit("result", "遇到问题")
            raise
        _emit("result", _result_detail(result))
        return result

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: AsyncToolHandler):
        _emit("tool", trace_tool_label(request.tool.name))
        try:
            result = await handler(request)
        except GraphBubbleUp:
            raise
        except Exception:
            _emit("result", "遇到问题")
            raise
        _emit("result", _result_detail(result))
        return result
