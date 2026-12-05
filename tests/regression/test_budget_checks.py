"""app.core.budget 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.core.budget as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_remaining_wall_clock() -> list:
    """
    离线自测：剩余预算从**整轮起点**算，不被子图嵌套的 acc 重置（纯逻辑）

    检索循环的重试判断依赖它：子图（RAG 检索图）会换一个新的 `acc`，
    它的 `started_at` 是子调用开始时刻；若这里误用 acc.started_at，
    一次已经跑了 100 秒的问答会被当成「刚刚开始」，预算保护形同虚设。

    :return: 问题描述列表，空表示通过
    """
    from app.core.request_context import bind_context, reset_context

    class _Acc:
        started_at = time.time() - 10       # 子调用「刚开始 10 秒」

    problems = []
    token = bind_context(wall_clock_budget=180,
                         turn_started_at=time.time() - 100,   # 整轮已跑 100 秒
                         acc=_Acc())
    try:
        remaining = remaining_wall_clock()
        if remaining is None:
            problems.append("注入了预算却返回 None")
        elif not (70 <= remaining <= 90):
            problems.append(f"剩余预算应从整轮起点算（约 80 秒），实得 {remaining:.1f}")
    finally:
        reset_context(token)
    return problems


PURE_CHECKS = [
    ("_check_remaining_wall_clock", _check_remaining_wall_clock),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_budget_pure(name, fn, assert_passed):
    assert_passed(fn)
