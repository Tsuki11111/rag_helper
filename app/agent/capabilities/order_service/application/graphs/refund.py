"""催退款执行图。

用户在平台确认催退款后，Java 通过 gRPC 内部事件 `urge-refund-confirmed` 触发本图：

    node_send_refund_message（agent 调 Java 发送工具，Java 校验并落库）
        → node_compose_refund_reply（完成 / 失败 + 代商家致歉）
        → node_save_reply（assistant 历史）

只有 REFUNDING（退款中）订单能走到这里；Java 发送工具会再次校验状态。
"""
from langgraph.constants import END
from langgraph.graph import StateGraph

from app.agent.capabilities.order_service.application.nodes.node_compose_refund_reply import (
    node_compose_refund_reply,
)
from app.agent.capabilities.order_service.application.nodes.node_save_reply import (
    node_save_reply,
)
from app.agent.capabilities.order_service.application.nodes.node_send_refund_message import (
    node_send_refund_message,
)
from app.agent.capabilities.order_service.domain.state import (
    UrgeRefundState,
    create_urge_refund_state,
)

builder = StateGraph(UrgeRefundState)
builder.add_node("node_send_refund_message", node_send_refund_message)
builder.add_node("node_compose_refund_reply", node_compose_refund_reply)
builder.add_node("node_save_reply", node_save_reply)

builder.set_entry_point("node_send_refund_message")
builder.add_edge("node_send_refund_message", "node_compose_refund_reply")
builder.add_edge("node_compose_refund_reply", "node_save_reply")
builder.add_edge("node_save_reply", END)

_urge_refund_app = None

def get_urge_refund_app():
    """惰性编译；一次性内部事件，不需要 checkpointer。"""
    global _urge_refund_app
    if _urge_refund_app is None:
        _urge_refund_app = builder.compile()
    return _urge_refund_app

def run_urge_refund(session_id: str, user_id: str, tenant_id: str,
                    action_no: str) -> str:
    result = get_urge_refund_app().invoke(create_urge_refund_state(
        session_id=session_id,
        user_id=user_id or "",
        tenant_id=tenant_id or "",
        action_no=action_no or "",
    ))
    return result["reply"]
