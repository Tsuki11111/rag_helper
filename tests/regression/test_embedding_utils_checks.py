"""app.lm.embedding_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.lm.embedding_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_embedding_config() -> list:
    """回归：原生端点校验 + sparse 响应转换。"""
    problems = []
    got = _to_sparse_dict([
        {"index": 12, "token": "退货", "value": 0.5},
        {"index": "34", "token": "退款", "value": "0.25"},
        {"index": 56, "value": 0},          # 零权重丢弃
        {"index": "bad", "value": 0.1},     # 非法 index 丢弃
    ])
    if got != {12: 0.5, 34: 0.25}:
        problems.append(f"sparse_embedding 转换不对：{got!r}")

    real_base = embedding_config.base_url
    try:
        embedding_config.base_url = "https://dashscope.aliyuncs.com/api/v1"
        if _endpoint() != f"https://dashscope.aliyuncs.com/api/v1{NATIVE_EMBEDDING_PATH}":
            problems.append(f"原生端点拼接不对：{_endpoint()!r}")
        embedding_config.base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        try:
            _endpoint()
            problems.append("compatible-mode 没有被拒绝，sparse 会静默变空")
        except ValueError:
            pass
    finally:
        embedding_config.base_url = real_base
    return problems


PURE_CHECKS = [
    ("_check_embedding_config", _check_embedding_config),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_embedding_utils_pure(name, fn, assert_passed):
    assert_passed(fn)
