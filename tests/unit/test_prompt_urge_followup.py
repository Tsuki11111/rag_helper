"""催办成功后必须回访安抚用户：主提示与话术规范都要有明确要求。"""
from app.core.load_prompt import load_prompt


def test_main_prompt_requires_urge_followup():
    text = load_prompt("main_agent")
    assert "通知商家后要回访用户" in text
    assert "站在用户角度共情安抚" in text
    assert "不承诺具体时效" in text
    assert "不逐单重复安抚" in text
    assert "催办没成功时" in text
    assert "不要猜商家接下来会怎么处理" in text
    assert "订单状态 / 发货 / 退款问题必须本轮查单" in text
    assert "不要拿历史消息里的订单、状态或物流回答" in text
    assert "历史消息里的订单状态" in text


def test_tone_guide_has_urge_followup_template():
    text = load_prompt("tone_guide")
    assert "催办回访" in text
    assert "您的感受我理解" in text
    # 不再承诺「我帮您盯着」这类做不到的主动跟进
    assert "我帮您盯着" not in text
