"""手工联调脚本：原 app/core/error_policy.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.core.error_policy as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""自测：分类是否符合预期、degrade 的四种走向"""

# 用假的异常类型模拟各来源，避免自测依赖外部库
class FakeTimeout(Exception):
    pass

class FakeAPIStatus(Exception):
    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code

class ServerSelectionTimeoutError(Exception):
    pass

class FakeBadRequest(Exception):
    """模拟 openai 的 BadRequestError：状态码 + 解析好的错误体挂在 .body"""

    def __init__(self, status_code, body=None):
        super().__init__(f"HTTP {status_code} {body or ''}")
        self.status_code = status_code
        self.body = body

# DashScope 内容审核的真实报错体（2026-10-06 实测遇到的那一条，原样抄下来）
_reject_body = {
    "error": {
        "message": "Input data may contain inappropriate content.",
        "type": "data_inspection_failed",
        "param": None,
        "code": "data_inspection_failed",
    },
    "id": "chatcmpl-711",
}

cases = [
    # 编程错误 → FATAL
    (NameError("name 'x' is not defined"), ErrorKind.FATAL),
    (UnboundLocalError("local variable 'y' referenced before assignment"), ErrorKind.FATAL),
    (ImportError("No module named 'foo'"), ErrorKind.FATAL),
    (AssertionError("不该发生"), ErrorKind.FATAL),
    # 模型服务拒答 → REJECTED（也是 400，必须先于 BLOCKED 被拦下）
    (FakeBadRequest(400, _reject_body), ErrorKind.REJECTED),
    (Exception("data_inspection_failed 无 body 时靠文本兜底"), ErrorKind.REJECTED),
    # 暂时性 → RETRYABLE
    (TimeoutError("timed out"), ErrorKind.RETRYABLE),
    (FakeTimeout("read timeout"), ErrorKind.RETRYABLE),
    (ConnectionError("connection reset"), ErrorKind.RETRYABLE),
    (ServerSelectionTimeoutError("No servers found yet"), ErrorKind.RETRYABLE),
    (FakeAPIStatus(429), ErrorKind.RETRYABLE),
    (FakeAPIStatus(503), ErrorKind.RETRYABLE),
    # 重试无用 → BLOCKED（普通 400 不能被误判成拒答）
    (FakeAPIStatus(401), ErrorKind.BLOCKED),
    (FakeAPIStatus(400), ErrorKind.BLOCKED),
    (FakeBadRequest(400, {"error": {"code": "invalid_parameter"}}), ErrorKind.BLOCKED),
    # 兜底 → UNEXPECTED
    (ValueError("RERANK_API_KEY 未配置"), ErrorKind.UNEXPECTED),
    (KeyError("output"), ErrorKind.UNEXPECTED),
    (TypeError("unsupported operand"), ErrorKind.UNEXPECTED),
]

problems = []
for exc, want in cases:
    got = classify(exc)
    if got is not want:
        problems.append(f"{type(exc).__name__} 应为 {want.value}，实际 {got.value}")

# degrade 的四种走向
# FATAL 必须上抛，不能被降级吞掉
try:
    degrade("node_x", "图谱检索", {"kg_chunks": []}, NameError("拼错的变量"))
    problems.append("NameError 被降级吞掉了，应上抛")
except NameError:
    pass

if degrade("node_x", "联网搜索", {"docs": []}, TimeoutError("timed out")) != {"docs": []}:
    problems.append("RETRYABLE 应返回兜底值")
if degrade("node_x", "重排", [], ValueError("配置缺失")) != []:
    problems.append("UNEXPECTED 应返回兜底值")
if degrade("node_x", "LLM 提取产品名", {"item_names": []},
           FakeBadRequest(400, _reject_body)) != {"item_names": []}:
    problems.append("REJECTED 应返回兜底值")

# **事故复现式（2026-10-06）**：异常文本里嵌着外部服务的 JSON 原文，花括号会被
# loguru 的 `message.format()` 当成替换字段，导致 degrade 里那行日志自己抛
# KeyError 把真故障顶掉。这条用例守着它不再复发。
try:
    degrade("node_x", "LLM 提取产品名", {"item_names": []}, FakeBadRequest(400, _reject_body))
except Exception as e:
    problems.append(f"degrade 打印带花括号的异常文本时抛了 {type(e).__name__}：{e}")

for p in problems:
    logger.error(f"[测试] [FAIL] {p}")
if not problems:
    logger.success(f"[测试] [PASS] 异常分级验证通过（{len(cases)} 个分类 + 5 个降级走向）")

# 结构化字段：degraded / kind 应能进 JSONL 的 extra
degrade("node_x", "演示", [], TimeoutError("timeout"))
