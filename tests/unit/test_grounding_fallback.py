"""终稿接地的兜底话术必须是面向用户的自然表达，不能泄露内部口径。"""
from app.agent.runtime.grounding import FALLBACK_UNCOVERED
from app.core.load_prompt import load_prompt


def test_fallback_wording_is_customer_facing():
    assert "本轮资料未覆盖" not in FALLBACK_UNCOVERED
    assert "没法确认" in FALLBACK_UNCOVERED


def test_repair_prompt_prefers_deletion():
    text = load_prompt("reply_repair")
    assert "优先整句删除" in text
    # 内部口径只出现在「不要使用」里，不能再作为输出示例
    assert "不要使用「本轮资料未覆盖」" in text
    assert "这部分我暂时没法确认" in text


def test_verifier_exempts_platform_flow_sentences():
    """回访后续是平台服务流程，不能按「无依据事实」被改写成无法确认。"""
    text = load_prompt("reply_verifier")
    assert "服务流程表述" in text
    assert "商家处理后会通过" in text
    assert "仍要标出" in text
