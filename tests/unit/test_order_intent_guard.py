"""OrderIntentGuardMiddleware：订单 / 催办意图下没查单就直接回答时重问一次。"""
import asyncio

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.middleware.order_guard import (
    OrderIntentGuardMiddleware,
    is_order_intent,
)


def _request(messages):
    return ModelRequest(model=None, messages=messages)


def _response(text="", tool_calls=None):
    return ModelResponse(result=[AIMessage(content=text, tool_calls=tool_calls or [])])


def test_intent_detection():
    assert is_order_intent("那我买的笔记本怎么还没有发货") is True
    assert is_order_intent("帮我催一下发货") is True
    assert is_order_intent("物流到哪了") is True
    assert is_order_intent("几天了怎么还没发货") is True
    # 抱怨退款慢属于催退款意图（售后单待审核也一样）
    assert is_order_intent("我买的路由器怎么还不退款") is True
    assert is_order_intent("退款怎么还没到账") is True
    # 政策 / 规则 / 时效类问题不查订单
    assert is_order_intent("发货规则是什么") is False
    assert is_order_intent("一般多久发货") is False
    assert is_order_intent("物流费用怎么算") is False
    assert is_order_intent("退款多久到账") is False
    assert is_order_intent("退款规则是什么") is False
    assert is_order_intent("售后规则在哪里看") is False
    # 回忆 / 元问题问的是对话本身
    assert is_order_intent("我刚才问的订单是什么") is False
    # 导购问题由 shopping_guard 处理
    assert is_order_intent("推荐一台笔记本") is False


def test_direct_answer_without_query_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return _response(text="您反馈的笔记本还未发货的问题我收到了。")
        return _response(tool_calls=[{
            "name": "query_orders", "args": {}, "id": "q1"}])

    request = _request([HumanMessage(content="那我买的笔记本怎么还没有发货")])
    result = OrderIntentGuardMiddleware().wrap_model_call(request, handler)

    assert len(calls) == 2
    retry_message = calls[1].messages[-1]
    assert isinstance(retry_message, HumanMessage)
    assert "query_orders" in retry_message.content
    # 重试指令只加在请求里，不写回原请求
    assert len(request.messages) == 1
    assert result.result[0].tool_calls[0]["name"] == "query_orders"


def test_refund_complaint_retry_mentions_urge_refund():
    """抱怨退款慢时，重试指令要明确要求催退款（不只是查状态）。"""
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return _response(text="您的售后单目前是待审核状态。")
        return _response(tool_calls=[{
            "name": "prepare_urge_refund", "args": {"order_no": "NO123"}, "id": "u1"}])

    request = _request([HumanMessage(content="我买的路由器怎么还不退款")])
    result = OrderIntentGuardMiddleware().wrap_model_call(request, handler)

    assert len(calls) == 2
    retry_message = calls[1].messages[-1]
    assert isinstance(retry_message, HumanMessage)
    assert "prepare_urge_refund" in retry_message.content
    assert result.result[0].tool_calls[0]["name"] == "prepare_urge_refund"


def test_query_already_executed_is_not_retried():
    messages = [
        HumanMessage(content="我的笔记本怎么还没发货"),
        AIMessage(content="", tool_calls=[{
            "name": "query_orders", "args": {}, "id": "q1"}]),
        ToolMessage(content="1. 订单号 842，待发货，商品 HUAWEI MateBook B3-420",
                    tool_call_id="q1"),
    ]
    calls = []

    def handler(request):
        calls.append(request)
        return _response(text="已经帮您催了")

    OrderIntentGuardMiddleware().wrap_model_call(_request(messages), handler)
    assert len(calls) == 1


def test_urge_tool_already_executed_is_not_retried():
    messages = [
        HumanMessage(content="帮我催一下发货"),
        AIMessage(content="", tool_calls=[{
            "name": "prepare_urge_shipment", "args": {"order_no": "842"}, "id": "u1"}]),
        ToolMessage(content="已直接给商家发送催发货平台通知（无需用户确认）。",
                    tool_call_id="u1"),
    ]
    calls = []

    def handler(request):
        calls.append(request)
        return _response(text="已经帮您催了")

    OrderIntentGuardMiddleware().wrap_model_call(_request(messages), handler)
    assert len(calls) == 1


def test_non_order_question_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return _response(text="发货时效以平台页面显示为准。")

    for question in ("发货规则是什么", "一般多久发货", "退款多久到账"):
        calls.clear()
        request = _request([HumanMessage(content=question)])
        OrderIntentGuardMiddleware().wrap_model_call(request, handler)
        assert len(calls) == 1


def test_async_wrapper_retries_once():
    calls = []

    async def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return _response(text="具体发货状态暂时没法确认。")
        return _response(tool_calls=[{
            "name": "query_orders", "args": {}, "id": "q1"}])

    request = _request([HumanMessage(content="那我买的笔记本怎么还没有发货")])
    result = asyncio.run(
        OrderIntentGuardMiddleware().awrap_model_call(request, handler))

    assert len(calls) == 2
    assert result.result[0].tool_calls[0]["name"] == "query_orders"


def test_create_agent_retries_with_query_tool():
    """在真实的 create_agent 图里验证：首跳直接作答会被作废，重问后先查单再催办。"""
    from langchain.agents import create_agent
    from langchain_core.tools import tool

    from tests.unit.test_main_agent_loop import _ScriptedToolModel

    queried, urged = [], []

    @tool("query_orders")
    def query_orders(order_no: str = "") -> str:
        """假查单工具：返回一笔待发货订单。"""
        queried.append(order_no)
        return "1. 订单号 842，待发货，商品 HUAWEI MateBook B3-420"

    @tool("prepare_urge_shipment")
    def prepare_urge_shipment(order_no: str = "") -> str:
        """假催发货工具：直接通知商家。"""
        urged.append(order_no)
        return "已直接给商家发送催发货平台通知（无需用户确认）。"

    model = _ScriptedToolModel(responses=[
        AIMessage(content="您的笔记本还未发货，建议以订单页为准。"),  # 没查单就作答 → 作废
        AIMessage(content="", tool_calls=[{                      # 重问后先查单
            "name": "query_orders", "args": {}, "id": "q1"}]),
        AIMessage(content="", tool_calls=[{                      # 找到待发货订单后催办
            "name": "prepare_urge_shipment", "args": {"order_no": "842"}, "id": "u1"}]),
        AIMessage(content="已经帮您催了，商家处理后会通过平台通知您。"),
    ])
    agent = create_agent(model=model, tools=[query_orders, prepare_urge_shipment],
                         system_prompt="测试",
                         middleware=[OrderIntentGuardMiddleware()])

    final = agent.invoke({"messages": [
        HumanMessage(content="那我买的笔记本怎么还没有发货")]})

    assert queried == [""]
    assert urged == ["842"]
    assert model.index == 4
    assert "已经帮您催了" in final["messages"][-1].content
