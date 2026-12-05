"""表单的一次性认领（Redis）。

历史检查不是原子的：两个并发回传都能在写入 `form_result_for` 前通过
`_find_pending_form`，于是退款 / 改地址各执行一次。这里用 Redis `SET NX`
做原子认领；Redis 不可用时退回历史检查（True），不阻断业务。
"""
from app.clients.redis_clients import (
    REDIS_DOWN_ERRORS,
    TaskStoreUnavailable,
    get_redis,
    note_store_failure,
)
from app.core.logger import logger

NODE_NAME = "memory.forms"


def claim_form(form: dict, ttl_seconds: int) -> bool:
    """原子认领表单；返回 False 表示已被别的请求抢先。"""
    fid = form.get("form_id") or ""
    ttl = int(form.get("expires_in_seconds") or ttl_seconds)
    try:
        return bool(get_redis().set(
            f"rag:form-claim:{fid}", "1", nx=True, ex=max(1, ttl)))
    except TaskStoreUnavailable:
        return True
    except REDIS_DOWN_ERRORS as e:
        note_store_failure(e)
        return True
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 表单认领失败，退回历史检查：{type(e).__name__}: {e}")
        return True


def release_form_claim(form: dict) -> None:
    """工具执行失败时释放认领，让用户可以重试；成功后认领保留到 TTL 结束。"""
    fid = form.get("form_id") or ""
    try:
        get_redis().delete(f"rag:form-claim:{fid}")
    except (TaskStoreUnavailable, *REDIS_DOWN_ERRORS):
        pass
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 表单认领释放失败：{type(e).__name__}: {e}")
