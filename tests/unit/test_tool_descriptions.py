"""所有暴露给模型的工具必须有描述（LangChain 用它生成工具描述）。"""
from app.agent.main_agent import MAIN_AGENT_TOOLS
from app.agent.tools.order.actions import prepare_order, prepare_refunds
from app.agent.tools.order.tools import ORDER_TOOLS
from app.agent.tools.policy.tools import search_platform_policy
from app.agent.tools.product_guide.tools import PRODUCT_GUIDE_TOOLS


def test_all_tools_have_descriptions():
    groups = {
        "order": ORDER_TOOLS,
        "guide": PRODUCT_GUIDE_TOOLS,
        "policy": [search_platform_policy],
        "main": MAIN_AGENT_TOOLS,
    }
    missing = [
        f"{group}.{getattr(tool_obj, 'name', tool_obj)!r}"
        for group, tools in groups.items()
        for tool_obj in tools
        if not (getattr(tool_obj, "description", None) or "").strip()
    ]
    assert not missing, f"缺少 description 的工具：{missing}"


def test_key_tools_have_typed_schemas():
    """批量订单号与下单商品行必须是明确类型，不能是空 schema / 泛型 object。"""
    batch = prepare_refunds.args_schema.model_json_schema()
    order_nos = batch["properties"]["order_nos"]
    assert order_nos["type"] == "array"
    assert order_nos["items"]["type"] == "string"

    order = prepare_order.args_schema.model_json_schema()
    items = order["properties"]["items"]
    assert items["type"] == "array"
    assert items["items"].get("$ref"), f"商品行没有结构化 schema：{items}"
