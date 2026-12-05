"""app.clients.its_mygo_client 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.clients.its_mygo_client as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_tool_failure_policy() -> list:
    """失败分类与重试策略：只读有限重试、写操作不重试、业务错误不重试、401 不重试。"""
    from app.core.tool_context import reset_tool_context, set_tool_context

    import types

    problems = []
    real_post, real_get = httpx.post, httpx.get
    real_time = _mod.time
    sleeps: list = []
    # 只替换客户端模块里的 time 引用，不动全局 time.sleep：MongoDBSaver 的 TTL 后台
    # 线程也会睡，全局打补丁会被它灌满（2026-12-05 实测）。
    _mod.time = types.SimpleNamespace(sleep=lambda s: sleeps.append(s))

    class _Resp:
        def __init__(self, status=200, body=None):
            self.status_code = status
            self._body = body or {"code": 200, "data": {"ok": True}}
            self.text = str(self._body)

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("boom", request=None, response=self)

        def json(self):
            return self._body

    token = set_tool_context("ticket-abc", "42")
    # 期望次数写死（不要引用 READ_RETRIES 本身）：否则把重试次数改成 0，
    # 断言也会跟着变 0，mutation 就抓不住（2026-11-07 实际踩到）
    expected_read_calls = 3     # 1 次 + 2 次重试
    try:
        # ① 只读 + 暂时性故障：重试后成功（2 次失败 + 1 次成功）
        state = {"n": 0}

        def _flaky(*a, **k):
            state["n"] += 1
            if state["n"] <= 2:
                raise httpx.ConnectTimeout("timeout")
            return _Resp()

        httpx.post = _flaky
        sleeps.clear()
        data, err = call("/internal/agent/orders/query", {"orderNo": "X"}, read_only=True)
        if state["n"] != expected_read_calls:
            problems.append(f"只读重试次数不对：期望 {expected_read_calls} 次，实为 {state['n']} 次")
        # 退避序列写死：helper 的方向写反（该睡不睡 / 该停不停）在这里暴露
        if [round(s, 3) for s in sleeps] != [0.3, 0.6]:
            problems.append(f"只读重试的退避序列不对：{sleeps!r}")
        if err or not data:
            problems.append(f"只读重试成功后仍报错：{err!r}")

        # ② 只读 + 一直 503：用尽重试，返回「暂时不可用」
        state["n"] = 0

        def _always_503(*a, **k):
            state["n"] += 1
            return _Resp(status=503)

        httpx.post = _always_503
        data, err = call("/internal/agent/orders/query", {}, read_only=True)
        if state["n"] != expected_read_calls:
            problems.append(f"一直 503 应重试 {expected_read_calls} 次，实为 {state['n']} 次")
        if "暂时不可用" not in (err or ""):
            problems.append(f"503 提示不清晰：{err!r}")

        # ③ 写操作 + 超时：**只调 1 次**，不能重试出重复草稿
        state["n"] = 0

        def _write_timeout(*a, **k):
            state["n"] += 1
            raise httpx.ReadTimeout("timeout")

        httpx.post = _write_timeout
        sleeps.clear()
        data, err = call("/internal/agent/actions/order", {"items": []})
        if state["n"] != 1:
            problems.append(f"写操作不应重试：期望 1 次，实为 {state['n']} 次")
        if sleeps:
            problems.append(f"写操作失败不该退避等待：{sleeps!r}")
        if "没有提交成功" not in (err or ""):
            problems.append(f"写操作失败文案缺少「没有提交成功」：{err!r}")

        # ④ 业务错误：原样转述、不重试
        state["n"] = 0

        def _business(*a, **k):
            state["n"] += 1
            return _Resp(body={"code": 400, "message": "库存不足"})

        httpx.post = _business
        data, err = call("/internal/agent/actions/order", {})
        if state["n"] != 1:
            problems.append(f"业务错误不应重试：实为 {state['n']} 次")
        if "库存不足" not in (err or "") or "重试无效" not in (err or ""):
            problems.append(f"业务错误文案不清晰：{err!r}")

        # ⑤ 401：提示重新发起会话、不重试
        state["n"] = 0

        def _unauth(*a, **k):
            state["n"] += 1
            return _Resp(status=401)

        httpx.post = _unauth
        data, err = call("/internal/agent/orders/query", {}, read_only=True)
        if state["n"] != 1:
            problems.append(f"401 不应重试：实为 {state['n']} 次")
        if "重新发起会话" not in (err or ""):
            problems.append(f"401 提示不清晰：{err!r}")

        # ⑥ 编程错误：不能被伪装成平台暂时不可用（要留堆栈、只调 1 次）
        state["n"] = 0

        def _bug(*a, **k):
            state["n"] += 1
            raise ValueError("bad payload")

        httpx.post = _bug
        data, err = call("/internal/agent/orders/query", {}, read_only=True)
        if state["n"] != 1:
            problems.append(f"编程错误不应重试：实为 {state['n']} 次")
        if "内部错误" not in (err or "") or "暂时不可用" in (err or ""):
            problems.append(f"编程错误被误判为平台故障：{err!r}")

        # ⑦ HTTP 200 但 body code=503（网关/限流）：只读同样重试，用尽后报暂时不可用
        state["n"] = 0

        def _body_503(*a, **k):
            state["n"] += 1
            return _Resp(body={"code": 503, "message": "busy"})

        httpx.post = _body_503
        data, err = call("/internal/agent/orders/query", {}, read_only=True)
        if state["n"] != expected_read_calls:
            problems.append(
                f"body code 503 应重试 {expected_read_calls} 次，实为 {state['n']} 次")
        if "暂时不可用" not in (err or ""):
            problems.append(f"body code 503 提示不清晰：{err!r}")
    finally:
        httpx.post, httpx.get = real_post, real_get
        _mod.time = real_time
        reset_tool_context(token)
    return problems


PURE_CHECKS = [
    ("_check_tool_failure_policy", _check_tool_failure_policy),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_its_mygo_client_pure(name, fn, assert_passed):
    assert_passed(fn)
