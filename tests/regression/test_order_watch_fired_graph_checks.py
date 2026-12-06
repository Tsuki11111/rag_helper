"""app.agent.tools.order.graphs.watch_fired 回归用例（M32，2026-12-06）。

订单关注回访必须用固定模板：物流单号、退款金额只能来自 Java 传来的事实，
不能让模型补；同一次关注重复投递时只写一条 assistant 消息。
"""
import pytest

import app.agent.tools.order.graphs.watch_fired as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


class _FakeChatMessage:
    def __init__(self, existing=None):
        self.existing = existing

    def find_one(self, query, projection=None):
        return self.existing


class _FakeTool:
    def __init__(self, existing=None):
        self.chat_message = _FakeChatMessage(existing)


def _check_watch_reply_templates() -> list:
    """发货 / 退款完成：事实原样写进回复，并带 watch_action_no 幂等键。"""
    import app.agent.tools.order.graphs.watch_fired as module

    problems = []
    saved = []
    original_save = module.save_chat_message
    original_tool = module.get_history_mongo_tool
    module.get_history_mongo_tool = lambda: _FakeTool()
    module.save_chat_message = lambda *args, **kwargs: saved.append((args, kwargs))
    try:
        reply = run_order_watch_fired("sid-watch", "42", "tenant-a", {
            "watchActionNo": "w1",
            "orderNo": "NO20261206001",
            "event": "SHIPPED",
            "productName": "测试笔记本",
            "trackingNo": "SF1234567890",
        })
        for expected in ("NO20261206001", "测试笔记本", "已经发货", "SF1234567890"):
            if expected not in reply:
                problems.append(f"发货回访缺少「{expected}」：{reply!r}")
        if "退款" in reply:
            problems.append(f"发货回访不应提退款：{reply!r}")
        if len(saved) != 1:
            problems.append(f"发货回访应只写 1 条历史，实际 {len(saved)} 条")
        else:
            kwargs = saved[0][1]
            if kwargs.get("watch_action_no") != "w1":
                problems.append(f"发货回访缺少幂等键：{kwargs!r}")
            if saved[0][0][1] != "assistant":
                problems.append(f"回访角色不是 assistant：{saved[0][0][1]!r}")

        saved.clear()
        reply = run_order_watch_fired("sid-watch", "42", "tenant-a", {
            "watchActionNo": "w2",
            "orderNo": "NO20261206002",
            "event": "REFUNDED",
            "productName": "测试耳机",
            "refundAmount": "199.00",
        })
        for expected in ("NO20261206002", "测试耳机", "退款已经完成", "199.00"):
            if expected not in reply:
                problems.append(f"退款回访缺少「{expected}」：{reply!r}")
        if "物流单号" in reply:
            problems.append(f"退款回访不应提物流单号：{reply!r}")
        if len(saved) != 1:
            problems.append(f"退款回访应只写 1 条历史，实际 {len(saved)} 条")
        else:
            if saved[0][1].get("watch_action_no") != "w2":
                problems.append(f"退款回访缺少幂等键：{saved[0][1]!r}")

        # 已写过同一条关注回访：直接复用原文，不再插历史
        saved.clear()
        module.get_history_mongo_tool = lambda: _FakeTool({"text": "之前写过的回访"})
        reply = run_order_watch_fired("sid-watch", "42", "tenant-a", {
            "watchActionNo": "w1", "orderNo": "NO20261206001", "event": "SHIPPED"})
        if reply != "之前写过的回访":
            problems.append(f"重复投递没有复用原文：{reply!r}")
        if saved:
            problems.append(f"重复投递仍写入了历史：{saved!r}")
    finally:
        module.save_chat_message = original_save
        module.get_history_mongo_tool = original_tool
    return problems


PURE_CHECKS = [
    ("_check_watch_reply_templates", _check_watch_reply_templates),
]


@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_order_watch_fired_graph_pure(name, fn, assert_passed):
    assert_passed(fn)
