"""手工联调脚本：原 app/agent/capabilities/product_kb/application/nodes/node_query_kg.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.application.nodes.node_query_kg as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：用真实图谱验证召回

前置：Neo4j 与 Milvus 都在运行，且库里已有图谱数据
"""
from app.agent.capabilities.product_kb.domain.state import create_query_default_state
from app.utils.task_utils import clear_task

PRODUCT = "Brother HAK 180 烫金机"
cases = [
    ("命中（问题含实体名）", "Brother HAK 180 烫金机怎么安装烫金膜盒？", [PRODUCT]),
    ("问题不含实体名", "今天天气怎么样", [PRODUCT]),
    ("产品名不在图谱里", "烫金膜盒怎么安装？", ["不存在产品"]),
    ("缺产品名", "烫金膜盒怎么安装？", []),
]

for label, query, item_names in cases:
    session_id = f"kg_query_test_{label}"
    logger.info("=" * 70)
    logger.info(f"[测试] {label}：query={query!r}，item_names={item_names}")
    st = create_query_default_state(
        session_id=session_id,
        original_query=query,
        rewritten_query=query,
        item_names=item_names,
        is_stream=False,
    )
    try:
        docs = node_query_kg(st).get("kg_chunks") or []
        logger.info(f"[测试] 召回 {len(docs)} 条")
        for i, d in enumerate(docs[:3], 1):
            logger.info(
                f"[测试]   {i}. score={d['kg_score']} "
                f"经由={d['kg_via']} {d['title'][:30]!r}"
            )
        if label.startswith("命中") and not docs:
            logger.error("[测试] [FAIL] 本该命中却没有结果")
        if not label.startswith("命中") and docs:
            logger.error(f"[测试] [FAIL] 本该返回空却有 {len(docs)} 条")
    except Exception as e:
        logger.error(f"[测试] [FAIL] 执行失败：{e}", exc_info=True)
    finally:
        clear_task(session_id)

logger.info("=" * 70)
logger.info("[测试] 全部用例执行完毕")
