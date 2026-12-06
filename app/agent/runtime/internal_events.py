"""Java 内部事件：不进模型、不存用户消息，只执行对应的订单动作图。

催发货 / 催退款确认事件只服务升级前遗留的 `PENDING_CONFIRM` 草稿（Java V49 已统一
置为 CANCELLED）；新流程在 prepare 内直接发送平台通知，不再触发这两个事件。
"""
import json

from app.agent.common.events import build_turn_result
from app.agent.tools.order.graphs.order_confirmed import run_order_confirmed
from app.agent.tools.order.graphs.refund import run_urge_refund
from app.agent.tools.order.graphs.shipment import run_urge_shipment
from app.agent.tools.order.graphs.watch_fired import run_order_watch_fired
from app.core.logger import logger

NODE_NAME = "main_agent"


def _run_internal_event(session_id: str, event: str, payload: str,
                        user_id: str, tenant_id: str, run_id: str, emit) -> dict:
    """Java 发来的内部事件：不进模型、不存用户消息，只执行对应的动作图。

    目前有「催发货确认」「催退款确认」「下单确认」「订单进展回访」：
    - 催发货 / 催退款：agent 图先调用 Java 的发送工具（Java 校验并落库），
      再生成「完成 + 代商家致歉」回复，由 graph 写入 assistant 历史；
    - 下单确认：订单已由 Java 创建，agent 只把订单结果写成 assistant 历史；
    - 订单进展回访：Java 在发货 / 退款完成后发来事实，agent 用固定模板写回访，
      不跑模型，也不让模型编物流或金额。

    调用方（run_main_agent）已把 tool ticket 放进 ContextVar，工具回调会带回 Java。
    """
    runners = {
        "urge-shipment-confirmed": (run_urge_shipment, "催发货"),
        "urge-refund-confirmed": (run_urge_refund, "催退款"),
    }
    entry = runners.get(event)
    if entry is None and event not in ("order-confirmed", "order-watch-fired"):
        detail = f"未知内部事件：{event}"
        logger.warning(f"[{NODE_NAME}] {detail}")
        emit({"type": "error", "detail": detail})
        return build_turn_result(outcome="error", run_id=run_id, error=detail)

    if event == "order-confirmed":
        label = "下单确认"
    elif event == "order-watch-fired":
        label = "订单进展回访"
    else:
        label = entry[1]
    try:
        data = json.loads(payload or "{}")
        if event == "order-confirmed":
            reply = run_order_confirmed(
                session_id=session_id,
                user_id=str(user_id or ""),
                tenant_id=str(tenant_id or ""),
                orders=data.get("orders") or [],
            )
        elif event == "order-watch-fired":
            reply = run_order_watch_fired(
                session_id=session_id,
                user_id=str(user_id or ""),
                tenant_id=str(tenant_id or ""),
                payload=data,
            )
        else:
            runner, _ = entry
            reply = runner(
                session_id=session_id,
                user_id=str(user_id or ""),
                tenant_id=str(tenant_id or ""),
                action_no=str(data.get("actionNo") or ""),
            )
        emit({"type": "final", "text": reply})
        return build_turn_result(outcome="internal_event", run_id=run_id, reply=reply)
    except Exception as e:
        detail = f"{type(e).__name__}: {e}"
        logger.error(f"[{NODE_NAME}] {label}执行失败：{detail}", exc_info=True)
        emit({"type": "error", "detail": f"{label}执行失败"})
        return build_turn_result(outcome="error", run_id=run_id, error=detail)
