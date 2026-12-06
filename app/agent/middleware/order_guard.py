"""订单 / 催办意图守卫（2026-12-06）。

**要解决的问题**：用户问「那我买的笔记本怎么还没有发货」时，模型有时不在本轮
`query_orders`，直接拿历史消息里的订单 / 物流状态回答。终稿接地只认本轮工具返回，
历史事实被判为无依据，用户看到「具体发货状态我这边暂时没法确认」，也没有真正触发
催发货。根因不是模型不认识「催发货」，而是它**跳过了本轮查单**。同理，用户抱怨
「怎么还不退款」时也可能只查售后状态、不催商家。

**为什么用重试而不是 tool_choice**：同 ShoppingSearchGuardMiddleware，DeepSeek 官方
API 实测忽略 `tool_choice`，提示词约束也不稳定。这里用 LangChain 的 `wrap_model_call`
做确定性兜底：订单 / 发货意图下，第一跳或工具轮之后没有调用任何订单工具就想作答，
就把这次生成作废，追加一条强指令重问一次。

**边界**：
- 只处理发货、物流、快递、到货、收货、订单、催等意图；规则 / 政策 / 时效 / 运费类
  问题不触发；回忆 / 元问题（「我刚才问的订单是什么」）不触发。
- 本轮已经调用过 `query_orders` 或催办工具就放行，不打断正常的订单流程。
- 每次模型调用最多重试一次；重试指令只出现在本次模型请求里，不落检查点。
"""
import re

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.core.logger import logger

NODE_NAME = "order_guard"

# 本轮已经查过 / 已经催过，就不再要求重试
ORDER_TOOL_NAMES = {
    "query_orders",
    "query_after_sales",
    "prepare_urge_shipment",
    "prepare_urge_refund",
    "prepare_urge_shipments",
    "prepare_urge_refunds",
    "watch_order",
}

# 订单 / 发货 / 退款意图词：出现任意一个就认为用户在问订单或催办
_ORDER_TERMS = ("发货", "物流", "快递", "到货", "收货", "订单", "催", "售后", "退款")

# 规则 / 政策 / 费用类问题：即使带「发货 / 快递」也不强制查订单
_POLICY_TERMS = (
    "规则", "政策", "条款", "运费", "费用", "多少钱", "包邮", "时效", "到账",
    "多久", "多长时间", "怎么寄", "寄件", "寄回",
)

# 明确的催办 / 不满信号：和「时效 / 多久」同时出现时仍按订单意图处理
# （例如「几天了怎么还没发货」）
_URGENCY_TERMS = ("还没", "没有发", "没发", "没收到", "没到", "催", "太慢", "一直",
                  "还不", "这么久了", "多久了")

# 回忆 / 元问题：「我刚才问的订单是什么」问的是对话本身，不是新的查单请求
_RECALL_RE = re.compile(
    r"(刚才|刚刚|上一轮|上一条|前面)[^。！？\n]{0,12}(说|问|让|聊|提|查)"
    r"[^。！？\n]{0,10}(什么|啥|哪些|哪几)"
    r"|(聊过|说过|问过|查过)[^。！？\n]{0,6}(什么|啥)")

# 重试指令：只发给模型，不展示给用户
_RETRY_INSTRUCTION = (
    "【必须先查本轮订单】你还没有查询本轮订单，不能直接用历史消息里的订单号、"
    "状态或物流回答。请立即调用 `query_orders`（用户提到商品 / 品类时，按商品名匹配订单）"
    "查看当前用户最近的订单；如果用户在问售后进度、退款到账或给了 AS 开头的售后单号，"
    "先调用 `query_after_sales`。然后：待发货的订单调用 `prepare_urge_shipment` 直接催商家"
    "（免确认），并按回访话术回复；订单处于退款中（REFUNDING）或售后中（AFTER_SALE，"
    "含售后单待审核）且用户抱怨退款慢 / 问为什么还没退款时，直接调用 `prepare_urge_refund`"
    " 催商家，不要只答复状态；已发货 / 已完成的如实说明状态，不要催；"
    "有多笔可能匹配时列出候选、只问用户是哪一单；没查到就如实说明并请用户提供单号。"
    "不要引用历史消息里的订单、状态或物流。"
)


def _text(message) -> str:
    """LangChain 1.x 的 content 可能是字符串或内容块列表；这里只取纯文本。"""
    content = getattr(message, "content", "")
    return content if isinstance(content, str) else ""


def _last_user_index(messages: list) -> int:
    """本轮用户消息的位置；工具台账、意图都以它之后为准。"""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return index
    return -1


def _tool_names_after(messages: list, start: int) -> set:
    """本轮已经执行过的工具名（工具名靠 tool_call_id 回查 AI 消息）。"""
    names_by_id = {}
    executed = set()
    for message in messages[start:]:
        for call in getattr(message, "tool_calls", None) or []:
            names_by_id[call.get("id")] = call.get("name") or ""
        if isinstance(message, ToolMessage):
            executed.add(names_by_id.get(message.tool_call_id, ""))
    return executed


def _last_ai(response) -> AIMessage | None:
    """这次模型调用产出的最后一条 AI 消息。"""
    for message in reversed(getattr(response, "result", None) or []):
        if isinstance(message, AIMessage):
            return message
    return None


def is_order_intent(text: str) -> bool:
    """这句话是不是在问订单 / 发货 / 催办（纯关键词启发；宁可少触发）。"""
    text = (text or "").strip()
    if not text:
        return False
    if _RECALL_RE.search(text):
        return False
    if not any(term in text for term in _ORDER_TERMS):
        return False
    # 规则 / 政策 / 费用类问题不查订单；但「怎么还没发货」这类不满信号仍算
    if (any(term in text for term in _POLICY_TERMS)
            and not any(term in text for term in _URGENCY_TERMS)):
        return False
    return True


class OrderIntentGuardMiddleware(AgentMiddleware):
    """订单 / 催办意图下「没查单就直接回答」的生成作废，追加强指令重问一次。"""

    def _retry_request(self, request, response):
        """需要重试时返回改写后的请求；否则返回 None。"""
        messages = list(request.messages or [])
        if not messages:
            return None
        # 只处理「本轮用户消息之后的第一跳」和「工具执行后的下一跳」
        if not isinstance(messages[-1], (HumanMessage, ToolMessage)):
            return None
        user_index = _last_user_index(messages)
        if user_index < 0:
            return None

        user_text = _text(messages[user_index])
        if not is_order_intent(user_text):
            return None

        executed = _tool_names_after(messages, user_index + 1)
        if executed & ORDER_TOOL_NAMES:
            return None                      # 本轮查过 / 催过，直接放行

        ai = _last_ai(response)
        if ai is None:
            return None
        if any(call.get("name") in ORDER_TOOL_NAMES for call in ai.tool_calls or []):
            return None                      # 模型这次就决定去查，不用干预

        logger.info(f"[{NODE_NAME}] 订单意图未查单即作答，追加强指令重问一次"
                    f"（question={user_text[:60]}）")
        # 只改这一次模型请求：历史不带重试指令，也不落检查点
        return request.override(
            messages=[*messages, HumanMessage(content=_RETRY_INSTRUCTION)])

    def wrap_model_call(self, request, handler):
        response = handler(request)
        retry = self._retry_request(request, response)
        if retry is None:
            return response
        return handler(retry)

    async def awrap_model_call(self, request, handler):
        response = await handler(request)
        retry = self._retry_request(request, response)
        if retry is None:
            return response
        return await handler(retry)
