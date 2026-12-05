"""app.agent.capabilities.order_service.application.graphs.order_confirmed 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.order_service.application.graphs.order_confirmed as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_order_confirmed_reply() -> list:
    """下单成功回复：列出订单号/金额/状态，并且只写一条 assistant 历史。"""
    import app.agent.capabilities.order_service.application.graphs.order_confirmed as module

    problems = []
    saved = []
    original_save = module.save_chat_message
    module.save_chat_message = lambda *args, **kwargs: saved.append((args, kwargs))
    try:
        reply = run_order_confirmed(
            "sid-order", "42", "tenant-a",
            [
                {"orderNo": "NO20261025001", "totalAmount": "199.00",
                 "statusLabel": "待支付"},
                {"orderNo": "NO20261025002", "totalAmount": "88.00",
                 "statusLabel": "待支付"},
            ],
        )
        for expected in ("下单成功", "NO20261025001", "NO20261025002",
                         "199.00", "88.00"):
            if expected not in reply:
                problems.append(f"成功回复缺少「{expected}」：{reply!r}")
        if "待支付" in reply:
            problems.append(f"历史消息不应写死易变状态：{reply!r}")
        if len(saved) != 1:
            problems.append(f"成功回复应只写 1 条历史，实际 {len(saved)} 条")
        elif saved[0][0][1] != "assistant":
            problems.append(f"回复写入角色不是 assistant：{saved[0][0][1]!r}")

        saved.clear()
        reply = run_order_confirmed("sid-order", "42", "tenant-a", [])
        if "下单成功" not in reply or "我的订单" not in reply:
            problems.append(f"空订单兜底回复不完整：{reply!r}")
        if len(saved) != 1:
            problems.append(f"空订单也应只写 1 条历史，实际 {len(saved)} 条")
    finally:
        module.save_chat_message = original_save
    return problems


PURE_CHECKS = [
    ("_check_order_confirmed_reply", _check_order_confirmed_reply),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_order_confirmed_graph_pure(name, fn, assert_passed):
    assert_passed(fn)
