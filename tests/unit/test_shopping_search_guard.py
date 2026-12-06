"""ShoppingSearchGuardMiddleware：导购意图下没检索就直接回答时重问一次。"""
import asyncio

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.middleware.shopping_guard import (
    ShoppingSearchGuardMiddleware,
    is_shopping_intent,
)


def _request(messages):
    return ModelRequest(model=None, messages=messages)


def _response(text="", tool_calls=None):
    return ModelResponse(result=[AIMessage(content=text, tool_calls=tool_calls or [])])


def test_shopping_question_without_search_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return _response(text="H3C NR-1200W，¥699，库存 28")
        return _response(tool_calls=[{
            "name": "search_products", "args": {"keyword": "路由器"}, "id": "t1"}])

    request = _request([HumanMessage(content="你好，帮我推荐几款路由器")])
    result = ShoppingSearchGuardMiddleware().wrap_model_call(request, handler)

    assert len(calls) == 2
    retry_text = calls[1].messages[-1].content
    assert isinstance(calls[1].messages[-1], HumanMessage)
    assert "search_products" in retry_text
    # 重试指令只加在请求里，不写回原请求
    assert len(request.messages) == 1
    assert result.result[0].tool_calls[0]["name"] == "search_products"


def test_search_call_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return _response(tool_calls=[{
            "name": "search_products", "args": {"keyword": "路由器"}, "id": "t1"}])

    request = _request([HumanMessage(content="推荐几款路由器")])
    ShoppingSearchGuardMiddleware().wrap_model_call(request, handler)

    assert len(calls) == 1


def test_non_shopping_question_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return _response(text="长按复位键 5 秒即可恢复出厂设置。")

    for question in ("我买的路由器怎么设置", "我的订单到哪了", "退款多久到账"):
        calls.clear()
        request = _request([HumanMessage(content=question)])
        ShoppingSearchGuardMiddleware().wrap_model_call(request, handler)
        assert len(calls) == 1


def test_retry_after_other_tool_but_not_after_prepare():
    """查了画像又没搜就回答 → 重试；已经准备草稿 → 放行，不打乱订单流程。"""
    prior_recommendation = AIMessage(content="推荐这几款：/product/1746 H3C NR-1200W")

    def handler(request):
        return _response(text="好的，帮您准备订单草稿")

    after_profile = [
        HumanMessage(content="想买个路由器"),
        AIMessage(content="", tool_calls=[{
            "name": "get_user_profile", "args": {}, "id": "p1"}]),
        ToolMessage(content="画像：偏好企业网络设备", tool_call_id="p1"),
    ]
    calls = []

    def profile_handler(request):
        calls.append(request)
        return handler(request)

    ShoppingSearchGuardMiddleware().wrap_model_call(
        _request(after_profile), profile_handler)
    assert len(calls) == 2

    after_prepare = [
        HumanMessage(content="1"),
        AIMessage(content="", tool_calls=[{
            "name": "prepare_order", "args": {"items": []}, "id": "o1"}]),
        ToolMessage(content="订单草稿已生成", tool_call_id="o1"),
    ]
    calls.clear()

    def prepare_handler(request):
        calls.append(request)
        return handler(request)

    ShoppingSearchGuardMiddleware().wrap_model_call(
        _request([prior_recommendation, *after_prepare]), prepare_handler)
    assert len(calls) == 1


def test_selection_needs_a_prior_recommendation():
    messages_with_products = [
        AIMessage(content="推荐：/product/1746 H3C NR-1200W"),
        HumanMessage(content="1"),
    ]
    messages_without_products = [
        AIMessage(content="您有 2 个订单，第 1 个已发货"),
        HumanMessage(content="1"),
    ]

    assert is_shopping_intent("1", messages_with_products) is True
    assert is_shopping_intent("1", messages_without_products) is False
    assert is_shopping_intent("就这个", messages_with_products) is True


def test_recall_question_is_not_shopping():
    assert is_shopping_intent("我刚才让你推荐什么了") is False
    assert is_shopping_intent("上一轮聊过什么") is False
    # 问的是刚才推荐的商品本身：仍然算导购，需要重新检索拿最新价格
    assert is_shopping_intent("你刚才推荐的路由器多少钱") is True


def test_async_wrapper_retries_once():
    calls = []

    async def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return _response(text="抱歉，资料未覆盖")
        return _response(tool_calls=[{
            "name": "search_products", "args": {"keyword": "路由器"}, "id": "t1"}])

    request = _request([HumanMessage(content="帮我推荐几款路由器")])
    result = asyncio.run(
        ShoppingSearchGuardMiddleware().awrap_model_call(request, handler))

    assert len(calls) == 2
    assert result.result[0].tool_calls[0]["name"] == "search_products"


def test_create_agent_retries_with_search_tool():
    """在真实的 create_agent 图里验证：首跳直接作答会被作废，第二次先检索再回答。"""
    from langchain.agents import create_agent
    from langchain_core.tools import tool

    from tests.unit.test_main_agent_loop import _ScriptedToolModel

    searched = []

    @tool("search_products")
    def search_products(keyword: str = "") -> str:
        """假检索工具：返回一款路由器。"""
        searched.append(keyword)
        return "H3C NR-1200W ¥699"

    model = _ScriptedToolModel(responses=[
        AIMessage(content="H3C NR-1200W，¥699。"),          # 没检索就作答 → 作废
        AIMessage(content="", tool_calls=[{                    # 重问后先检索
            "name": "search_products", "args": {"keyword": "路由器"}, "id": "t1"}]),
        AIMessage(content="推荐 H3C NR-1200W，¥699。"),
    ])
    agent = create_agent(model=model, tools=[search_products], system_prompt="测试",
                         middleware=[ShoppingSearchGuardMiddleware()])

    final = agent.invoke({"messages": [HumanMessage(content="帮我推荐几款路由器")]})

    assert searched == ["路由器"]
    assert model.index == 3
    assert "H3C NR-1200W" in final["messages"][-1].content
