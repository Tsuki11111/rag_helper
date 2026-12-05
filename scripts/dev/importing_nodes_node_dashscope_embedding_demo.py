"""手工联调脚本：原 app/importing/nodes/node_dashscope_embedding.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_dashscope_embedding as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试入口：依赖已切分并完成产品名识别的chunks，无需MinIO/PDF/Milvus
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

    # chunks.json 是文档切分节点的产物，不含item_name，这里模拟节点5的回填结果
    for chunk in test_chunks:
        chunk.setdefault("item_name", "Brother HAK 180 烫金机")

    test_state = {
        "task_id": "test_task_embedding_001",
        "chunks": test_chunks,
        "file_title": "hak180使用说明书",
    }
    result_state = node_dashscope_embedding(test_state)
    result_chunks = result_state.get("chunks", [])

    logger.info(f"[{NODE_NAME}] [__main__] 待处理切片数：{len(test_chunks)} | 实际处理切片数：{len(result_chunks)}")
    with_vector = sum(1 for c in result_chunks if c.get("dense_vector"))
    logger.info(f"[{NODE_NAME}] [__main__] 已绑定dense_vector的切片数：{with_vector}")
    first = result_chunks[0]
    logger.info(f"[{NODE_NAME}] [__main__] 首个切片字段：{list(first.keys())}")
    logger.info(f"[{NODE_NAME}] [__main__] 首个切片向量维度：{len(first.get('dense_vector') or [])}")
