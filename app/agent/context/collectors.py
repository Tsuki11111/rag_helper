"""本轮执行的产物收集器（ContextVar）。

主 agent 开轮时 `open_collectors()` 建三个空桶；工具 / 子图往里写；
收轮时先从 `TurnCollectors` 取走结果，再 `close_collectors()` 复位。

为什么用可变 list：LangGraph 的 `copy_context()` 到子线程后引用的是同一个对象，
append 依然可见。收集器只服务于**本轮**，跨轮持久化在 `memory/`。
"""
from contextvars import ContextVar, Token
from dataclasses import dataclass, field

# 子图结局：运行记录据此透传「知识盲区」等信号（M4-T3）
_SUB_OUTCOMES: ContextVar = ContextVar("sub_outcomes", default=None)
# 结构化配图（含图注）：随 final 事件与会话存档下发（M5）
_SUB_IMAGES: ContextVar = ContextVar("sub_images", default=None)
# 商品卡片：导购工具交给主 agent 收尾合并
_PRODUCT_CARDS: ContextVar = ContextVar("product_cards", default=None)


@dataclass(frozen=True)
class _CollectorTokens:
    sub_outcomes: Token
    sub_images: Token
    product_cards: Token


@dataclass
class TurnCollectors:
    """一轮的三个产物桶；`tokens` 只用于收轮复位。"""
    sub_outcomes: list
    sub_images: list
    product_cards: list
    tokens: _CollectorTokens = field(repr=False, default=None)


def open_collectors() -> TurnCollectors:
    collectors = TurnCollectors(sub_outcomes=[], sub_images=[],
                                product_cards=[])
    collectors.tokens = _CollectorTokens(
        sub_outcomes=_SUB_OUTCOMES.set(collectors.sub_outcomes),
        sub_images=_SUB_IMAGES.set(collectors.sub_images),
        product_cards=_PRODUCT_CARDS.set(collectors.product_cards),
    )
    return collectors


def close_collectors(collectors: TurnCollectors) -> None:
    tokens = collectors.tokens
    _PRODUCT_CARDS.reset(tokens.product_cards)
    _SUB_IMAGES.reset(tokens.sub_images)
    _SUB_OUTCOMES.reset(tokens.sub_outcomes)


def add_sub_outcome(item: dict) -> None:
    """不在收集上下文（如命令行单跑子图）时静默忽略。"""
    bucket = _SUB_OUTCOMES.get()
    if bucket is not None:
        bucket.append(item)


def add_sub_images(images: list) -> None:
    bucket = _SUB_IMAGES.get()
    if bucket is not None:
        bucket.extend(images or [])


def add_product_cards(cards: list[dict]) -> None:
    bucket = _PRODUCT_CARDS.get()
    if bucket is not None:
        bucket.extend(c for c in cards or [] if isinstance(c, dict))
