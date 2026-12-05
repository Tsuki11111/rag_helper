"""手工联调脚本：原 app/core/request_context.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.core.request_context as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""自测：设置、合并、还原、隔离"""
from app.core.logger import logger

problems = []

if current_context():
    problems.append("初始状态应为空")

token = bind_context(trace_id="t1", tenant_id="tenant_a", node="node_x")
if context_fields()["trace_id"] != "t1":
    problems.append("trace_id 未写入")

# 合并语义：只改 node，别的字段要留着
inner = bind_context(node="node_y")
if context_fields()["node"] != "node_y" or context_fields()["tenant_id"] != "tenant_a":
    problems.append("合并语义不对：应只覆盖传入的键")
reset_context(inner)
if context_fields()["node"] != "node_x":
    problems.append("reset 后应回到 node_x")

# 子上下文（模拟 LangGraph 的 copy_context）里改动不影响父上下文
import contextvars
def in_child():
    t = bind_context(node="node_child")
    seen = context_fields()["node"]
    reset_context(t)
    return seen
child_seen = contextvars.copy_context().run(in_child)
if child_seen != "node_child" or context_fields()["node"] != "node_x":
    problems.append("子上下文隔离不对")

# 内部键不外泄
bind_context(acc=object(), on_usage=lambda s: None)
if set(current_context()) & set(INTERNAL_KEYS):
    problems.append("current_context 泄漏了内部键")

reset_context(token)

for p in problems:
    logger.error(f"[测试] [FAIL] {p}")
if not problems:
    logger.success("[测试] [PASS] 请求上下文验证通过")
