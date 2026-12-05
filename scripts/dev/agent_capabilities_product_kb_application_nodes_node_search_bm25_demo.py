"""手工联调脚本：原 app/agent/capabilities/product_kb/application/nodes/node_search_bm25.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.application.nodes.node_search_bm25 as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


from app.agent.capabilities.product_kb.domain.state import create_query_default_state
from app.utils.task_utils import clear_task

session_id = "bm25_test"
st = create_query_default_state(
    session_id=session_id,
    original_query="HAK 180 烫金机怎么安装色带",
    rewritten_query="HAK 180 烫金机怎么安装色带",
    item_names=["Brother HAK 180 烫金机"],
    is_stream=False,
)
try:
    result = node_search_bm25(st)
    for hit in (result.get("bm25_chunks") or [])[:5]:
        entity = hit.get("entity") or {}
        logger.info(
            f"[测试] {hit.get('distance', 0):.4f} "
            f"{(entity.get('title') or '')[:40]}"
        )
finally:
    clear_task(session_id)
