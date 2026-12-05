"""app.agent.capabilities.product_kb.application.nodes.node_query_rewrite 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.application.nodes.node_query_rewrite as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_rewrite_guard() -> list:
    """
    离线自测：改写词的三条硬约束（纯逻辑，不调模型）

    守四件事：通过；丢产品名；与历史重复（含大小写/分隔符变体）；超长/为空。
    守卫漏掉任何一条，「一次糟糕的改写」就会把答案带偏或让循环空转。

    :return: 问题描述列表，空表示通过
    """
    problems = []
    state = {
        "original_query": "烫金机怎么装膜？",
        "rewritten_query": "Brother HAK 180 烫金机怎么装膜？",
        "retrieval_query": "",
        "item_names": ["Brother HAK 180 烫金机"],
        "retrieval_history": [{"round": 1, "query": "Brother HAK 180 烫金机怎么装膜？"}],
    }

    ok = "Brother HAK 180 烫金机 烫金膜盒 安装步骤"
    reason = _rewrite_guard_reason(ok, state)
    if reason:
        problems.append(f"合法改写被误拒：{reason}")

    if not _rewrite_guard_reason("烫金膜盒安装步骤", state):
        problems.append("丢失产品名的改写没被拒绝")
    if not _rewrite_guard_reason("Brother HAK 180 烫金机怎么装膜？", state):
        problems.append("与历史完全重复的改写没被拒绝")
    if not _rewrite_guard_reason("brother-hak180 烫金机 怎么装膜", state):
        problems.append("大小写/分隔符变体的重复改写没被拒绝")
    if not _rewrite_guard_reason("Brother HAK 180 烫金机" + "x" * 100, state):
        problems.append("超长改写没被拒绝")
    if not _rewrite_guard_reason("   ", state):
        problems.append("空改写没被拒绝")

    return problems


PURE_CHECKS = [
    ("_check_rewrite_guard", _check_rewrite_guard),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_node_query_rewrite_pure(name, fn, assert_passed):
    assert_passed(fn)
