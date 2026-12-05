"""app.lm.reranker_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.lm.reranker_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


class _FakeResponse:
    """自测替身：只用到 status_code / headers / text / json 四样（D46 迁出）"""

    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = str(self._payload)

    def json(self):
        return self._payload


def _check_retry_on_429() -> list:
    """
    离线自测：重排这条路**真的会重试**（打桩 httpx，不调接口）

    守的是一个很容易静默失效的点：**`httpx` 默认不把 4xx/5xx 当异常抛**。
    若直接把 Response 交给重试层，那个 429 会被当成"成功"一路带下去 ——
    不报错，只是**永远不会重试**。所以 `_post_once` 里那句显式 raise 是必需的：
    把它去掉（或永不触发），用例就变红。

    :return: 问题描述列表，空表示通过
    """
    import app.lm.reranker_utils as mod

    problems = []
    calls = {"n": 0}

    class _FakeHttpx:
        @staticmethod
        def post(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                # 第一次给 429，并要求 0 秒后重试（自测不真等）
                return _FakeResponse(429, headers={"retry-after": "0"})
            return _FakeResponse(
                200, {"output": {"results": [{"index": 0, "relevance_score": 0.9}]}})

    real_httpx = mod.httpx
    real_key = mod.reranker_config.api_key
    mod.httpx = _FakeHttpx
    # CI 干净环境没有 .env：本用例全程打桩 httpx、不打真接口，密钥只过「非空」这一道
    # 配置检查 —— 缺了就临时垫一个 dummy（2026-10-15 首个 CI 跑暴露）
    if not mod.reranker_config.api_key:
        mod.reranker_config.api_key = "ci-dummy"
    try:
        scored = rerank("自测问题", ["自测文档"])
        if calls["n"] != 2:
            problems.append(f"429 之后没有重试：只调用了 {calls['n']} 次（应为 2）")
        if not scored or abs(scored[0]["score"] - 0.9) > 1e-9:
            problems.append(f"重试后的结果没带回来：{scored!r}")
    except Exception as e:
        problems.append(f"重排重试路径抛异常：{type(e).__name__}: {e}")
    finally:
        mod.httpx = real_httpx
        mod.reranker_config.api_key = real_key
    return problems


PURE_CHECKS = [
    ("_check_retry_on_429", _check_retry_on_429),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_reranker_utils_pure(name, fn, assert_passed):
    assert_passed(fn)
