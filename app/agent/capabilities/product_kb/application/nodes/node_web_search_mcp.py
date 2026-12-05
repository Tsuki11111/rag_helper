"""
联网搜索节点 (node_web_search_mcp)

作用：调百炼 MCP 增强搜索，为知识库检索补充外部信息 ——
适合问设备常见问题、产品线信息等库里没有覆盖的内容。

检索词取检索探针（循环改写只动它），为空时回退意图锚 / original_query。

实现方式与教程一致：调用异步 MCP SDK，在同步节点里用 asyncio 桥接。
传输类与依赖版本的细节（为什么不是 MCPServerSse、为什么 mcp 钉在 1.x）
见 app/clients/mcp_search_clients.py 的模块说明。
"""
import sys

from app.clients.mcp_search_clients import McpSearchError, search_web
from app.core.error_policy import degrade
from app.core.logger import logger
from app.agent.capabilities.product_kb.domain.state import (
    QueryGraphState,
    resolve_retrieval_query,
)
from app.utils.task_utils import add_running_task, add_done_task

# 节点名，与 main_graph.py 中 add_node 注册的名称保持一致，用于日志前缀
NODE_NAME = "node_web_search_mcp"


def node_web_search_mcp(state: QueryGraphState) -> QueryGraphState:
    """
    节点: 联网搜索 (node_web_search_mcp)

    流程：
    1. 取检索词（改写后的问题优先）
    2. 调百炼 MCP 增强搜索
    3. 返回 web_search_docs

    :param state: 需包含 session_id / rewritten_query
    :return: {"web_search_docs": [{"title","url","snippet"}]}；失败或无结果返回空列表
    """
    function_name = sys._getframe().f_code.co_name
    logger.info(f"[{NODE_NAME}] [{function_name}] 开始处理")
    add_running_task(state["session_id"], function_name, state.get("is_stream"))

    try:
        # 前端把联网关掉了：这一路上来就返回空。
        # **仍然走完 add_running_task / add_done_task**，泳道才画得完整；
        # 也**不能**把节点从图上摘掉 —— 四路并发汇到 node_join，少一条就汇不齐。
        if not state.get("enable_web_search", True):
            logger.info(f"[{NODE_NAME}] [{function_name}] 联网搜索已关闭，跳过（返回空结果）")
            return {"web_search_docs": []}

        query = resolve_retrieval_query(state)
        if not query:
            logger.warning(f"[{NODE_NAME}] [{function_name}] 无有效检索词，跳过联网搜索")
            return {"web_search_docs": []}

        logger.info(f"[{NODE_NAME}] [{function_name}] 检索词：{query!r}")
        docs = search_web(query)
        logger.info(f"[{NODE_NAME}] [{function_name}] 检索完成，返回 {len(docs)} 条")
        if docs:
            logger.info(
                f"[{NODE_NAME}] [{function_name}] Top1：{docs[0]['title'][:40]!r}"
            )
        return {"web_search_docs": docs}

    except McpSearchError as e:
        # 联网是四路召回之一，失败不应中断整条链路：返回空结果，RRF 会忽略空路
        logger.error(f"[{NODE_NAME}] [{function_name}] 联网搜索失败：{e}")
        return {"web_search_docs": []}
    except Exception as e:
        return degrade(NODE_NAME, "联网搜索", {"web_search_docs": []}, e)
    finally:
        add_done_task(state["session_id"], function_name, state.get("is_stream"))
        logger.info(f"[{NODE_NAME}] [{function_name}] 处理结束")
