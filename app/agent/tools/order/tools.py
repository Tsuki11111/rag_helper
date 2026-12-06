"""订单工具适配层：对模型暴露的工具统一从这里导出。"""
from app.agent.tools.order.actions import (
    list_addresses,
    prepare_order,
    prepare_refund,
    prepare_refunds,
    prepare_urge_refund,
    prepare_urge_refunds,
    prepare_urge_shipment,
    prepare_urge_shipments,
    watch_order,
)
from app.agent.tools.order.after_sale import query_after_sales
from app.agent.tools.order.query import query_orders

ORDER_TOOLS = [
    query_orders,
    query_after_sales,
    list_addresses,
    prepare_order,
    prepare_refund,
    prepare_urge_shipment,
    prepare_urge_refund,
    prepare_refunds,
    prepare_urge_shipments,
    prepare_urge_refunds,
    watch_order,
]

__all__ = ["ORDER_TOOLS", "query_orders", "query_after_sales", "list_addresses",
           "prepare_order", "prepare_refund", "prepare_urge_shipment",
           "prepare_urge_refund", "prepare_refunds", "prepare_urge_shipments",
           "prepare_urge_refunds", "watch_order"]
