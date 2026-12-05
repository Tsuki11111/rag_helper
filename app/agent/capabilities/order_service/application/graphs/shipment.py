"""催发货执行图（M8）。

用户在平台确认催发货后，Java 通过 gRPC 内部事件 `urge-shipment-confirmed` 触发本图：

    node_send_merchant_message（agent 调 Java 发送工具，Java 校验并落库）
        → node_compose_reply（完成 / 失败 + 代商家致歉）
        → node_save_reply（assistant 历史）

真正写聊天表仍在 Java：agent 只调 `/internal/agent/actions/urge-shipment/send`，
由 Java 校验动作归属、订单状态和幂等后以 `senderType=AGENT` 落库。
"""
from langgraph.constants import END
from langgraph.graph import StateGraph

from app.agent.capabilities.order_service.application.nodes.node_compose_reply import (
    node_compose_reply,
)
from app.agent.capabilities.order_service.application.nodes.node_save_reply import (
    node_save_reply,
)
from app.agent.capabilities.order_service.application.nodes.node_send_merchant_message import (
    node_send_merchant_message,
)
from app.agent.capabilities.order_service.domain.state import (
    UrgeShipmentState,
    create_urge_shipment_state,
)

builder = StateGraph(UrgeShipmentState)
builder.add_node("node_send_merchant_message", node_send_merchant_message)
builder.add_node("node_compose_reply", node_compose_reply)
builder.add_node("node_save_reply", node_save_reply)

builder.set_entry_point("node_send_merchant_message")
builder.add_edge("node_send_merchant_message", "node_compose_reply")
builder.add_edge("node_compose_reply", "node_save_reply")
builder.add_edge("node_save_reply", END)

_urge_app = None

def get_urge_shipment_app():
    """惰性编译；本图是一次性内部事件，不需要 checkpointer。"""
    global _urge_app
    if _urge_app is None:
        _urge_app = builder.compile()
    return _urge_app

def run_urge_shipment(session_id: str, user_id: str, tenant_id: str,
                      action_no: str) -> str:
    result = get_urge_shipment_app().invoke(create_urge_shipment_state(
        session_id=session_id,
        user_id=user_id or "",
        tenant_id=tenant_id or "",
        action_no=action_no or "",
    ))
    return result["reply"]
