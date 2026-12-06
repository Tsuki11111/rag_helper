"""
M9 / M10：下单与退款申请的工具适配层。

业务在 `order_action_service.py`；这里只保留模型工具签名与导出。
**这些工具只生成草稿，不执行**。

2026-12-05 D48：改用 LangChain `@tool` + Pydantic `args_schema`；
工具名、参数名保持不变，避免牵动提示词、Trace 标签与 A/B 能力映射。
"""
import re

from langchain_core.tools import tool
from pydantic import BaseModel, Field, field_validator

from app.agent.tools.order.order_action_service import OrderActionService
from app.clients.its_mygo_client import call


class _OrderNoArgs(BaseModel):
    order_no: str = Field(..., description="订单号")


class _RefundArgs(BaseModel):
    order_no: str = Field(..., description="要退款的订单号")
    reason: str = Field("", description="退款原因（可选，≤200 字）")


class _WatchArgs(BaseModel):
    order_no: str = Field(..., description="要关注的订单号")
    event: str = Field(
        "SHIPPED",
        description="关注目标：SHIPPED=发货，REFUNDED=退款完成；默认 SHIPPED")


class _OrderItem(BaseModel):
    productId: int = Field(..., description="商品 id")
    skuId: int = Field(..., description="SKU id")
    quantity: int = Field(1, description="数量，1–99；不传默认 1")


class _PrepareOrderArgs(BaseModel):
    items: list[_OrderItem] = Field(
        ..., description="商品行列表，每行含 productId / skuId / quantity")
    address_id: int | None = Field(
        None, description="收货地址 id；不传则用默认地址")


class _BatchOrderNosArgs(BaseModel):
    order_nos: list[str] = Field(..., description="订单号列表，最多 10 个")

    @field_validator("order_nos", mode="before")
    @classmethod
    def _split_text(cls, value):
        # 兼容旧调用：模型或脚本可能仍传「逗号 / 顿号 / 空格分隔」的字符串。
        # 去重与 10 单上限仍由 OrderActionService.clean_order_nos 负责。
        if isinstance(value, str):
            parts = re.split(r"[,，、\s]+", value.strip())
            return [part for part in parts if part]
        return value


def _service() -> OrderActionService:
    # 每次按当前 call 构造：测试会 monkeypatch 模块级 call
    return OrderActionService(call_fn=call)


def _precheck_items(normalized: list[dict]) -> str:
    """校验商品行：商品在售、SKU 存在、库存足够。"""
    return _service().precheck_items(normalized)


@tool("list_addresses")
def list_addresses() -> str:
    """列出当前用户的收货地址（含地址 id，供 prepare_order 使用）。"""
    return _service().list_addresses()


@tool("prepare_order", args_schema=_PrepareOrderArgs)
def prepare_order(items: list[dict], address_id: int | None = None) -> str:
    """准备下单草稿（**不会真正下单**，必须用户在确认卡片里点确认）。

    :param items: 商品行列表，每行形如
        {"productId": 1, "skuId": 2, "quantity": 1}
    :param address_id: 收货地址 id；不传则用默认地址
    """
    # args_schema 校验后，每行会被 LangChain 转成 _OrderItem 模型实例；服务层按
    # dict 处理（持仓/价格回查都走 .get），这里转回普通字典再交下去。
    rows = [item.model_dump() if isinstance(item, BaseModel) else item
            for item in items]
    return _service().prepare_order(rows, address_id=address_id)


@tool("prepare_refund", args_schema=_RefundArgs)
def prepare_refund(order_no: str, reason: str = "") -> str:
    """准备退款申请草稿（**不会真正提交**，必须用户在确认卡片里点确认）。

    :param order_no: 要退款的订单号
    :param reason: 退款原因（可选，≤200 字）
    """
    return _service().prepare_refund(order_no, reason=reason)


@tool("prepare_urge_shipment", args_schema=_OrderNoArgs)
def prepare_urge_shipment(order_no: str) -> str:
    """催发货：校验通过后**直接给商家发平台通知**，无需用户确认。"""
    return _service().prepare_urge_shipment(order_no)


@tool("prepare_urge_refund", args_schema=_OrderNoArgs)
def prepare_urge_refund(order_no: str) -> str:
    """催退款：校验通过后**直接给商家发平台通知**，无需用户确认。

    订单处于退款中（REFUNDING）或售后中（AFTER_SALE，含售后单待审核）时调用；
    用户抱怨退款慢、问为什么还没退款 / 还没到账时也应主动调用，不要只答复状态。
    """
    return _service().prepare_urge_refund(order_no)


@tool("watch_order", args_schema=_WatchArgs)
def watch_order(order_no: str, event: str = "SHIPPED") -> str:
    """关注订单进展：发货 / 退款完成后系统主动回访用户（7 天有效）。

    用户明确说「发货了告诉我 / 退款到账告诉我」时调用；催办工具成功后
    Java 已自动关注，不要再重复调用。
    """
    return _service().watch_order(order_no, event)


@tool("prepare_refunds", args_schema=_BatchOrderNosArgs)
def prepare_refunds(order_nos: list[str]) -> str:
    """批量准备退款申请草稿（逐单一张确认卡片，**不会提交**）。"""
    return _service().prepare_refunds(order_nos)


@tool("prepare_urge_shipments", args_schema=_BatchOrderNosArgs)
def prepare_urge_shipments(order_nos: list[str]) -> str:
    """批量催发货：逐单校验通过后**直接给商家发平台通知**，无需确认。"""
    return _service().prepare_urge_shipments(order_nos)


@tool("prepare_urge_refunds", args_schema=_BatchOrderNosArgs)
def prepare_urge_refunds(order_nos: list[str]) -> str:
    """批量催退款：逐单校验通过后**直接给商家发平台通知**，无需确认。

    每单都要求处于退款中（REFUNDING）或售后中（AFTER_SALE）；用户抱怨多笔退款慢时用。
    """
    return _service().prepare_urge_refunds(order_nos)
