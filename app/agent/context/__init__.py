"""本轮执行上下文（ContextVar）。

只放**进程内、随一轮对话生灭**的状态；跨轮持久化在 `memory/`，
无状态契约在 `common/`。

ContextVar 对象不对外暴露：开轮 `open_*`、收轮 `close_*` 成对使用，
读取只走 `current_*` / `*_enabled` 访问器，避免工具自己 set/reset 造成泄漏。

分层原因：LangGraph 的 `copy_context()` 会把 ContextVar 带到子线程，
set/reset 必须由唯一 owner（`run_main_agent`）管理；这类有生命周期的状态
不适合塞进无状态的 `common/`。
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
from app.agent.context.turn import (
    TurnContextTokens,
    capture_evidence_enabled,
    close_turn_context,
    current_history_product,
    current_prior_answer,
    current_user_question,
    open_turn_context,
    web_search_enabled,
)

__all__ = [
    "TurnCollectors",
    "TurnContextTokens",
    "add_form",
    "add_product_cards",
    "add_sub_images",
    "add_sub_outcome",
    "capture_evidence_enabled",
    "close_collectors",
    "close_turn_context",
    "current_forms",
    "current_history_product",
    "current_prior_answer",
    "current_user_question",
    "merge_forms",
    "open_collectors",
    "open_turn_context",
    "web_search_enabled",
]
