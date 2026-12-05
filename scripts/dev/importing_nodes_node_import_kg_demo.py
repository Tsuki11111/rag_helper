"""手工联调脚本：原 app/importing/nodes/node_import_kg.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.importing.nodes.node_import_kg as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：喂假切片跑完整抽取与落库（不需要 Milvus，只需要 Neo4j）

前置：ItsMyGo/dev-infra 启动 neo4j（docker compose --env-file .env --profile kg up -d neo4j）
"""
from app.clients.neo4j_clients import count_graph_by_file_titles, delete_doc_graph
from app.importing.state import create_default_state
from app.utils.task_utils import clear_task

TEST_FILE = "kg_节点测试文档"
task_id = "kg_node_test"

chunks = [
    {"chunk_id": "kg_node_1", "title": "## 3.4.2 装入半幅烫金膜盒", "parent_title": "# 操作",
     "content": "打开烫金膜盒支架盖。将半幅烫金膜盒沿着导轨推入，向下轻推，直到它锁定到位，听到咔哒声即表示安装完成。"},
    {"chunk_id": "kg_node_2", "title": "## 更换电池", "parent_title": "# 维护",
     "content": "关闭设备电源并拔掉电源适配器。用十字螺丝刀卸下后盖上的4颗螺丝，取出旧电池，更换为同型号电池后重新装回后盖。"},
    {"chunk_id": "kg_node_3", "title": "## 目录", "parent_title": "# 前言",
     "content": "前言 / 安全须知 / 使用设备 / 维护保养"},
]

st = create_default_state(task_id=task_id, file_title=TEST_FILE,
                          item_name="Brother HAK 180 烫金机", chunks=chunks)

logger.info("=" * 70)
logger.info("[测试] 开始验证 node_import_kg")
problems = []

try:
    node_import_kg(st)
    counts = count_graph_by_file_titles([TEST_FILE]).get(TEST_FILE, {})
    logger.info(f"[测试] 图谱统计：{counts}")

    if counts.get("chunks") != len(chunks):
        problems.append(f"Chunk 数不符：{counts.get('chunks')} != {len(chunks)}")
    if not counts.get("entities"):
        problems.append("没有抽到任何实体")
    if counts.get("entities", 0) < 5:
        problems.append(f"实体数偏少（{counts.get('entities')}），抽取可能失败")

    # 幂等：再跑一次，图谱不应累积。
    # 注意实体数会有小幅波动——抽取走 LLM，两次调用结果本就不完全一致；
    # 写库本身的幂等已在 neo4j_clients 自测里用固定数据精确验证过，
    # 这里只校验「没有累积」这个端到端性质。
    node_import_kg(create_default_state(task_id=task_id, file_title=TEST_FILE,
                                        item_name="Brother HAK 180 烫金机", chunks=chunks))
    counts2 = count_graph_by_file_titles([TEST_FILE]).get(TEST_FILE, {})
    logger.info(f"[测试] 二次运行后统计：{counts2}")
    if counts2.get("chunks") != len(chunks):
        problems.append(f"二次运行 Chunk 数不符：{counts2.get('chunks')} != {len(chunks)}")
    if counts2.get("entities", 0) >= counts.get("entities", 0) * 2:
        problems.append(f"图谱出现累积（幂等失败）：{counts} -> {counts2}")
except Exception as e:
    problems.append(f"执行异常：{e}")
finally:
    delete_doc_graph(TEST_FILE)
    clear_task(task_id)

for p in problems:
    logger.error(f"[测试] [FAIL] {p}")
if not problems:
    logger.success("[测试] [PASS] node_import_kg 验证通过（含幂等）")
logger.info("=" * 70)
