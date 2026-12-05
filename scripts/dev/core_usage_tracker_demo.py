"""手工联调脚本：原 app/core/usage_tracker.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.core.usage_tracker as _mod
from app.core.request_context import current_context

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# 生产模块已不保留该导入（D46），脚本自行声明
import sys


"""
自测：验证归因传播、累加、落库

不依赖外部服务也能验证前两项；MongoDB 不在线时落库只告警。
**自测产生的账目会自己清掉**（打 selftest 标记），不污染真实账本。
"""
from app.core.logger import logger as log

problems = []
MARK = {"selftest": True}

# 1. 无上下文时记账不应报错（命令行单跑节点的场景）
try:
    rec = record("llm", model="qwen-plus", prompt_tokens=100, completion_tokens=20,
                 latency_ms=123, **MARK)
    if rec["cost"] is None:
        problems.append("qwen-plus 应能算出成本")
    if rec["node"] or rec["tenant_id"]:
        problems.append("无上下文时 node / tenant 应为空")
except Exception as e:
    problems.append(f"无上下文记账抛异常：{e}")

# 2. 上下文内的归因 + 累加 + 实时回调
seen = []
with usage_context(session_id="usage_test", tenant_id="t_demo",
                   on_usage=lambda s: seen.append(s)) as acc:
    token = bind_context(node="node_rerank")
    record("rerank", model="gte-rerank-v2", prompt_tokens=1000, latency_ms=50, **MARK)
    reset_context(token)
    record("mcp_search", model="EnhancedSearch", latency_ms=800, **MARK)
    ctx = current_context()
    if ctx.get("session_id") != "usage_test":
        problems.append("session_id 未传播")
    if ctx.get("node"):
        problems.append("node 在 reset 后应被清掉")
    if "on_usage" in ctx:
        problems.append("on_usage 回调不应出现在 current_context 里")
    summ = acc.summary()
    if summ["calls"] != 2:
        problems.append(f"累计次数应为 2，实际 {summ['calls']}")
    if summ["unpriced_calls"] != 1:
        problems.append("未计价调用数应为 1（联网搜索没在计价表里）")
    nodes = {n["node"] for n in summ["by_node"]}
    if nodes != {"node_rerank", "—"}:
        problems.append(f"按节点归集不对：{nodes}")
    # 每记一笔推一次，且推的是累计值（不是单笔）
    if [s["calls"] for s in seen] != [1, 2]:
        problems.append(f"用量回调次数不对：{[s['calls'] for s in seen]}")
    if seen and seen[-1]["cost"] != summ["cost"]:
        problems.append("回调里的成本与汇总不一致")
    log.info(f"[测试] 本次请求汇总：{acc.text()}")

# 3. 图节点的包装器
def fake_node(state):
    return {"ok": current_context().get("node") == "wrapped"}

wrapped = tracked_node("wrapped", fake_node)
if not wrapped({}).get("ok"):
    problems.append("tracked_node 未把节点名写进上下文")
if current_context():
    problems.append("tracked_node 退出后未还原上下文")

# 4. 缓存命中数从 usage_metadata 里挖出来（deepseek-flash 计价分命中/未命中两档，
#    挖不到就会全程按未命中计——不会报错，只会悄悄贵，所以钉一条）
from langchain_core.messages import AIMessage as _AIMessage
from langchain_core.outputs import ChatGeneration as _ChatGeneration, LLMResult as _LLMResult
_fake = _LLMResult(generations=[[_ChatGeneration(message=_AIMessage(
    content="x",
    usage_metadata={"input_tokens": 900, "output_tokens": 50, "total_tokens": 950,
                    "input_token_details": {"cache_read": 700}}))]])
_got = _extract_usage(_fake)
if _got != (900, 50, 700):
    problems.append(f"缓存命中数没挖出来：{_got}（应 (900, 50, 700)）")

# 5. 清掉本次自测写进账本的记录
try:
    from app.clients.mongo_usage_clients import get_usage_tool
    removed = get_usage_tool().collection.delete_many({"extra.selftest": True}).deleted_count
    log.info(f"[测试] 已清理自测账目 {removed} 条")
except Exception as e:
    log.warning(f"[测试] 自测账目清理失败（MongoDB 可能未启动）：{e}")

if problems:
    for p in problems:
        log.error(f"[测试] [FAIL] {p}")
    sys.exit(1)
log.success("[测试] [PASS] 记账核心模块验证通过")
