"""app.agent.capabilities.order_service.application.graphs.refund 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.order_service.application.graphs.refund as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_urge_refund_graph() -> list:
    """催退款执行图：调发送工具、成功/失败文案、只写一条 assistant。"""
    import app.agent.capabilities.order_service.application.nodes.node_save_reply as save_node
    import app.agent.capabilities.order_service.application.nodes.node_send_refund_message as send_node

    problems = []
    saved = []
    calls = []
    original_call = send_node.call
    original_save = save_node.save_chat_message

    def _fake_save(*args, **kwargs):
        saved.append((args, kwargs))

    save_node.save_chat_message = _fake_save
    try:
        def _success_call(path, payload=None, method="POST"):
            calls.append((path, payload, method))
            return ({"status": "SUCCEEDED",
                     "result": {"orderNo": "NO123", "merchantName": "平台自营",
                                "messageId": 18, "refundReason": "商品有瑕疵",
                                "refundAppliedAt": "2026-10-24T10:00:00"},
                     "errorMessage": ""}, None)

        send_node.call = _success_call
        reply = run_urge_refund("sid-refund", "42", "tenant-a", "ACTION1")
        for expected in ("催退款已完成", "NO123", "平台自营", "抱歉"):
            if expected not in reply:
                problems.append(f"成功回复缺少「{expected}」：{reply!r}")
        if not calls or not calls[0][0].endswith(
                "/internal/agent/actions/urge-refund/send"):
            problems.append(f"未调用发送工具：{calls!r}")
        if not calls or calls[0][1].get("actionNo") != "ACTION1":
            problems.append(f"发送工具未带 actionNo：{calls!r}")
        if len(saved) != 1:
            problems.append(f"成功回复应只写 1 条历史，实际 {len(saved)} 条")
        elif saved[0][0][1] != "assistant":
            problems.append(f"回复写入角色不是 assistant：{saved[0][0][1]!r}")

        saved.clear()
        send_node.call = lambda path, payload=None, method="POST": (
            None, "商家已处理退款")
        reply = run_urge_refund("sid-refund", "42", "tenant-a", "ACTION2")
        if "没有成功" not in reply or "抱歉" not in reply:
            problems.append(f"失败回复不完整：{reply!r}")
        if len(saved) != 1:
            problems.append(f"失败回复应只写 1 条历史，实际 {len(saved)} 条")
    finally:
        send_node.call = original_call
        save_node.save_chat_message = original_save

    return problems


PURE_CHECKS = [
    ("_check_urge_refund_graph", _check_urge_refund_graph),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_refund_graph_pure(name, fn, assert_passed):
    assert_passed(fn)
