"""售后查询工具（D60）：顾客给售后单号或问售后进度 / 退款到账时使用。

售后单号（AS 开头）与订单号是两套编号；顾客给哪个就查哪个，
都为空时返回最近的售后单。只查当前用户，身份来自工具票据。
"""
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.agent.tools.order.after_sale_query_service import AfterSaleQueryService

_service = AfterSaleQueryService()


class _QueryAfterSalesArgs(BaseModel):
    after_sale_no: str = Field(
        "", description="售后单号，AS 开头；顾客给出售后单号时优先用它")
    order_no: str = Field(
        "", description="订单号（2026 开头的数字）；顾客没给售后单号时用")
    status: str = Field(
        "", description="可选，售后状态过滤，如 PENDING_REVIEW / WAITING_RETURN / "
                        "RETURN_SHIPPED / REFUNDED / REJECTED / CANCELLED")
    limit: int = Field(5, description="最多返回几条，默认 5（Java 侧上限 10）")


@tool("query_after_sales", args_schema=_QueryAfterSalesArgs)
def query_after_sales(after_sale_no: str = "", order_no: str = "",
                      status: str = "", limit: int = 5) -> str:
    """查询当前登录用户自己的售后单状态、商品与进度。

    顾客给 AS 开头的售后单号、或问售后审核到哪一步 / 退款到账了没有时用这个工具；
    顾客只给订单号时也能按订单号查该订单的售后单。
    """
    return _service.query_after_sales(
        after_sale_no=after_sale_no, order_no=order_no,
        status=status, limit=limit)
