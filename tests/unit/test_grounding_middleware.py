"""GroundingMiddleware：在 after_agent 改写终稿、挂 metadata，异常 fail-open。"""
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage

import app.agent.middleware.grounding as grounding_mw
from app.agent.middleware.grounding import GroundingMiddleware


def _state(content="原文", **message_kwargs):
    return {"messages": [
        HumanMessage(content="订单 202611070001 到哪了"),
        AIMessage(content=content, id="ai-1", **message_kwargs),
    ]}


def test_after_agent_replaces_message_with_same_id(monkeypatch):
    monkeypatch.setattr(
        grounding_mw, "ground_reply",
        lambda reply, ledger, user: ("改写后的答案", {"checked": True}))

    updates = GroundingMiddleware().after_agent(_state(), None)

    assert isinstance(updates["messages"][0], RemoveMessage)
    assert updates["messages"][0].id == "ai-1"
    replaced = updates["messages"][1]
    assert replaced.id == "ai-1"
    assert replaced.content == "改写后的答案"
    assert replaced.additional_kwargs["grounding"] == {"checked": True}


def test_after_agent_keeps_metadata_when_text_unchanged(monkeypatch):
    monkeypatch.setattr(
        grounding_mw, "ground_reply",
        lambda reply, ledger, user: (reply, {"enabled": False}))

    updates = GroundingMiddleware().after_agent(_state(), None)

    assert updates["messages"][1].content == "原文"
    assert updates["messages"][1].additional_kwargs["grounding"] == {"enabled": False}


def test_after_agent_fails_open(monkeypatch):
    def _boom(reply, ledger, user):
        raise RuntimeError("校验器挂了")

    monkeypatch.setattr(grounding_mw, "ground_reply", _boom)
    assert GroundingMiddleware().after_agent(_state(), None) is None


def test_after_agent_skips_tool_call_or_empty_reply():
    middleware = GroundingMiddleware()
    tool_call_state = {"messages": [
        HumanMessage(content="q"),
        AIMessage(content="", id="ai-1", tool_calls=[
            {"name": "search_product_kb", "args": {"query": "q"}, "id": "t1"}]),
    ]}
    assert middleware.after_agent(tool_call_state, None) is None
    assert middleware.after_agent(_state(content="   "), None) is None


def test_fact_ledger_only_uses_current_turn():
    messages = [
        HumanMessage(content="上一轮"),
        AIMessage(content="上一轮回答"),
        ToolMessage(content="上一轮工具", tool_call_id="old"),
        HumanMessage(content="本轮问题"),
        AIMessage(content="", tool_calls=[
            {"name": "query_orders", "args": {}, "id": "t2"}]),
        ToolMessage(content="本轮工具", tool_call_id="t2"),
    ]

    ledger = grounding_mw._fact_ledger(messages)

    assert ledger[0] == {"tool": "user", "content": "本轮问题"}
    assert ledger[1] == {"tool": "query_orders", "content": "本轮工具"}
    assert len(ledger) == 2
