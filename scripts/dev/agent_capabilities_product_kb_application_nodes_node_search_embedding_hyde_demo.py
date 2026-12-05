"""手工联调脚本：原 app/agent/capabilities/product_kb/application/nodes/node_search_embedding_hyde.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.application.nodes.node_search_embedding_hyde as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：验证假设文档生成与检索

前置：Milvus 与 LLM 可用，kb_chunks 中已有数据
"""
from app.agent.capabilities.product_kb.domain.state import create_query_default_state
from app.utils.task_utils import clear_task

cases = [
    ("带产品名过滤", "烫金膜盒怎么安装？", ["Brother HAK 180 烫金机"]),
    ("不带过滤（全库）", "怎么更换电池？", []),
]

for label, query, item_names in cases:
    logger.info("=" * 70)
    logger.info(f"[测试] {label}：query={query!r}，item_names={item_names}")
    st = create_query_default_state(
        session_id=f"hyde_test_{label}",
        original_query=query,
        rewritten_query=query,
        item_names=item_names,
        is_stream=False,
    )
    try:
        result = node_search_embedding_hyde(st)
        doc = result.get("hyde_doc") or ""
        chunks = result.get("hyde_embedding_chunks") or []
        logger.info(f"[测试] 假设文档（{len(doc)}字）：{doc[:110]!r}")
        logger.info(f"[测试] 召回 {len(chunks)} 条")
        for h in chunks[:3]:
            ent = h.get("entity") or {}
            logger.info(
                f"[测试]   {h.get('distance', 0):.4f}  {ent.get('item_name')}  "
                f"{(ent.get('title') or '')[:34]}"
            )
    except Exception as e:
        logger.error(f"[测试] 执行失败：{e}", exc_info=True)
    finally:
        clear_task(st["session_id"])

logger.info("=" * 70)
logger.info("[测试] 全部用例执行完毕")
