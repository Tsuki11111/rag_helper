"""
order-service 的工具层（M7：接 Java 真实订单接口）。

数据来源：Java 单体 `POST /internal/agent/orders/query`，凭本轮 Converse 的短期票据
鉴权。票据经 gRPC metadata → ContextVar 传进来，**工具签名里没有 userId**，
模型即使被注入也指定不了别的用户。

只读工具。催办 / 下单 / 退款等写操作按 evolution-plan §1 红线，由 Java 校验并执行，
不在这个工具里做。
"""
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.agent.tools.order.order_query_service import (
    OrderQueryService,
)

_service = OrderQueryService()


class _QueryOrdersArgs(BaseModel):
    order_no: str = Field("", description="订单号；不传则返回最近的订单")
    status: str = Field(
        "", description="可选，订单状态过滤，如 PAID / SHIPPED / REFUNDING，多个用逗号分隔")
    keyword: str = Field(
        "", description="可选，按商品名搜索自己的订单，如「打印机」；"
                        "顾客说某商品的订单、但没给订单号时用它")
    limit: int = Field(5, description="不传订单号时最多返回几笔，默认 5（Java 侧上限 10）")


@tool("query_orders", args_schema=_QueryOrdersArgs)
def query_orders(order_no: str = "", status: str = "", keyword: str = "",
                 limit: int = 5) -> str:
    """查询当前登录用户自己的订单状态与物流。

    :param order_no: 订单号；不传则返回最近的订单
    :param status: 可选，订单状态过滤，如 PAID / SHIPPED / REFUNDING，多个用逗号分隔
    :param keyword: 可选，按商品名搜索自己的订单（如「打印机」）
    :param limit: 不传订单号时最多返回几笔，默认 5（Java 侧上限 10）
    :return: 供主 agent 转述的订单摘要；查不到或出错时返回可读提示
    """
    return _service.query_orders(order_no=order_no, status=status,
                                 keyword=keyword, limit=limit)
