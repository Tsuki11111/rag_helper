"""app.agent.tools.order.query 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import httpx
import pytest

import app.agent.tools.order.query as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# D48：工具已包装成 StructuredTool；本文件测业务行为，直接取回底层函数。
query_orders = _mod.query_orders.func


def _check_order_service_tools() -> list:
    """订单查询工具：无票据不发请求、有票据带对头/体、返回格式化、异常降级。"""
    from app.core.tool_context import reset_tool_context, set_tool_context

    problems = []
    real_post = httpx.post

    # ① 没有票据：不发请求，返回可读提示
    calls = {"n": 0}

    def _no_call(*a, **k):
        calls["n"] += 1
        raise AssertionError("没有票据时不应调用 Java")

    httpx.post = _no_call
    try:
        text = query_orders(order_no="NO123")
        if calls["n"] != 0:
            problems.append("无票据时仍发起了 HTTP 请求")
        if "权限" not in text:
            problems.append(f"无票据提示不清晰：{text!r}")
    finally:
        httpx.post = real_post

    # ② 有票据：校验请求头 / 请求体，并检查格式化结果
    captured = {}

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"code": 200, "data": [{
                "orderNo": "NO123",
                "status": "PAID",
                "statusLabel": "待发货",
                "merchantName": "测试店",
                "totalAmount": "199.00",
                "trackingNo": "",
                "createdAt": "2026-10-21 10:00:00",
                "paidAt": "2026-10-21 10:01:00",
                "shippedAt": "",
                "logistics": {
                    "status": "IN_TRANSIT", "statusLabel": "运输中",
                    "eta": "2026-10-22 12:00:00", "carrier": "买够速运",
                    "courierName": "王师傅", "progress": 42,
                },
                "items": [{"productName": "烫金机", "specText": "颜色:白",
                           "quantity": 1, "unitPrice": "199.00"}],
            }]}

    def _fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _Resp()

    token = set_tool_context("ticket-abc", "42")
    httpx.post = _fake_post
    try:
        text = query_orders(order_no="NO123", status="PAID", limit=3)
        if captured.get("headers", {}).get("X-Agent-Ticket") != "ticket-abc":
            problems.append("请求未带 X-Agent-Ticket")
        if captured.get("json", {}).get("orderNo") != "NO123":
            problems.append("请求体未传订单号")
        if captured.get("json", {}).get("status") != "PAID":
            problems.append("请求体未传状态")
        for expected in ("NO123", "待发货", "烫金机", "测试店", "199.00",
                         "运输中", "预计 2026-10-22 12:00:00 送达"):
            if expected not in text:
                problems.append(f"格式化结果缺少 {expected!r}")
        for forbidden in ("13800000000", "杭州市西湖区"):
            if forbidden in text:
                problems.append(f"格式化结果泄露了 PII：{forbidden!r}")
    finally:
        httpx.post = real_post
        reset_tool_context(token)

    # ③ 编程错误：给出内部错误提示、不伪装成平台暂时不可用、不抛
    def _boom(*a, **k):
        raise RuntimeError("boom")

    token = set_tool_context("ticket", "1")
    httpx.post = _boom
    try:
        text = query_orders()
        if "内部错误" not in text:
            problems.append(f"编程错误提示不清晰：{text!r}")
    finally:
        httpx.post = real_post
        reset_tool_context(token)

    return problems


PURE_CHECKS = [
    ("_check_order_service_tools", _check_order_service_tools),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_order_query_pure(name, fn, assert_passed):
    assert_passed(fn)
