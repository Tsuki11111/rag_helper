"""手工联调脚本：原 app/clients/mongo_usage_clients.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.clients.mongo_usage_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# 生产模块已不保留该导入（D46），脚本自行声明
import sys


from pymongo.errors import PyMongoError

days_arg = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
try:
    _print_report(days_arg)
except (UsageStoreUnavailable, PyMongoError) as e:
    # 连不上时给人话，别把 pymongo 的拓扑描述甩给用户（首次尝试超时也是这一类）
    print(f"\n账本连不上：{type(e).__name__}。确认 MongoDB 已启动：docker start mongo\n")
except Exception as e:
    print(f"\n读取账本失败：{e}\n")
