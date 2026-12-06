"""导购首跳强制检索中间件（2026-12-06）。

**要解决的问题**：会话历史里已经有商品推荐、或上一轮说过「资料未覆盖」时，
模型有时会跳过 `search_products`，直接拿历史商品（甚至凭上一轮的失败结论）
回答。终稿接地（GroundingMiddleware）只认**本轮**工具返回，于是整段商品介绍
被判定无依据、删成「本轮资料未覆盖」——用户看到的就是「客服明明推荐过，却说
查不到」。

**为什么用重试而不是 tool_choice**：DeepSeek 官方 API 实测忽略 `tool_choice`
（`"required"` 与具名函数都返回空 tool_calls），提示词约束也不稳定（同一提示
词下模型时搜时不搜）。这里用 LangChain 的 `wrap_model_call` 原语做确定性兜底：
模型第一跳（或工具轮之后）如果没有走检索就想直接回答，把这次生成作废，追加
一条强指令后重新问一次；第二次通常就会先调用 `search_products`。

**边界**：
- 只在导购意图（推荐 / 购买 / 价格 / 库存 / 序号选择）时触发；使用、售后、
  订单、政策类问题一律不干预，避免把普通问答逼成商品搜索。
- 本轮已经检索过（`search_products` / `semantic_search_products` 有返回）就
  不再重试；已经准备过草稿（`prepare_*`）也不再重试，避免打乱订单流程。
- 每次模型调用最多重试一次；重试指令只出现在本次模型请求里，不写进会话状态。
"""
import re

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.core.logger import logger

NODE_NAME = "shopping_guard"

# 判定「本轮已经检索过」的工具名
SEARCH_TOOL_NAMES = {"search_products", "semantic_search_products"}

# 导购意图词：出现任意一个就认为用户在挑商品
_SHOPPING_TERMS = (
    "推荐", "选购", "挑选", "购买", "入手",
    "买", "哪款", "哪个好", "哪一款", "哪种好",
    "有货", "现货", "库存", "多少钱", "价格", "价位", "预算",
    "性价比", "便宜",
)

# 非导购意图词：使用 / 售后 / 订单 / 政策类问题，即使带「买 / 价格」也不强制检索
_OTHER_TERMS = (
    "怎么用", "怎么装", "安装", "说明书", "故障", "维修", "参数", "设置",
    "不会用", "坏了", "报修", "配网", "复位", "使用",
    "订单", "物流", "快递", "发货", "退款", "退货", "换货", "售后",
    "发票", "运费", "政策", "规则", "条款", "隐私", "协议",
    "优惠券", "活动",
)

# 序号选择：「1」「第一款」「第三个吧」——整句只有序号，才算选中了推荐列表
_SELECTION_RE = re.compile(
    r"^\s*(?:第\s*)?[0-9一二三四五六七八九十]+\s*(?:款|个|台|号)?"
    r"\s*(?:吧|了)?\s*[。.!！]?\s*$")

# 指代选择：「就这个」「就要它」
_POINTER_RE = re.compile(r"就(?:这个|它|选它|要这个)|^就要它")

# 回忆 / 元问题：「我刚才让你推荐什么了」「上一轮聊过什么」
# 这类问题问的是**本会话**的对话本身，不是新的导购请求，不能触发强制检索
_RECALL_RE = re.compile(
    r"(刚才|刚刚|上一轮|上一条|前面)[^。！？\n]{0,12}(说|问|让|聊|推荐|提)"
    r"[^。！？\n]{0,10}(什么|啥|哪些|哪几)"
    r"|(聊过|说过|问过|推荐过)[^。！？\n]{0,6}(什么|啥)")

# 重试指令：只发给模型，不展示给用户
_RETRY_INSTRUCTION = (
    "【必须重新检索】你还没有查询本轮的在售商品，不能直接回答这个问题。"
    "请立即调用 `search_products`（keyword 用用户问题里的品类词），"
    "拿到本轮真实的商品、价格、库存和 skuId 后再回答；"
    "不要引用历史消息里的商品名称、价格或库存，也不要只反问用户。"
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


def _recent_recommendation(messages: list) -> bool:
    """最近一条有文本的 AI 消息里有没有商品链接（判断「序号」是不是在选商品）。"""
    for message in reversed(messages):
        if isinstance(message, AIMessage) and _text(message).strip():
            return "/product/" in _text(message)
    return False


def is_shopping_intent(text: str, messages: list = None) -> bool:
    """这句话是不是导购请求（纯关键词启发；宁可少触发，不误伤其他问答）。"""
    text = (text or "").strip()
    if not text:
        return False

    # 序号 / 指代选择：只有上一条 AI 回复确实推荐了商品时才算
    if messages is not None and _recent_recommendation(messages):
        if _SELECTION_RE.match(text) or _POINTER_RE.search(text):
            return True

    # 回忆 / 元问题问的是对话本身，不是导购；避免为了「回忆」去检索商品
    if _RECALL_RE.search(text):
        return False

    # 使用 / 售后 / 订单 / 政策问题优先排除（「我买的路由器怎么装」不是导购）
    if any(term in text for term in _OTHER_TERMS):
        return False
    return any(term in text for term in _SHOPPING_TERMS)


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


class ShoppingSearchGuardMiddleware(AgentMiddleware):
    """导购意图下「没检索就直接回答」的生成作废，追加强指令重问一次。"""

    def _retry_request(self, request, response):
        """需要重试时返回改写后的请求；否则返回 None。"""
        messages = list(request.messages or [])
        if not messages:
            return None
        # 只处理「本轮用户消息之后的第一跳」和「工具执行后的下一跳」；
        # 其余形态（例如表单恢复）不动。
        if not isinstance(messages[-1], (HumanMessage, ToolMessage)):
            return None
        user_index = _last_user_index(messages)
        if user_index < 0:
            return None

        user_text = _text(messages[user_index])
        if not is_shopping_intent(user_text, messages[:user_index + 1]):
            return None

        executed = _tool_names_after(messages, user_index + 1)
        if executed & SEARCH_TOOL_NAMES:
            return None                      # 本轮搜过了，回答直接放行
        if any(name.startswith("prepare_") for name in executed):
            return None                      # 草稿已经准备，别再打断订单流程

        ai = _last_ai(response)
        if ai is None:
            return None
        if any(call.get("name") in SEARCH_TOOL_NAMES for call in ai.tool_calls or []):
            return None                      # 模型这次就决定去搜，不用干预

        logger.info(f"[{NODE_NAME}] 导购意图未检索即作答，追加强指令重问一次"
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
