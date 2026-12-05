"""app.core.retry 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.core.retry as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


# 原生产模块里的替身异常（测试夹具，2026-12-05 D46 迁出）。
# **必须定义在模块级**：loguru 的 sink 开了 enqueue=True，函数内定义的类 pickle 不了。
class _FakeTimeout(Exception):
    """名字里带 timeout，classify 会归成 RETRYABLE"""


class _Fake429(Exception):
    """带 429 状态码与 Retry-After 头"""

    def __init__(self, retry_after=None):
        super().__init__("HTTP 429 rate limited")
        self.status_code = 429
        if retry_after is not None:
            self.headers = {"retry-after": str(retry_after)}


class _FakeRejected(Exception):
    """内容审核拒绝：也是 400，但**不该重试**"""


def _check_retry_policy() -> list:
    """
    离线自测：重试策略（纯逻辑，不调任何接口、不真等）

    守四件事：**该重试的会重试**、**用尽后抛最后一个异常**、
    **不该重试的一次都不试**（这条最要紧：对着内容审核拒绝重试只会白烧配额）、
    **429 认 `Retry-After`**。

    做法是把 retry 模块里的 `time.sleep` 换掉、把退避时间记下来 —— 既不用真等，
    也能断言"等了多久"。

    :return: 问题描述列表，空表示通过
    """
    import types

    import app.core.retry as retry_module

    problems = []
    delays = []
    real_time = retry_module.time
    # 只替换 retry 模块里的 time 引用，不动全局 time.sleep：MongoDBSaver 的 TTL 后台
    # 线程也会调 time.sleep，全局打补丁会被它灌满（2026-12-05 实测 116 万条）。
    retry_module.time = types.SimpleNamespace(sleep=lambda s: delays.append(s))
    try:
        # ① 第一次超时、第二次成功
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise _FakeTimeout("timed out")
            return "ok"

        delays.clear()
        if retry_call(flaky, what="自测") != "ok":
            problems.append("重试后成功，却没拿到结果")
        if calls["n"] != 2 or len(delays) != 1:
            problems.append(f"重试行为不对：调用 {calls['n']} 次、退避 {len(delays)} 次（各应为 2 / 1）")

        # ② 一直超时：用尽后抛最后一个异常，且尝试次数正好是配置值
        delays.clear()
        hits = {"n": 0}

        def always_timeout():
            hits["n"] += 1
            raise _FakeTimeout("timed out")

        try:
            retry_call(always_timeout, what="自测")
            problems.append("重试用尽后没有抛异常")
        except _FakeTimeout:
            pass
        if hits["n"] != budget_config.retry_max_attempts:
            problems.append(
                f"尝试次数应为 {budget_config.retry_max_attempts}，实为 {hits['n']}")

        # ③ 不该重试的分类：一次都不重试、原样抛出
        for exc, label in (
            (_FakeRejected(), "内容审核拒绝（REJECTED）"),
            (NameError("name 'x' is not defined"), "编程错误（FATAL）"),
            (ValueError("参数不对"), "分不清的（UNEXPECTED）"),
        ):
            delays.clear()

            def boom(exc=exc):
                raise exc

            try:
                retry_call(boom, what="自测")
                problems.append(f"{label} 竟然没抛异常")
            except Exception:
                pass
            if delays:
                problems.append(f"{label} 被重试了 {len(delays)} 次（一次都不该重试）")

        # ④ 429 认 Retry-After（1 秒）——不按退避基数算
        delays.clear()
        state = {"n": 0}

        def rate_limited():
            state["n"] += 1
            if state["n"] == 1:
                raise _Fake429(retry_after=1.0)
            return "ok"

        retry_call(rate_limited, what="自测")
        if not delays or abs(delays[0] - 1.0) > 1e-6:
            problems.append(f"没认 Retry-After：实得退避 {delays!r}，应为 [1.0]")

        # ⑤ Retry-After 再大也不越过上限
        delays.clear()
        state["n"] = 0

        def rate_limited_long():
            state["n"] += 1
            if state["n"] == 1:
                raise _Fake429(retry_after=9999.0)
            return "ok"

        retry_call(rate_limited_long, what="自测")
        if not delays or delays[0] > budget_config.retry_max_delay_sec:
            problems.append(f"退避没被上限拦住：{delays!r} > {budget_config.retry_max_delay_sec}")

        # ⑥ 普通退避要落在 [基数, 基数×1.3] 之间（含抖动）
        delays.clear()
        state["n"] = 0

        def plain_timeout():
            state["n"] += 1
            if state["n"] == 1:
                raise _FakeTimeout("timed out")
            return "ok"

        retry_call(plain_timeout, what="自测")
        base = budget_config.retry_base_delay_sec
        if not delays or not (base - 1e-9 <= delays[0] <= base * 1.3 + 1e-9):
            problems.append(f"退避不在 [{base}, {base * 1.3}] 内：{delays!r}")
    finally:
        retry_module.time = real_time
    return problems


PURE_CHECKS = [
    ("_check_retry_policy", _check_retry_policy),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_retry_pure(name, fn, assert_passed):
    assert_passed(fn)
