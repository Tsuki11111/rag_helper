"""手工联调脚本：原 app/clients/neo4j_clients.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.clients.neo4j_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：连通性 → 建约束 → 写入假图谱 → 校验幂等 → 清理

前置：ItsMyGo/dev-infra 启动 neo4j（docker compose --env-file .env --profile kg up -d neo4j）
"""
logger.info("=" * 70)
logger.info("[测试] 开始验证 Neo4j 图谱读写")

TEST_FILE = "kg_util_测试文档"
problems = []

if not is_neo4j_available():
    logger.error("[测试] [FAIL] Neo4j 不可用，请先启动容器")
    raise SystemExit(1)
logger.info("[测试] 连通性正常")

if not ensure_neo4j_schema():
    raise SystemExit("[测试] [FAIL] 建约束失败")

chunks = [
    {"chunk_id": "kgtest_1", "title": "## 装入烫金膜盒", "parent_title": "# 操作"},
    {"chunk_id": "kgtest_2", "title": "## 更换电池", "parent_title": "# 维护"},
]
entities = [{"name": "烫金膜盒", "type": "部件"}, {"name": "装入烫金膜盒", "type": "操作"}]
links = [{"name": "烫金膜盒", "chunk_id": "kgtest_1"},
         {"name": "装入烫金膜盒", "chunk_id": "kgtest_1"},
         {"name": "烫金膜盒", "chunk_id": "kgtest_2"}]
rels = [{"src": "装入烫金膜盒", "dst": "烫金膜盒", "type": "使用"}]

def run_once(round_name: str) -> Dict[str, int]:
    res = write_doc_graph(TEST_FILE, "测试产品", chunks, entities, links, rels)
    if not res.get("ok"):
        problems.append(f"{round_name} 写入失败：{res.get('error')}")
        return {}
    return res["stats"]

first = run_once("第一次")
logger.info(f"[测试] 第一次写入：{first}")

# 幂等：同一份数据再写一次，数量不应翻倍
second = run_once("第二次")
logger.info(f"[测试] 第二次写入：{second}")

if first != second:
    problems.append(f"重复写入数量不一致（幂等失败）：{first} != {second}")
if first.get("chunks") != len(chunks):
    problems.append(f"Chunk 数不符：{first.get('chunks')} != {len(chunks)}")
if first.get("entities") != len(entities):
    problems.append(f"Entity 数不符：{first.get('entities')} != {len(entities)}")
if first.get("links") != len(links):
    problems.append(f"挂载边数不符：{first.get('links')} != {len(links)}")
if first.get("relations") != len(rels):
    problems.append(f"关系数不符：{first.get('relations')} != {len(rels)}")

# 批量统计
counts = count_graph_by_file_titles([TEST_FILE, "不存在的文档"])
logger.info(f"[测试] 批量统计：{counts}")
if counts.get(TEST_FILE, {}).get("entities") != len(entities):
    problems.append("批量统计的实体数不对")

# 读回图谱（前端可视化接口依赖它）
g = read_doc_graph(TEST_FILE)
logger.info(
    f"[测试] 读回图谱：available={g['available']} 节点={len(g['nodes'])} "
    f"边={len(g['edges'])} stats={g['stats']}"
)
if not g["available"]:
    problems.append(f"read_doc_graph 返回不可用：{g.get('error')}")
else:
    if g["stats"]["entities"] != len(entities):
        problems.append(f"读回实体数不符：{g['stats']['entities']} != {len(entities)}")
    if g["stats"]["relations"] != len(rels):
        problems.append(f"读回关系数不符：{g['stats']['relations']} != {len(rels)}")
    if g["stats"]["chunks"] != len(chunks):
        problems.append(f"读回切片数不符：{g['stats']['chunks']} != {len(chunks)}")
    node = next((n for n in g["nodes"] if n["name"] == "烫金膜盒"), None)
    if node is None:
        problems.append("读回的节点里找不到「烫金膜盒」")
    elif node["chunk_count"] != 2:
        # 测试数据里「烫金膜盒」挂在 kgtest_1 与 kgtest_2 两个切片上
        problems.append(f"chunk_count 不符：{node['chunk_count']} != 2")
    if not any(e["source"] == "装入烫金膜盒" and e["target"] == "烫金膜盒"
               for e in g["edges"]):
        problems.append("读回的关系里缺「装入烫金膜盒 → 烫金膜盒」")

# 检索侧查询：种子实体 + 一跳邻居
hits = query_kg_chunks(["测试产品"], "烫金膜盒怎么安装？")
logger.info(f"[测试] 图谱检索命中 {len(hits)} 个切片：{[(h['chunk_id'], h['score']) for h in hits]}")
if not hits:
    problems.append("query_kg_chunks 没有命中任何切片")
else:
    # 测试数据里 烫金膜盒 挂 kgtest_1/kgtest_2，装入烫金膜盒 挂 kgtest_1，两者有 REL 相连；
    # 问题只含「烫金膜盒」，故它是种子、另一个是邻居。
    # 被两个实体同时命中的 kgtest_1 应排在只被种子命中的 kgtest_2 之前。
    if hits[0]["chunk_id"] != "kgtest_1":
        problems.append(f"检索排序不对：Top1 应为 kgtest_1，实际 {hits[0]['chunk_id']}")
    if not any(h["chunk_id"] == "kgtest_2" for h in hits):
        problems.append("kgtest_2 也应被召回（种子实体挂载过它）")
    via = {h["chunk_id"]: h["via"] for h in hits}
    if "装入烫金膜盒" not in via.get("kgtest_1", []):
        problems.append("kgtest_1 应经由种子与邻居两个实体命中")

# 问题里没有实体名 / 没有产品名时，应返回空而不是报错或返回全量
if query_kg_chunks(["测试产品"], "今天天气怎么样"):
    problems.append("问题不含实体名时不应有命中")
if query_kg_chunks([], "烫金膜盒"):
    problems.append("item_names 为空时应返回空")

# 清理
del_res = delete_doc_graph(TEST_FILE)
logger.info(f"[测试] 清理结果：{del_res}")
if not del_res.get("ok"):
    problems.append(f"清理失败：{del_res.get('error')}")
after = count_graph_by_file_titles([TEST_FILE]).get(TEST_FILE, {})
if after.get("entities") or after.get("chunks"):
    problems.append(f"清理后仍有残留：{after}")

for p in problems:
    logger.error(f"[测试] [FAIL] {p}")
if not problems:
    logger.success("[测试] [PASS] Neo4j 图谱读写验证通过（含幂等与清理）")
logger.info("=" * 70)
