"""表单 interrupt（D48 Phase 5）：稳定 form_id、恢复取值、挂起读取与过期判断。

这里只测不依赖外部服务的部分；真正的「工具挂起 → Command 恢复」在本文件后半段
用假模型 + InMemorySaver 跑通。
"""
import time
from typing import List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import app.agent.tools.forms as forms
import app.agent.tools.order.actions as order_actions
from app.agent.context import TurnContext
from app.agent.runtime import turn


class _Runtime:
    """ToolRuntime 的最小替身：只需要 config / tool_call_id。"""

    def __init__(self, thread_id="t1", call_id="c1"):
        self.config = {"configurable": {"thread_id": thread_id}}
        self.tool_call_id = call_id


def test_form_id_is_stable_for_same_thread_and_tool_call():
    first = forms._form_id(_Runtime())
    second = forms._form_id(_Runtime())
    assert first == second
    assert first.startswith("form_")
    assert forms._form_id(_Runtime(thread_id="t2")) != first
    assert forms._form_id(_Runtime(call_id="c2")) != first
    assert forms._form_id(None) == ""


def test_resume_values_is_string_dict():
    assert forms._resume_values({"values": {"reason": 1, "note": None}}) == {
        "reason": "1", "note": "None"}
    assert forms._resume_values({}) == {}
    assert forms._resume_values({"values": "bad"}) == {}


def test_same_form_requires_matching_id():
    assert forms._same_form({"form_id": "f1"}, "f1")
    assert not forms._same_form({"form_id": "f2"}, "f1")
    assert not forms._same_form(None, "f1")


class _Interrupt:
    def __init__(self, value):
        self.value = value


class _State:
    def __init__(self, interrupts):
        self.interrupts = interrupts


class _Agent:
    checkpointer = object()

    def __init__(self, interrupts):
        self._interrupts = interrupts

    def get_state(self, config):
        return _State(self._interrupts)


def test_pending_form_reads_interrupt():
    payload = {"type": "form", "prompt": "请填写", "form": {"form_id": "f1"}}
    agent = _Agent([_Interrupt({"type": "other"}), _Interrupt(payload)])
    assert turn._pending_form(agent, "s1") == payload
    assert turn._pending_form(_Agent([]), "s1") is None
    assert turn._pending_form(object(), "s1") is None


def test_form_expired():
    now = int(time.time())
    assert not turn._form_expired({"created_at": now, "expires_in_seconds": 600})
    assert turn._form_expired({"created_at": now - 601, "expires_in_seconds": 600})
    # 没有 created_at 的历史表单不按过期处理（交给中断是否存在来判断）
    assert not turn._form_expired({})


class _FakeRedis:
    def __init__(self):
        self.keys = set()

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True


def test_resume_claim_allows_only_one(monkeypatch):
    """同一张表单的并发提交只能抢到一个处理权。"""
    fake = _FakeRedis()
    monkeypatch.setattr(turn, "get_redis", lambda: fake)
    assert turn._claim_form_resume("f1")
    assert not turn._claim_form_resume("f1")
    assert turn._claim_form_resume("f2")


# ── 真实工具 + 假模型：验证 interrupt → Command(resume) 的完整闭环 ──

class _ScriptedModel(BaseChatModel):
    """按顺序返回预设 AIMessage；只用于测试，不访问网络。"""

    responses: List[AIMessage]
    index: int = 0

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = self.responses[self.index]
        self.index += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def _form_agent(model):
    return create_agent(
        model,
        [forms.request_refund_reason_form],
        context_schema=TurnContext,
        checkpointer=InMemorySaver(),
    )


def _first_turn(agent, thread_id="s1"):
    config = {"configurable": {"thread_id": thread_id}}
    list(agent.stream({"messages": [HumanMessage("我要退款")]}, config=config,
                      context=TurnContext(), stream_mode=["updates", "values"]))
    return config, agent.get_state(config).interrupts[0].value


def test_form_interrupt_then_resume_runs_action(monkeypatch):
    calls = []

    @tool("prepare_refund")
    def _fake_prepare(order_no: str, reason: str = "") -> str:
        """测试用退款草稿：只记录入参，不访问 Java。"""
        calls.append((order_no, reason))
        return "退款申请草稿已生成（尚未提交）。"

    monkeypatch.setattr(order_actions, "prepare_refund", _fake_prepare)
    model = _ScriptedModel(responses=[
        AIMessage(content="", tool_calls=[{
            "name": "request_refund_reason_form",
            "args": {"order_no": "NO1"}, "id": "call_form"}]),
        AIMessage(content="已为您准备好退款草稿，请在确认卡片上确认。"),
    ])
    agent = _form_agent(model)
    config, payload = _first_turn(agent)

    form = payload["form"]
    assert payload["type"] == "form"
    assert form["form_type"] == "refund_reason"
    assert form["meta"]["orderNo"] == "NO1"
    assert calls == []          # 挂起时还没有真正办理

    list(agent.stream(
        Command(resume={"form_id": form["form_id"],
                        "values": {"reason": "商品有瑕疵"}}),
        config=config, context=TurnContext(), stream_mode=["updates", "values"]))

    assert calls == [("NO1", "商品有瑕疵")]
    messages = agent.get_state(config).values["messages"]
    tool_texts = [m.content for m in messages if isinstance(m, ToolMessage)]
    assert tool_texts == ["退款申请草稿已生成（尚未提交）。"]
    assert messages[-1].content == "已为您准备好退款草稿，请在确认卡片上确认。"


def test_form_resume_with_wrong_id_does_not_run_action(monkeypatch):
    calls = []

    @tool("prepare_refund")
    def _fake_prepare(order_no: str, reason: str = "") -> str:
        """测试用退款草稿：只记录入参，不访问 Java。"""
        calls.append((order_no, reason))
        return "退款申请草稿已生成（尚未提交）。"

    monkeypatch.setattr(order_actions, "prepare_refund", _fake_prepare)
    model = _ScriptedModel(responses=[
        AIMessage(content="", tool_calls=[{
            "name": "request_refund_reason_form",
            "args": {"order_no": "NO1"}, "id": "call_form"}]),
        AIMessage(content="表单已失效，请重新发起。"),
    ])
    agent = _form_agent(model)
    config, _ = _first_turn(agent)

    list(agent.stream(
        Command(resume={"form_id": "form_other", "values": {"reason": "商品有瑕疵"}}),
        config=config, context=TurnContext(), stream_mode=["updates", "values"]))

    assert calls == []
    messages = agent.get_state(config).values["messages"]
    tool_texts = [m.content for m in messages if isinstance(m, ToolMessage)]
    assert any("失效" in text for text in tool_texts)
