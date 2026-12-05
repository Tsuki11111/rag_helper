"""本轮对话的输入与开关（ContextVar）。

由 `run_main_agent` 开轮时设置，工具 / 检索图读取，收轮时复位：

- 联网开关：`/query` 的 `enable_web_search` 随本轮透传给 RAG 工具；
  必须走 ContextVar —— 工具在模型循环里被调起，参数不在调用栈上。
- 用户原话 / 历史主体 / 上一轮答案：透传给检索图做缓存键、续问补主体、一致性参考。
- 证据采集开关：只有 eval 回放时打开，生产默认关闭。

ContextVar 对象不对外暴露，统一用本模块的 open/close 与访问器。
"""
from contextvars import ContextVar, Token
from dataclasses import dataclass

_ENABLE_WEB_SEARCH: ContextVar[bool] = ContextVar("enable_web_search", default=True)
_USER_QUESTION: ContextVar[str] = ContextVar("user_question", default="")
_HISTORY_PRODUCT: ContextVar[dict] = ContextVar("history_product", default=None)
_PRIOR_ANSWER: ContextVar[str] = ContextVar("prior_answer", default="")
_CAPTURE_EVIDENCE: ContextVar[bool] = ContextVar("capture_evidence", default=False)


@dataclass(frozen=True)
class TurnContextTokens:
    """开轮时拿到的复位句柄；收轮必须原样交回 `close_turn_context`。"""
    web_search: Token
    user_question: Token
    history_product: Token
    prior_answer: Token
    capture_evidence: Token


def open_turn_context(*, enable_web_search: bool, user_question: str,
                      history_product: dict | None, prior_answer: str,
                      capture_evidence: bool) -> TurnContextTokens:
    """设置本轮输入与开关，返回复位句柄。"""
    return TurnContextTokens(
        web_search=_ENABLE_WEB_SEARCH.set(bool(enable_web_search)),
        user_question=_USER_QUESTION.set(user_question or ""),
        history_product=_HISTORY_PRODUCT.set(history_product or {}),
        prior_answer=_PRIOR_ANSWER.set(prior_answer or ""),
        capture_evidence=_CAPTURE_EVIDENCE.set(bool(capture_evidence)),
    )


def close_turn_context(tokens: TurnContextTokens) -> None:
    """按打开的反序复位，避免漏掉某个变量。"""
    _CAPTURE_EVIDENCE.reset(tokens.capture_evidence)
    _PRIOR_ANSWER.reset(tokens.prior_answer)
    _HISTORY_PRODUCT.reset(tokens.history_product)
    _USER_QUESTION.reset(tokens.user_question)
    _ENABLE_WEB_SEARCH.reset(tokens.web_search)


def web_search_enabled() -> bool:
    return _ENABLE_WEB_SEARCH.get()


def current_user_question() -> str:
    return _USER_QUESTION.get()


def current_history_product() -> dict:
    return _HISTORY_PRODUCT.get() or {}


def current_prior_answer() -> str:
    return _PRIOR_ANSWER.get()


def capture_evidence_enabled() -> bool:
    return _CAPTURE_EVIDENCE.get()
