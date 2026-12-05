"""app.agent.tools.product_guide.profile_tools 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.tools.product_guide.profile_tools as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# D48：工具已包装成 StructuredTool；本文件测业务行为，直接取回底层函数。
get_user_profile = _mod.get_user_profile.func


def _check_user_profile_tool() -> list:
    """回归：路径/只读、正常摘要、冷启动与错误降级。"""
    problems: list = []
    real_call = _mod.call
    captured: dict = {}

    def _fake(path, method="POST", read_only=False, params=None, **kwargs):
        captured.update(path=path, method=method, read_only=read_only)
        return {
            "coldStart": False, "orderCount": 3,
            "topCategories": [{"categoryId": 1, "name": "办公设备", "count": 2}],
            "topBrands": [{"name": "H3C", "count": 2}],
            "priceBand": {"min": "40.00", "avg": "50.00", "max": "60.00"},
            "recentViews": [{"categoryId": 2, "name": "打印耗材", "count": 1}],
            "favoriteCategories": [{"categoryId": 3, "name": "数码配件", "count": 1}],
            "avgRating": 4.8,
        }, ""

    _mod.call = _fake
    try:
        text = get_user_profile()
        if captured.get("path") != "/internal/agent/profile":
            problems.append(f"接口路径不对：{captured}")
        if captured.get("method") != "GET" or not captured.get("read_only"):
            problems.append(f"应走只读 GET：{captured}")
        for expected in ("3 笔已支付订单", "办公设备", "H3C", "¥40.00~¥60.00", "4.8"):
            if expected not in text:
                problems.append(f"画像摘要缺少 {expected!r}：{text!r}")

        _mod.call = lambda *a, **k: ({"coldStart": True}, "")
        cold = get_user_profile()
        if "冷启动" not in cold:
            problems.append(f"冷启动提示不对：{cold!r}")

        _mod.call = lambda *a, **k: (None, "平台服务暂时不可用，请稍后再试。")
        err = get_user_profile()
        if "暂时不可用" not in err:
            problems.append(f"错误未转述：{err!r}")
    finally:
        _mod.call = real_call
    return problems


PURE_CHECKS = [
    ("_check_user_profile_tool", _check_user_profile_tool),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_profile_tools_pure(name, fn, assert_passed):
    assert_passed(fn)
