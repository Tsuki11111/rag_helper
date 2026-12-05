"""app.agent.runtime.forms 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.runtime.forms as _mod
import app.agent.tools.forms as _form_tools
from app.agent.context import close_collectors, current_forms, open_collectors

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})
globals().update({k: v for k, v in vars(_form_tools).items() if not k.startswith("__")})

# D48：工具已包装成 StructuredTool；本文件测业务行为，直接取回底层函数。
request_refund_reason_form = _form_tools.request_refund_reason_form.func
request_address_edit_form = _form_tools.request_address_edit_form.func


def _check_forms_roundtrip() -> list:
    """回归：下发 → 回传 → 按 form_type 调工具；过期/重复/缺值都拒绝。"""
    problems = []
    collectors = open_collectors()
    try:
        text = request_refund_reason_form("20261107164942602122")
        forms = current_forms()
        if len(forms) != 1:
            problems.append(f"表单未入收集器：{forms}")
        if "表单" not in text or "还没有申请退款" not in text:
            problems.append(f"下发文案口径不对：{text!r}")
        form = forms[0]
        if form.get("form_type") != "refund_reason":
            problems.append(f"form_type 不对：{form.get('form_type')}")
        if (form.get("meta") or {}).get("orderNo") != "20261107164942602122":
            problems.append(f"meta 没带订单号：{form.get('meta')}")
        # 评审结论 §9：原因选项由平台补全，rag_helper 不硬编码
        if (form.get("fields") or [{}])[0].get("options"):
            problems.append("退款原因选项不应由 rag_helper 硬编码")
    finally:
        close_collectors(collectors)

    # 回传：直接调工具（打桩 prepare_refund，验证参数是表单里的 reason）
    import app.agent.tools.order.actions as oa
    real_prepare = oa.prepare_refund
    calls = []

    from langchain_core.tools import tool

    @tool("prepare_refund")
    def _fake_prepare(order_no: str, reason: str = "") -> str:
        """测试用退款草稿：只记录入参，不访问 Java。"""
        calls.append((order_no, reason))
        return "退款申请草稿已生成（尚未提交）。"

    oa.prepare_refund = _fake_prepare
    try:
        form = build_form(form_type="refund_reason", title="t",
                          fields=[{"name": "reason", "type": "select"}],
                          meta={"orderNo": "NO1"})
        history = [{"role": "assistant", "forms": [form]}]
        result = dispatch_form_result(form["form_id"], {"reason": "商品有瑕疵"}, history)
        if not result.get("ok") or calls != [("NO1", "商品有瑕疵")]:
            problems.append(f"回传未直接调工具：result={result} calls={calls}")
        if "退款申请草稿" not in result.get("answer", ""):
            problems.append(f"回传回答不对：{result.get('answer')!r}")

        # 已用过（历史里出现 form_result_for）→ 拒绝
        used_hist = [{"role": "assistant", "forms": [form]},
                     {"role": "assistant", "form_result_for": form["form_id"]}]
        again = dispatch_form_result(form["form_id"], {"reason": "其他"}, used_hist)
        if again.get("kind") != "expired":
            problems.append(f"重复提交未被拒绝：{again}")

        # 过期 → 拒绝
        old = build_form(form_type="refund_reason", title="t", fields=[], meta={"orderNo": "NO1"})
        old["created_at"] = int(time.time()) - FORM_TTL_SECONDS - 10
        expired = dispatch_form_result(old["form_id"], {"reason": "其他"},
                                       [{"role": "assistant", "forms": [old]}])
        if expired.get("kind") != "expired":
            problems.append(f"过期表单未被拒绝：{expired}")

        # 缺原因 → 拒绝
        missing = dispatch_form_result(form["form_id"], {}, [{"role": "assistant", "forms": [form]}])
        if missing.get("kind") != "invalid":
            problems.append(f"缺值未被拒绝：{missing}")

        # 改地址：下发 + 回传直接调 Java 内部接口（打桩）
        addr_collectors = open_collectors()
        try:
            addr_text = request_address_edit_form(1590)
            addr_forms = current_forms()
        finally:
            close_collectors(addr_collectors)
        if not addr_forms or addr_forms[0].get("form_type") != "address_edit":
            problems.append(f"地址表单未下发：{addr_forms}")
        addr_form = addr_forms[0] if addr_forms else {}
        import app.clients.its_mygo_client as imc
        real_call = imc.call
        sent = {}

        def _fake_call(path, payload=None, **kwargs):
            sent.update(path=path, payload=payload)
            return {"summary": {"address": {"receiver": "李四", "address": "杭州市西湖区"}}}, ""

        imc.call = _fake_call
        try:
            addr_result = dispatch_form_result(
                addr_form.get("form_id"),
                {"receiver": "李四", "phone": "13800002222", "province": "浙江省",
                 "city": "杭州市", "district": "西湖区", "detail": "文三路 1 号"},
                [{"role": "assistant", "forms": [addr_form]}])
        finally:
            imc.call = real_call
        if not addr_result.get("ok") or sent.get("path") != "/internal/agent/actions/address":
            problems.append(f"改地址未走内部接口：{addr_result} / {sent}")
        if addr_result.get("ok") and "已更新" not in addr_result.get("answer", ""):
            problems.append(f"改地址回答不对：{addr_result.get('answer')!r}")
        # 必填缺失 → 拒绝且不调接口
        sent.clear()
        imc.call = _fake_call
        try:
            addr_missing = dispatch_form_result(
                addr_form.get("form_id"), {"receiver": "李四"},
                [{"role": "assistant", "forms": [addr_form]}])
        finally:
            imc.call = real_call
        if addr_missing.get("kind") != "invalid" or sent:
            problems.append(f"地址必填缺失未拦下：{addr_missing} / {sent}")
    finally:
        oa.prepare_refund = real_prepare
    return problems


PURE_CHECKS = [
    ("_check_forms_roundtrip", _check_forms_roundtrip),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_forms_pure(name, fn, assert_passed):
    assert_passed(fn)
