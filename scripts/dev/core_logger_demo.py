"""手工联调脚本：原 app/core/logger.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.core.logger as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


from app.core.request_context import bind_context, reset_context

# 先跑离线的消息去重用例：最容易过火的地方是「把正文里的方括号也剥掉」
s = _strip_redundant_prefix
_cases = [
    ("[node_x] [node_x] 开始处理", "node_x", "node_x", "开始处理"),
    ("[node_rerank] [step_3_topk] 触发断崖截断", "node_rerank", "step_3_topk", "触发断崖截断"),
    ("[node_x] 合并输入：10 条", "node_x", "node_x", "合并输入：10 条"),
    # 不是节点名也不是函数名 → 原样保留
    ("[记账] llm tokens=1+2", "node_x", "record", "[记账] llm tokens=1+2"),
    ("[LLM客户端] 开始初始化", "node_x", "get_llm_client", "[LLM客户端] 开始初始化"),
    # 正文中间的方括号不能被误伤
    ("答案如下 [重要] 请注意", "node_x", "node_x", "答案如下 [重要] 请注意"),
    # 无上下文（命令行单跑）→ 原样
    ("[node_x] 开始处理", "", "", "[node_x] 开始处理"),
]
_bad = [(m, s(m, n, f), w) for m, n, f, w in _cases if s(m, n, f) != w]
for _m, _got, _want in _bad:
    logger.error(f"[测试] [FAIL] 去重错误：{_m!r} -> {_got!r}，应为 {_want!r}")
if not _bad:
    logger.success(f"[测试] [PASS] 消息去重 {len(_cases)} 个用例通过")

logger.info("【测试】不在请求里的日志：ctx 标签应为空")
token = bind_context(trace_id="9b2063cb6de44084", tenant_id="t_demo", node="node_rerank")
logger.info("【测试】请求内的日志：应带上 [9b2063cb·node_rerank] 标签")
logger.bind(biz="test").info("【测试】带 extra 的日志")
try:
    raise ValueError("故意的异常，用于验证 exception 字段")
except ValueError:
    logger.exception("【测试】异常日志")
reset_context(token)

# 事故复现式：消息里嵌外部服务的 JSON 原文（带花括号）+ 任意 kwarg。
# 改前必炸 KeyError: "'error'"，且炸的是错误处理自己那行日志。
_brace = "降级继续：BadRequestError: 400 - {'error': {'code': 'data_inspection_failed'}}"
try:
    logger.error(_brace, exc_info=True, degraded=True, kind="blocked")
    logger.bind(degraded=True).warning(_brace, exc_info=True)
except KeyError as e:
    logger.error(f"[测试] [FAIL] 消息含花括号 + kwargs 仍抛 KeyError：{e}")
else:
    logger.success("[测试] [PASS] 消息含花括号 + kwargs 不再抛 KeyError")

print(f"\n文本日志：{LOG_FILE_PATH}")
print(f"结构化日志：{LOG_JSON_PATH}")
