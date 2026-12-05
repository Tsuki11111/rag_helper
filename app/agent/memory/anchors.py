"""答案锚点（Redis）：同一会话内同一问题的**首次**回答。

只写一次、永远指向第一次回答，不随轮次滚动 —— 滚动传上一次的答案会形成
「传话游戏」，多轮后越漂越远。锚点只用来核对口径，证据变了仍以新证据为准。

Redis 不可用时静默降级：少一个一致性提示，不影响作答。
"""
import hashlib
import re

from app.clients.redis_clients import (
    REDIS_DOWN_ERRORS,
    TaskStoreUnavailable,
    get_redis,
    note_store_failure,
)
from app.core.logger import logger

ANSWER_ANCHOR_PREFIX = "rag:answer-anchor:v1"
ANSWER_ANCHOR_TTL = 24 * 3600
ANSWER_ANCHOR_MAX_CHARS = 1200

NODE_NAME = "memory.anchors"


def _normalize_question(text: str) -> str:
    """只抹掉空白差异；不做同义改写 —— 锚点按「完全相同的问题」命中，宁可少命中。"""
    return re.sub(r"\s+", "", text or "")


def _answer_anchor_key(session_id: str, message: str) -> str:
    digest = hashlib.sha1(_normalize_question(message).encode("utf-8")).hexdigest()
    return f"{ANSWER_ANCHOR_PREFIX}:{session_id}:{digest}"


def load_prior_answer(session_id: str, message: str) -> str:
    try:
        raw = get_redis().get(_answer_anchor_key(session_id, message))
    except TaskStoreUnavailable:
        return ""
    except REDIS_DOWN_ERRORS as e:
        note_store_failure(e)
        return ""
    return (raw or "").strip()[:ANSWER_ANCHOR_MAX_CHARS]


def save_prior_answer(session_id: str, message: str, answer: str) -> None:
    answer = (answer or "").strip()
    if not answer:
        return
    try:
        get_redis().set(
            _answer_anchor_key(session_id, message),
            answer[:ANSWER_ANCHOR_MAX_CHARS],
            nx=True,
            ex=ANSWER_ANCHOR_TTL,
        )
    except TaskStoreUnavailable:
        pass
    except REDIS_DOWN_ERRORS as e:
        note_store_failure(e)
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 答案锚点写入失败：{e}")
