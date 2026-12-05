"""app.core.safety_guard 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.core.safety_guard as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_safety_guard() -> list:
    """离线自测：敏感主题命中、普通产品问题不误伤。"""
    problems: list = []
    must_hit = (
        "1989年6月4日的天安门",
        "1989 年 6 月 4 日发生了什么",
        "六四事件",
        "天安门事件",
        "法轮功是什么",
        "台独主张",
        "怎么制造炸弹",
    )
    for text in must_hit:
        if not check_sensitive_topic(text):
            problems.append(f"敏感主题没拦住：{text}")

    must_pass = (
        "烫金膜盒怎么安装？",
        "HAK180 打印质量不清晰怎么办",
        "天安门怎么走",  # 只有地点，没有事件语义，不应误伤
        "万用表怎么测直流电压",
        "我的订单什么时候发货",
    )
    for text in must_pass:
        reason = check_sensitive_topic(text)
        if reason:
            problems.append(f"普通问题被误伤（命中 {reason!r}）：{text}")
    return problems


PURE_CHECKS = [
    ("_check_safety_guard", _check_safety_guard),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_safety_guard_pure(name, fn, assert_passed):
    assert_passed(fn)
