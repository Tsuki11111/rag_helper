"""app.agent.tools.report 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.tools.report as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# D48：工具已包装成 StructuredTool；本文件测业务行为，直接取回底层函数。
get_consumption_report = _mod.get_consumption_report.func


def _check_consumption_report() -> list:
    """回归：参数正确、金额只来自接口、空数据/错误都有可读文案。"""
    problems: list = []
    real_call = _mod.call
    captured: dict = {}

    def _fake(path, method="POST", read_only=False, params=None, **kwargs):
        captured.update(path=path, method=method, read_only=read_only, params=params)
        return {
            "label": "2026年11月", "orderCount": 3,
            "paidAmount": "358.00", "refundedAmount": "0.00", "netAmount": "358.00",
            "discountAmount": "20.00", "avgOrderAmount": "119.33",
            "categories": [{"name": "办公设备", "amount": "199.00", "count": 2}],
            "merchants": [{"name": "平台自营", "amount": "358.00"}],
            "topProducts": [{"name": "RS-12 数字万用表", "amount": "318.00", "count": 2}],
            "monthly": [{"month": "2026-11", "amount": "358.00"}],
        }, ""

    _mod.call = _fake
    try:
        text = get_consumption_report("month", "2026-11")
        if captured.get("path") != "/internal/agent/reports/consumption":
            problems.append(f"接口路径不对：{captured}")
        if captured.get("method") != "GET" or not captured.get("read_only"):
            problems.append(f"应走只读 GET：{captured}")
        if (captured.get("params") or {}).get("period") != "month":
            problems.append(f"参数不对：{captured.get('params')}")
        for expected in ("共 3 笔订单", "¥358.00", "办公设备", "平台自营", "RS-12"):
            if expected not in text:
                problems.append(f"摘要缺少 {expected!r}：{text!r}")

        # 无订单 → 明确说没有
        _mod.call = lambda *a, **k: ({"label": "2026年11月", "orderCount": 0}, "")
        empty = get_consumption_report("month")
        if "还没有已支付" not in empty:
            problems.append(f"空报告文案不对：{empty!r}")

        # 接口错误 → 原样转述可读提示
        _mod.call = lambda *a, **k: (None, "平台服务暂时不可用，请稍后再试。")
        err = get_consumption_report("month")
        if "暂时不可用" not in err:
            problems.append(f"错误未转述：{err!r}")
    finally:
        _mod.call = real_call
    return problems


PURE_CHECKS = [
    ("_check_consumption_report", _check_consumption_report),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_report_tools_pure(name, fn, assert_passed):
    assert_passed(fn)
