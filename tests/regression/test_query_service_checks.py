"""app.agent.api.query_service 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import time

import pytest

import app.agent.api.query_service as _mod
import app.clients.mongo_checkpoint_clients as _ckpt
from app.clients.mongo_checkpoint_clients import KIND_MONGO
from app.clients.mongo_run_clients import get_query_run_tool

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_delete_session_checkpoints() -> list:
    """
    离线自测：删会话时**真的会去清检查点**（要 Mongo；saver 打桩，不跑图）

    守的是那个静默失效点：**「以为删干净了，其实检查点还在」** —— 不报错、界面也不变样，
    只是那 7 天里它们一直躺着。

    :return: 问题描述列表，空表示通过
    """
    problems = []
    sid = "selftest_del_ckpt"
    col = get_query_run_tool().collection
    col.delete_many({"session_id": sid})
    import asyncio

    class _FakeSaver:
        def __init__(self):
            self.deleted = []

        def delete_thread(self, thread_id):
            self.deleted.append(thread_id)

    fake = _FakeSaver()
    # 补丁必须打在**定义处**（现在实现在 mongo_checkpoint_clients 模块）：
    # 函数查的是自己模块的 globals；改测试模块的 globals 只改到复制来的同名变量。
    real_get_checkpointer = _ckpt.get_checkpointer
    _ckpt.get_checkpointer = lambda: (fake, KIND_MONGO)
    try:
        col.insert_many([
            {"session_id": sid, "trace_id": "selftest_ckpt_1", "outcome": "answered", "ts": time.time()},
            {"session_id": sid, "trace_id": "selftest_ckpt_2", "outcome": "paused", "ts": time.time()},
            {"session_id": "别的会话", "trace_id": "selftest_ckpt_other", "outcome": "answered",
             "ts": time.time()},
        ])
        count = _delete_session_checkpoints(sid)
        expected = {sid, "selftest_ckpt_1", "selftest_ckpt_2"}
        if count != len(expected):
            problems.append(f"应删 {len(expected)} 个检查点线程，实为 {count}")
        if set(fake.deleted) != expected:
            problems.append(f"删的线程不对（会话线程 + 本会话旧 run_id）：{fake.deleted}")
        if "selftest_ckpt_other" in fake.deleted:
            problems.append("删到了别的会话的检查点")

        # **调用点也要守**：helper 写对了但接口里没人调，照样是「以为删干净了」（§3.19 的教训）。
        # 直接 await 那个 handler —— FastAPI 的依赖是路由层加的，函数本身能直接调
        fake.deleted.clear()
        resp = asyncio.run(clear_session_history(
            sid, user={"user_id": "selftest_admin", "role": ROLE_ADMIN,
                       "tenant_id": "t_selftest"}))
        if resp.get("checkpoint_threads_deleted") != len(expected):
            problems.append(
                f"走接口时没有清本会话的检查点：返回 "
                f"{resp.get('checkpoint_threads_deleted')!r}，应为 {len(expected)}"
                "（helper 是不是没被调用？）")
        elif set(fake.deleted) != expected:
            problems.append(f"走接口时删的线程不对：{fake.deleted}")
    except Exception as e:
        problems.append(f"清检查点路径抛异常：{type(e).__name__}: {e}")
    finally:
        _ckpt.get_checkpointer = real_get_checkpointer
        col.delete_many({"session_id": {"$in": [sid, "别的会话"]}})
    return problems


MONGO_CHECKS = [
    ("_check_delete_session_checkpoints", _check_delete_session_checkpoints),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MONGO_CHECKS, ids=[n for n, _ in MONGO_CHECKS])
def test_query_service_mongo(name, fn, mongo_ready, assert_passed):
    assert_passed(fn)
