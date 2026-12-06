"""订单关注触发回访（M32）。

Java 在订单状态提交后通过 gRPC 内部事件 `order-watch-fired` 触发本模块。
回访文案刻意用固定模板、不跑模型：物流单号、退款金额是事实，不能让模型编；
模型只负责在用户主动提问时选择是否建立关注。

内部事件不保存用户消息；用户历史里只出现买小购的这条回访。
`watch_action_no` 用来做幂等：同一次关注重复投递时只保留一条 assistant 消息。
"""
from app.clients.mongo_history_clients import get_history_mongo_tool, save_chat_message


def _reply_text(payload: dict) -> str:
    order_no = str(payload.get("orderNo") or "").strip()
    event = str(payload.get("event") or "").strip().upper()
    product_name = str(payload.get("productName") or "").strip()
    product_part = f"（{product_name}）" if product_name else ""
    order_part = f"订单 {order_no}" if order_no else "订单"

    if event == "SHIPPED":
        tracking_no = str(payload.get("trackingNo") or "").strip()
        if tracking_no:
            tracking_line = f"物流单号：{tracking_no}。"
        else:
            tracking_line = "物流信息可能还在更新，您可以在订单详情页查看。"
        return (
            f"让您久等了，您之前让我留意的{order_part}{product_part}已经发货了。\n"
            f"{tracking_line}\n"
            "物流状态更新可能需要一点时间；如果有问题随时找我。"
        )

    if event == "REFUNDED":
        amount = str(payload.get("refundAmount") or "").strip()
        amount_line = f"退款金额 ¥{amount}。" if amount else "退款金额以订单页为准。"
        return (
            f"让您久等了，您之前让我留意的{order_part}{product_part}退款已经完成。\n"
            f"{amount_line}\n"
            "钱款到账时间以支付渠道为准，您可以在订单页查看；如果有问题随时找我。"
        )

    return (
        f"您之前让我留意的{order_part}有新的进展，您可以在订单页查看；"
        "如果有问题随时找我。"
    )


def run_order_watch_fired(session_id: str, user_id: str, tenant_id: str,
                          payload: dict | None = None) -> str:
    data = payload or {}
    action_no = str(data.get("watchActionNo") or "").strip()
    tool = get_history_mongo_tool()

    # 幂等：同一个关注动作已经写过回访，就直接复用原文，不再插一条
    if action_no:
        existing = tool.chat_message.find_one(
            {"session_id": session_id, "watch_action_no": action_no},
            {"text": 1},
        )
        if existing:
            return existing.get("text") or ""

    reply = _reply_text(data)
    save_chat_message(
        session_id,
        "assistant",
        reply,
        user_id=user_id or None,
        tenant_id=tenant_id or None,
        watch_action_no=action_no or None,
    )
    return reply
