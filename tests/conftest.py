"""pytest 公共夹具：真实依赖探测，缺服务时 SKIP 而不是 FAIL。"""
import pytest

from app.conf.storage_config import storage_config


def _mongo_problem() -> str:
    """返回不可用原因；空串表示可用。只取异常类型名，避免把连接串带进输出。"""
    try:
        from pymongo import MongoClient
        MongoClient(storage_config.mongo_url, serverSelectionTimeoutMS=1000).admin.command("ping")
        return ""
    except Exception as e:
        return type(e).__name__


def _redis_problem() -> str:
    try:
        from app.clients.redis_clients import is_available
        return "" if is_available() else "未连接"
    except Exception as e:
        return type(e).__name__


def _milvus_problem() -> str:
    try:
        from app.clients.milvus_clients import get_milvus_client
        return "" if get_milvus_client() is not None else "客户端为 None"
    except Exception as e:
        return type(e).__name__


@pytest.fixture(scope="session")
def mongo_ready():
    problem = _mongo_problem()
    if problem:
        pytest.skip(f"MongoDB 不可用：{problem}")
    return True


@pytest.fixture(scope="session")
def redis_ready():
    problem = _redis_problem()
    if problem:
        pytest.skip(f"Redis 不可用：{problem}")
    return True


@pytest.fixture(scope="session")
def milvus_ready():
    problem = _milvus_problem()
    if problem:
        pytest.skip(f"Milvus 不可用：{problem}")
    from app.clients.milvus_clients import get_milvus_client
    return get_milvus_client()
