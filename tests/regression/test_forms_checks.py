"""app.agent.tools.forms 回归用例（D48 Phase 5：interrupt 表单）。

工具在 `interrupt()` 处挂起；这里 monkeypatch `interrupt` 模拟「用户提交后恢复」，
只验证恢复后的业务动作与文案，不依赖 LangGraph / Redis / Java。
"""
import pytest

import app.agent.tools.forms as _form_tools

# 本文件测业务行为，直接取回底层函数（Form 工具已包装成 StructuredTool）
request_refund_reason_form = _form_tools.request_refund_reason_form.func
request_address_edit_form = _form_tools.request_address_edit_form.func


def _run_with_resume(resume, fn, *args):
    """模拟中断恢复：捕获下发的表单，按 resume 规则返回提交值。"""
    captured = {}
    real_interrupt = _form_tools.interrupt

    def fake_interrupt(payload):
        captured["payload"] = payload
        if callable(resume):
            return resume(payload)
        return resume

    _form_tools.interrupt = fake_interrupt
    try:
        text = fn(*args)
    finally:
        _form_tools.interrupt = real_interrupt
    return text, captured.get("payload") or {}


def _check_forms_roundtrip() -> list:
    """回归：下发 → 模拟提交 → 恢复后按 form_type 调业务动作。

    覆盖：退款原因 / 地址修改 / 原因缺失 / form_id 对不上 / 地址必填缺失。
    """
    problems = []

    # ── 退款原因：恢复后生成退款草稿（打桩 prepare_refund）──
    import app.agent.tools.order.actions as oa
    from langchain_core.tools import tool

    real_prepare = oa.prepare_refund
    calls = []

    @tool("prepare_refund")
    def _fake_prepare(order_no: str, reason: str = "") -> str:
        """测试用退款草稿：只记录入参，不访问 Java。"""
        calls.append((order_no, reason))
        return "退款申请草稿已生成（尚未提交）。"

    oa.prepare_refund = _fake_prepare
    try:
        text, payload = _run_with_resume(
            lambda p: {"form_id": p["form"]["form_id"],
                       "values": {"reason": "商品有瑕疵"}},
            request_refund_reason_form, "NO1")
        form = payload.get("form") or {}
        if form.get("form_type") != "refund_reason":
            problems.append(f"form_type 不对：{form.get('form_type')}")
        if (form.get("meta") or {}).get("orderNo") != "NO1":
            problems.append(f"meta 没带订单号：{form.get('meta')}")
        if (form.get("fields") or [{}])[0].get("options"):
            problems.append("退款原因选项不应由 rag_helper 硬编码")
        if calls != [("NO1", "商品有瑕疵")]:
            problems.append(f"恢复后没有按表单值调工具：calls={calls}")
        if "退款申请草稿" not in text:
            problems.append(f"恢复后的回答不对：{text!r}")

        # 原因缺失 → 固定提示，不调工具
        calls.clear()
        text, _ = _run_with_resume(
            lambda p: {"form_id": p["form"]["form_id"], "values": {}},
            request_refund_reason_form, "NO1")
        if "退款原因还没有选" not in text or calls:
            problems.append(f"缺原因没拦下：text={text!r} calls={calls}")

        # form_id 对不上 → 按失效处理，不调工具
        calls.clear()
        text, _ = _run_with_resume(
            {"form_id": "form_other", "values": {"reason": "商品有瑕疵"}},
            request_refund_reason_form, "NO1")
        if "失效" not in text or calls:
            problems.append(f"form_id 对不上没拦下：text={text!r} calls={calls}")
    finally:
        oa.prepare_refund = real_prepare

    # ── 改地址：恢复后直接调 Java 内部接口（打桩 call）──
    import app.clients.its_mygo_client as imc
    real_call = imc.call
    sent = {}

    def _fake_call(path, payload=None, **kwargs):
        sent.update(path=path, payload=payload)
        return {"summary": {"address": {"receiver": "李四",
                                        "address": "杭州市西湖区"}}}, ""

    imc.call = _fake_call
    try:
        text, payload = _run_with_resume(
            lambda p: {"form_id": p["form"]["form_id"],
                       "values": {"receiver": "李四", "phone": "13800002222",
                                  "province": "浙江省", "city": "杭州市",
                                  "district": "西湖区", "detail": "文三路 1 号"}},
            request_address_edit_form, 1590)
        form = payload.get("form") or {}
        if form.get("form_type") != "address_edit":
            problems.append(f"地址 form_type 不对：{form.get('form_type')}")
        if sent.get("path") != "/internal/agent/actions/address":
            problems.append(f"改地址没走内部接口：{sent}")
        if "已更新" not in text:
            problems.append(f"改地址回答不对：{text!r}")

        # 必填缺失 → 固定提示，不调接口
        sent.clear()
        text, _ = _run_with_resume(
            lambda p: {"form_id": p["form"]["form_id"],
                       "values": {"receiver": "李四"}},
            request_address_edit_form, 1590)
        if "不完整" not in text or sent:
            problems.append(f"地址必填缺失没拦下：text={text!r} sent={sent}")
    finally:
        imc.call = real_call
    return problems


PURE_CHECKS = [
    ("_check_forms_roundtrip", _check_forms_roundtrip),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_forms_pure(name, fn, assert_passed):
    assert_passed(fn)
