"""pytest 公共夹具：真实依赖探测，缺服务时 SKIP 而不是 FAIL。"""
import os

# 测试里关掉彩色控制台日志：loguru 的控制台 sink 会按 Windows 控制台编码写字节，
# pytest 的 fd 捕获按 UTF-8 读回时会解码失败（中文日志尤其容易触发）。
# 文件 / JSON 日志仍按 .env 配置照常写；只影响测试进程的控制台输出。
os.environ.setdefault("LOG_CONSOLE_ENABLE", "False")

import pytest

from app.core.dependency_probe import milvus_problem, mongo_problem, redis_problem


@pytest.fixture(scope="session")
def assert_passed():
    """把 `_check_*` 的「空列表 = 通过」契约翻译成 pytest。

    `__SKIP__: 原因` 只在**没有其它真实问题**时算跳过（数据未就绪），
    否则仍按失败处理。各 `test_*_checks.py` 的检查入口统一用它，避免每个文件各写一份。
    """
    def _assert_passed(fn) -> None:
        problems = fn() or []
        skip_reasons = [p.split(":", 1)[1].strip()
                        for p in problems if p.startswith("__SKIP__:")]
        real = [p for p in problems if not p.startswith("__SKIP__:")]
        if skip_reasons and not real:
            pytest.skip("；".join(skip_reasons))
        assert real == []

    return _assert_passed


@pytest.fixture(scope="session")
def mongo_ready():
    problem = mongo_problem()
    if problem:
        pytest.skip(f"MongoDB 不可用：{problem}")
    return True


@pytest.fixture(scope="session")
def redis_ready():
    problem = redis_problem()
    if problem:
        pytest.skip(f"Redis 不可用：{problem}")
    return True


@pytest.fixture(scope="session")
def milvus_ready():
    problem = milvus_problem()
    if problem:
        pytest.skip(f"Milvus 不可用：{problem}")
    from app.clients.milvus_clients import get_milvus_client
    return get_milvus_client()
