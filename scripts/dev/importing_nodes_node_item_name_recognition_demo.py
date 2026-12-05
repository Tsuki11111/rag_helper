"""手工联调脚本：原 app/importing/nodes/node_item_name_recognition.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_item_name_recognition as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试入口：依赖已切分好的chunks.json与本地Milvus，无需MinIO/PDF
"""
import json
import os

from app.utils.path_util import PROJECT_ROOT

# 切分节点的备份现在按文档隔离存放，这里指向 HAK180 那份
test_chunks_path = os.path.join(PROJECT_ROOT, "output", "hak180使用说明书", "chunks.json")
if not os.path.exists(test_chunks_path):
    logger.error(f"[{NODE_NAME}] [__main__] 本地测试 - 测试文件不存在：{test_chunks_path}")
else:
    with open(test_chunks_path, 'r', encoding='utf-8') as f:
        test_chunks = json.load(f)
    test_state = {
        "task_id": "test_task_123456",
        "file_title": "hak180使用说明书",
        "chunks": test_chunks,
        "item_name": "",
        "item_name_embedding": [],
        "item_name_saved": False,
    }
    result_state = node_item_name_recognition(test_state)
    logger.info(f"[{NODE_NAME}] [__main__] 本地测试完成 - item_name={result_state['item_name']}")
    embedding = result_state['item_name_embedding']
    logger.info(f"[{NODE_NAME}] [__main__] 本地测试完成 - 向量条数={len(embedding)}，维度={len(embedding[0]) if embedding else 0}")
    logger.info(f"[{NODE_NAME}] [__main__] 本地测试完成 - 是否写入Milvus={result_state['item_name_saved']}")
