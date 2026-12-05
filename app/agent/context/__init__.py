"""本轮执行上下文。

- `turn.py`：`TurnContext`（LangChain `context_schema`，单轮只读输入）；
- `collectors.py`：单轮产物收集器（ContextVar；Phase 2 后继续下沉到 tool artifact）。

跨轮持久化在 `memory/`，无状态契约在 `common/`。
"""
from app.agent.context.collectors import (
    TurnCollectors,
    add_form,
    add_product_cards,
    add_sub_images,
    add_sub_outcome,
    close_collectors,
    current_forms,
    merge_forms,
    open_collectors,
)
from app.agent.context.turn import TurnContext

__all__ = [
    "TurnContext",
    "TurnCollectors",
    "add_form",
    "add_product_cards",
    "add_sub_images",
    "add_sub_outcome",
    "close_collectors",
    "current_forms",
    "merge_forms",
    "open_collectors",
]
