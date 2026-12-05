"""app.clients.redis_clients 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.clients.redis_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_connection() -> list:
    """Redis 在时能拿到客户端；连不上时 `is_available` 返回 False 且不抛"""
    problems = []
    try:
        if is_available():
            client = get_redis()
            client.set("selftest:redis_clients", "1", ex=30)
            if client.get("selftest:redis_clients") != "1":
                problems.append("写入后读回不是 '1'")
            client.delete("selftest:redis_clients")
        else:
            # 可用性探测本身不该抛 —— 这是它存在的意义
            if _cooldown.is_open():
                pass        # 处于熔断期也算正常，不判问题
    except Exception as e:
        problems.append(f"连接自测失败：{type(e).__name__}: {e}")
    return problems


def _check_unavailable_is_fast() -> list:
    """
    连不上时必须**快速失败**，不能把调用方拖满超时。

    在独立进程里验（见 regression 里那条用例的说明）—— 这里只做静态检查：
    超时常量必须显式设过小值。
    """
    problems = []
    if not (0 < SOCKET_TIMEOUT_SEC <= 5):
        problems.append(f"SOCKET_TIMEOUT_SEC 应为小值，当前 {SOCKET_TIMEOUT_SEC}")
    if not (0 < CONNECT_FAILURE_COOLDOWN_SEC <= 300):
        problems.append(f"CONNECT_FAILURE_COOLDOWN_SEC 不合理，当前 {CONNECT_FAILURE_COOLDOWN_SEC}")
    if "GET" not in clear_active_lua():
        problems.append("CAS 脚本内容不对（拿不到预期脚本）")
    return problems


PURE_CHECKS = [
    ("_check_connection", _check_connection),
    ("_check_unavailable_is_fast", _check_unavailable_is_fast),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_redis_clients_pure(name, fn, assert_passed):
    assert_passed(fn)
