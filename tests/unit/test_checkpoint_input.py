"""checkpointer 接入：首次播种、后续只送本轮问题、终稿扫描起点。"""
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.runtime.turn import _prepare_agent_input, _reply_since


class _State:
    def __init__(self, messages):
        self.values = {"messages": messages}


class _FakeAgent:
    checkpointer = object()

    def __init__(self, prior):
        self.prior = prior
        self.updated = None

    def get_state(self, config):
        return _State(self.prior)

    def update_state(self, config, values):
        self.updated = values
        self.prior = values["messages"]


def test_prepare_seeds_history_once():
    history = [HumanMessage(content="旧问题"), AIMessage(content="旧回答")]
    messages = history + [HumanMessage(content="新问题")]
    agent = _FakeAgent([])

    assert _prepare_agent_input(agent, "s1", messages) == [messages[-1]]
    assert agent.updated == {"messages": history}

    # 第二次已有检查点：不再播种，只送本轮问题
    assert _prepare_agent_input(agent, "s1", messages) == [messages[-1]]
    assert agent.updated == {"messages": history}


def test_prepare_without_checkpointer_passes_all():
    class _NoSaver:
        pass

    messages = [HumanMessage(content="q")]
    assert _prepare_agent_input(_NoSaver(), "s", messages) == messages


def test_reply_since_uses_last_matching_question():
    messages = [
        HumanMessage(content="q"), AIMessage(content="a1"),
        HumanMessage(content="q"), AIMessage(content="a2"),
    ]
    assert _reply_since(messages, "q") == 3
    assert _reply_since(messages, "missing") == 0
