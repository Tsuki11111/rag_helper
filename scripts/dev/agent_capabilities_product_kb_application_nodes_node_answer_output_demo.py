"""手工联调脚本：原 app/agent/capabilities/product_kb/application/nodes/node_answer_output.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.agent.capabilities.product_kb.application.nodes.node_answer_output as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# 生产模块已不保留该导入（D46），脚本自行声明
from app.core.usage_tracker import usage_context


"""
本地测试：走真实检索 → 真实生成

前置：Milvus / Neo4j / MongoDB 均在运行
"""
from app.agent.capabilities.product_kb.application.graph import get_retrieval_app
from app.agent.capabilities.product_kb.domain.state import create_query_default_state
from app.utils.task_utils import clear_task

cases = [
    ("正常问答", "Brother HAK 180 烫金机怎么安装烫金膜盒？"),
    ("库中无此产品", "小米15怎么开机？"),
]

for label, question in cases:
    session_id = f"answer_test_{label}"
    logger.info("=" * 70)
    logger.info(f"[测试] {label}：{question}")
    st = create_query_default_state(
        session_id=session_id, original_query=question, is_stream=False,
    )
    try:
        # 命令行跑图也包一层：日志能按 trace 串起来、账目能归到这一次运行。
        # 用无 checkpointer 的工具版：查询图无状态，不需要 thread_id。
        with usage_context(session_id=session_id) as acc:
            result = get_retrieval_app().invoke(st)
        logger.info(f"[测试] 本次记账：{acc.text()}")
        answer = (result.get("answer") or "").strip()
        docs = result.get("reranked_docs") or []
        logger.info(f"[测试] 参考切片 {len(docs)} 条")
        logger.info(f"[测试] 答案（{len(answer)} 字符）：\n{answer[:400]}")
        if not answer:
            logger.error("[测试] [FAIL] 答案为空")
        if label == "正常问答":
            if not docs:
                logger.error("[测试] [FAIL] 正常问答没有检索到切片")
            if "【图片】" in answer:
                logger.error("[测试] [FAIL] 图片区块没被拆掉，仍留在正文里")
            if "测试回答" in answer or "打字机" in answer:
                logger.error("[测试] [FAIL] 仍是占位文本")
    except Exception as e:
        logger.error(f"[测试] [FAIL] 执行失败：{e}", exc_info=True)
    finally:
        clear_task(session_id)

# 收尾：这个自测会真跑图、节点也真落库（两个 answer_test_* 会话），跑完清掉。
# 不清的话每跑一次就往用户库里留两个会话（2026-10-06 发现库里一直积着它们）
try:
    from app.clients.mongo_history_clients import get_history_mongo_tool
    deleted = get_history_mongo_tool().db["chat_message"].delete_many(
        {"session_id": {"$regex": "^answer_test_"}}).deleted_count
    logger.info(f"[测试] 已清理自测会话记录 {deleted} 条")
except Exception as e:
    logger.warning(f"[测试] 清理自测会话记录失败（不影响结论）：{e}")
