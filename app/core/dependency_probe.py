"""外部依赖探活：Mongo / Redis / Milvus 当前是否可用。

两个消费者：
- `tests/conftest.py`：缺服务时 SKIP 对应用例，需要在跳过信息里写明原因；
- `app/core/regression.py`：依赖不可用的用例标 SKIP，只需要一个布尔判断。

所以统一返回「不可用原因」字符串：空串表示可用，非空可直接拼进跳过信息。
只取异常类型名，不把连接串带进输出。
"""
from app.conf.storage_config import storage_config

# 探活超时。**必须显式设**：pymongo 默认等 30 秒，Mongo 挂着时每条探活都把整轮拖成半分钟。
# 同样的快失败模式见 mongo_usage_clients / mongo_checkpoint_clients。
PROBE_TIMEOUT_MS = 1500


def mongo_problem() -> str:
    """Mongo 不可用原因；空串表示可用。"""
    try:
        from pymongo import MongoClient
        MongoClient(storage_config.mongo_url,
                    serverSelectionTimeoutMS=PROBE_TIMEOUT_MS).admin.command("ping")
        return ""
    except Exception as e:
        return type(e).__name__


def redis_problem() -> str:
    """Redis 不可用原因；空串表示可用。"""
    try:
        from app.clients.redis_clients import is_available
        return "" if is_available() else "未连接"
    except Exception as e:
        return type(e).__name__


def milvus_problem() -> str:
    """Milvus 不可用原因；空串表示可用。"""
    try:
        from app.clients.milvus_clients import get_milvus_client
        return "" if get_milvus_client() is not None else "客户端为 None"
    except Exception as e:
        return type(e).__name__
