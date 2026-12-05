"""手工联调脚本：原 app/agent/capabilities/product_kb/application/nodes/node_web_search_mcp.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.application.nodes.node_web_search_mcp as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：验证节点的取词、调用、返回结构

前置：.env 已配置 MCP_DASHSCOPE_BASE_URL 与 OPENAI_API_KEY
"""
from app.agent.capabilities.product_kb.domain.state import create_query_default_state
from app.utils.task_utils import clear_task

cases = [
    ("正常检索", "HAK 180 烫金机怎么安装烫金膜盒？"),
    ("无检索词", ""),
]

for label, query in cases:
    session_id = f"mcp_test_{label}"
    logger.info("=" * 70)
    logger.info(f"[测试] {label}：query={query!r}")
    st = create_query_default_state(
        session_id=session_id,
        original_query=query,
        rewritten_query=query,
        is_stream=False,
    )
    try:
        result = node_web_search_mcp(st)
        docs = result.get("web_search_docs") or []
        logger.info(f"[测试] 返回 {len(docs)} 条")
        if docs:
            logger.info(f"[测试] 首条：{docs[0]['title'][:40]!r} -> {docs[0]['url'][:60]}")
    except Exception as e:
        logger.error(f"[测试] 执行失败：{e}", exc_info=True)
    finally:
        clear_task(session_id)

logger.info("=" * 70)
logger.info("[测试] 全部用例执行完毕")
