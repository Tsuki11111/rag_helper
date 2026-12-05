"""手工联调脚本：原 app/clients/mongo_dedup_clients.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.clients.mongo_dedup_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""本地测试：打印现有去重记录"""
logger.info(f"去重集合：{storage_config.mongo_db_name}.{COLLECTION_NAME}")
records = list_documents()
logger.info(f"当前已导入文档记录数：{len(records)}")
for r in records:
    logger.info(
        f"  {r.get('file_title')} | 产品={r.get('item_name')} | 切片={r.get('chunk_count')} | "
        f"{r.get('status')} | {r.get('imported_at')}"
    )
