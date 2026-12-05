"""下单确认内部事件（M9 二期）。

Java 在用户确认订单草稿、真正创建订单后，通过 gRPC 内部事件
`order-confirmed` 触发本模块。订单已经在 Java 侧创建完成，agent 不再调用任何工具，
只负责把结果写成一条 assistant 历史，让聊天里能看到「下单成功 + 订单号 + 去支付」。

内部事件不保存用户消息；和催发货 / 催退款一样，用户历史里只出现买小购的回复。
"""
from app.clients.mongo_history_clients import save_chat_message

def _format_order(order: dict, index: int) -> str:
    order_no = str(order.get("orderNo") or "").strip()
    amount = order.get("totalAmount")
    title = f"订单 {order_no}" if order_no else f"第 {index} 笔订单"
    amount_text = f"¥{amount}" if amount not in (None, "") else "金额以订单页为准"
    return f"- {title}：应付 {amount_text}"

def run_order_confirmed(session_id: str, user_id: str, tenant_id: str,
                        orders: list | None = None) -> str:
    orders = orders or []
    if orders:
        lines = [f"下单成功！已为您生成 {len(orders)} 笔订单：", ""]
        lines.extend(_format_order(order, index)
                     for index, order in enumerate(orders, 1)
                     if isinstance(order, dict))
        lines.append("")
    else:
        lines = [
            "下单成功！订单已经生成，请到「我的订单」查看。",
            "",
        ]
    lines.extend([
        "订单状态会随支付、发货更新，请以订单详情页为准；支付后商家才会发货。",
    ])
    reply = "\n".join(lines)
    save_chat_message(
        session_id,
        "assistant",
        reply,
        user_id=user_id or None,
        tenant_id=tenant_id or None,
    )
    return reply
