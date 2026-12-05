"""手工联调脚本：原 app/importing/nodes/node_import_milvus.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_import_milvus as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试入口：串起切分→产品识别→向量化→入库，验证完整链路
依赖：本地Milvus已启动、已执行create_collections.py建库
"""
import json
import os

from app.utils.path_util import PROJECT_ROOT

# 切分节点的备份现在按文档隔离存放，这里指向 HAK180 那份
test_chunks_path = os.path.join(PROJECT_ROOT, "output", "hak180使用说明书", "chunks.json")
if not os.path.exists(test_chunks_path):
    logger.error(f"[{NODE_NAME}] [__main__] 测试文件不存在：{test_chunks_path}")
else:
    with open(test_chunks_path, 'r', encoding='utf-8') as f:
        test_chunks = json.load(f)

    # chunks.json 不含item_name和向量，这里模拟节点5、节点6的产出
    for chunk in test_chunks:
        chunk.setdefault("item_name", "Brother HAK 180 烫金机")

    from app.importing.nodes.node_dashscope_embedding import node_dashscope_embedding
    test_state = {"task_id": "test_task_milvus_001", "chunks": test_chunks}
    test_state = node_dashscope_embedding(test_state)

    # 入库
    result_state = node_import_milvus(test_state)
    result_chunks = result_state.get("chunks", [])
    with_id = sum(1 for c in result_chunks if c.get("chunk_id"))
    logger.info(f"[{NODE_NAME}] [__main__] 入库切片数：{len(result_chunks)} | 已回填chunk_id数：{with_id}")
    logger.info(f"[{NODE_NAME}] [__main__] 首个切片chunk_id={result_chunks[0].get('chunk_id')}")

    # 回查集合实际记录数
    client = get_milvus_client()
    rows = client.query(
        collection_name=CHUNKS_COLLECTION_NAME,
        filter='item_name != ""',
        output_fields=["chunk_id", "title", "item_name"],
        limit=3,
    )
    logger.info(f"[{NODE_NAME}] [__main__] 集合中回查到的切片样例：{rows}")
