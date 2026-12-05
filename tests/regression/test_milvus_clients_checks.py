"""app.clients.milvus_clients 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.clients.milvus_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_hybrid_search_fallback() -> list:
    """回归：sparse 为空或 Milvus 报错时必须返回 None，让调用方回退 dense。"""
    problems = []
    if hybrid_search(None, "kb_chunks", [0.1], {1: 0.5}) is not None:
        problems.append("客户端不可用时应返回 None")

    if hybrid_search(object(), "kb_chunks", [0.1], {}) is not None:
        problems.append("sparse 为空时应返回 None，不能发起请求")

    class _Boom:
        def hybrid_search(self, **_kwargs):
            raise RuntimeError("hybrid down")

    if hybrid_search(_Boom(), "kb_chunks", [0.1], {1: 0.5}) is not None:
        problems.append("hybrid_search 异常时应返回 None，不能把检索链路拖死")
    return problems


PURE_CHECKS = [
    ("_check_hybrid_search_fallback", _check_hybrid_search_fallback),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_milvus_clients_pure(name, fn, assert_passed):
    assert_passed(fn)
