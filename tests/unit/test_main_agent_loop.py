"""create_agent 主循环 + _consume_stream 适配的回归：工具真被调用，事件/台账正确。"""
from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent.middleware import TraceToolMiddleware
from app.agent.runtime.stream_consumer import consume_stream as _consume_stream


class _ScriptedToolModel(BaseChatModel):
    """按顺序吐预设消息的假模型；bind_tools 返回自身，供 create_agent 走工具循环。"""

    responses: list
    index: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted-tool-model"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = self.responses[min(self.index, len(self.responses) - 1)]
        self.index += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def search_product_kb(query: str) -> str:
    """假检索工具：只为验证工具循环与中文 trace 标签。"""
    return "图 1 是安装示意"


def test_create_agent_calls_tool_and_maps_events():
    model = _ScriptedToolModel(responses=[
        AIMessage(content="", tool_calls=[{
            "name": "search_product_kb", "args": {"query": "怎么装"}, "id": "t1"}]),
        AIMessage(content="完成"),
    ])
    agent = create_agent(model=model, tools=[search_product_kb], system_prompt="测试",
                         middleware=[TraceToolMiddleware()])

    events: list = []
    ledger: list = []
    final_messages = _consume_stream(
        agent, [HumanMessage(content="怎么装")], events.append, fact_ledger=ledger)

    assert events == [
        {"type": "step", "kind": "tool", "agent": "买小购", "detail": "检索产品资料"},
        {"type": "step", "kind": "result", "agent": "买小购", "detail": "已完成"},
        {"type": "step", "kind": "reply", "agent": "买小购", "detail": "生成回复（2 字符）"},
    ]
    assert ledger == [{"tool": "search_product_kb", "content": "图 1 是安装示意"}]
    assert getattr(final_messages[-1], "content", "") == "完成"
