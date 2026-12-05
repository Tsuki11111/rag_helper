"""app.agent.runtime.grounding 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.runtime.grounding as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_high_risk_tokens() -> list:
    """确定性核对：金额/订单/型号命中与不命中；步骤号不误伤。"""
    problems = []
    ledger = "价格 ¥199.00；订单号 NO1234567890；型号 Brother HAK 180；物流单号 SF1234567890"
    user = "我的订单 NO1234567890"
    ok = "这款 ¥199.00，订单 NO1234567890，型号 HAK 180，第 2 步如图 3 所示。"
    if deterministic_issues(ok, ledger, user):
        problems.append(f"有依据的回复被误判：{deterministic_issues(ok, ledger, user)}")
    bad_money = deterministic_issues("这款 ¥299.00。", ledger, user)
    if not any(i["kind"] == "money" for i in bad_money):
        problems.append(f"改价未命中：{bad_money}")
    bad_order = deterministic_issues("订单 NO9999999999。", ledger, user)
    if not any(i["kind"] == "order_or_tracking" for i in bad_order):
        problems.append(f"伪造订单号未命中：{bad_order}")
    bad_model = deterministic_issues("型号 XYZ 999 支持无线。", ledger, user)
    if not any(i["kind"] == "model" for i in bad_model):
        problems.append(f"伪造型号未命中：{bad_model}")
    # 用户原话提供的短订单号也应算有依据（长 id 规则之外）
    if deterministic_issues("订单 A1B2C3D4E5F6。", "", "我的订单 A1B2C3D4E5F6"):
        problems.append("用户原话里的订单号被误判")
    return problems


def _check_grounding_repair() -> list:
    """校验/修复接线：命中→修复；校验失败→fail-open；修复失败→确定性降级。"""
    problems = []
    ledger = [{"tool": "product-kb", "content": "说明书：" + "安装步骤。" * 40}]
    reply = "安装时把膜盒插入支架，价格 ¥299.00，外观是白色。"

    old_verify, old_repair = _mod._verify_llm, _mod._repair_llm
    old_enabled = grounding_config.enabled
    old_min_tool = grounding_config.min_tool_chars
    old_min_reply = grounding_config.min_reply_chars
    grounding_config.enabled = True
    grounding_config.min_tool_chars = 1
    grounding_config.min_reply_chars = 1
    try:
        _mod._verify_llm = lambda q, l, r: {"unsupported": [
            {"text": "价格 ¥299.00", "reason": "台账没有", "severity": "critical"}], "error": ""}
        _mod._repair_llm = (
            lambda q, l, r, u: "安装时把膜盒插入支架。价格本轮资料未覆盖。")
        out, meta = ground_reply(reply, ledger, "怎么装膜盒？")
        if "299" in out:
            problems.append(f"修复后仍保留无依据价格：{out!r}")
        if not meta.get("verifier_used") or not meta.get("repair_used"):
            problems.append(f"校验/修复标记不对：{meta}")

        _mod._verify_llm = lambda q, l, r: {"unsupported": [], "error": "boom"}
        _mod._repair_llm = lambda q, l, r, u: ""
        out2, meta2 = ground_reply(reply, ledger, "怎么装膜盒？")
        if "299" in out2:
            problems.append(f"校验失败时未走确定性降级：{out2!r}")
        if meta2.get("error") != "boom":
            problems.append(f"校验失败未记录：{meta2}")

        # 工具返回很短（低于 min_tool_chars）但确定性核对命中价格：仍必须校验/修复，
        # 不能被「没有实质工具返回」的阈值挡掉（2026-11-18 真实冒烟踩到）。
        grounding_config.min_tool_chars = 999
        short_ledger = [{"tool": "product-kb", "content": "价格 199.00 元"}]
        _mod._verify_llm = lambda q, l, r: {"unsupported": [
            {"text": "价格 ¥299.00", "reason": "台账没有", "severity": "critical"}], "error": ""}
        _mod._repair_llm = lambda q, l, r, u: "价格 199.00 元。"
        out3, meta3 = ground_reply("价格 ¥299.00。", short_ledger, "")
        if "299" in out3 or not meta3.get("verifier_used"):
            problems.append(f"短工具返回时未触发校验/修复：{out3!r} / {meta3}")
    finally:
        _mod._verify_llm, _mod._repair_llm = old_verify, old_repair
        grounding_config.enabled = old_enabled
        grounding_config.min_tool_chars = old_min_tool
        grounding_config.min_reply_chars = old_min_reply
    return problems


PURE_CHECKS = [
    ("_check_high_risk_tokens", _check_high_risk_tokens),
    ("_check_grounding_repair", _check_grounding_repair),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_grounding_pure(name, fn, assert_passed):
    assert_passed(fn)
