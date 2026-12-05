"""手工联调脚本：原 app/clients/mcp_search_clients.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.clients.mcp_search_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：验证 MCP 端点连通性与结果清洗

前置：.env 已配置 MCP_DASHSCOPE_BASE_URL 与 OPENAI_API_KEY
"""
logger.info("=" * 70)
logger.info("[测试] 开始验证百炼 MCP 联网搜索客户端")

try:
    docs = search_web("烫金机的日常保养注意事项")
    logger.info(f"[测试] 返回 {len(docs)} 条（上限 {pipeline_config.mcp_max_results}）")
    for i, d in enumerate(docs, 1):
        logger.info(f"[测试] {i}. {d['title'][:38]!r}")
        logger.info(f"[测试]     {d['url'][:70]}")
        logger.info(f"[测试]     摘要 {len(d['snippet'])} 字符：{d['snippet'][:60]!r}")

    problems = []
    if not docs:
        problems.append("没有返回任何结果")
    if len(docs) > pipeline_config.mcp_max_results:
        problems.append(f"超出上限：{len(docs)} > {pipeline_config.mcp_max_results}")
    if any(not d["snippet"] for d in docs):
        problems.append("存在 snippet 为空的条目（应被过滤）")
    if any(not d["url"] for d in docs):
        problems.append("存在 url 为空的条目")

    if problems:
        for p in problems:
            logger.error(f"[测试] [FAIL] {p}")
    else:
        logger.success("[测试] [PASS] 客户端验证通过")
except Exception as e:
    logger.error(f"[测试] [FAIL] 调用失败：{e}", exc_info=True)

logger.info("=" * 70)
