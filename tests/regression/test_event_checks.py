"""final 事件与 run_main_agent 返回值契约的 pytest 用例。"""
import pytest

from app.agent.runtime.events import (
    FINAL_FIELDS, TURN_RESULT_FIELDS, build_final_event, build_turn_result,
)


def test_final_event_contract():
    """final 事件必须带商品卡/表单到两个 transport 共用的 payload。"""
    ev = {
        "type": "final", "text": "给你推荐 2 款", "web_only": True,
        "images": [{"url": "http://img/1.png", "caption": "图 1"}],
        "products": [{"productId": "11", "name": "路由器"}],
        "forms": [{"form_id": "f1", "form_type": "refund_reason"}],
    }
    payload = build_final_event(ev)
    assert payload["text"] == "给你推荐 2 款"
    assert [p.get("productId") for p in payload["products"]] == ["11"]
    assert [f.get("form_id") for f in payload["forms"]] == ["f1"]
    assert payload["images"] == ev["images"]
    assert payload["web_only"] is True

    empty = build_final_event({"type": "final"})
    for key in FINAL_FIELDS:
        assert key in empty, f"final 空事件缺字段：{key}"


def test_turn_result_contract():
    """run_main_agent 返回值必须始终带全部 12 个字段，默认值不能跨结果共享。"""
    expected = {
        "run_id", "reply", "outcome", "error", "usage_text", "usage",
        "images", "products", "forms", "web_only", "sub_outcomes", "grounding",
    }
    result = build_turn_result(outcome="answered", run_id="r1", reply="好的")
    assert set(result) == expected
    assert len(result) == 12
    assert set(TURN_RESULT_FIELDS) == expected
    assert result["outcome"] == "answered"
    assert result["reply"] == "好的"
    assert result["usage"] == {}
    assert result["web_only"] is False

    # 默认的 list / dict 必须每次新建：共享会让上一轮的图卡漏进下一轮
    first = build_turn_result(outcome="answered")
    first["images"].append({"url": "x"})
    first["usage"]["calls"] = 1
    second = build_turn_result(outcome="answered")
    assert second["images"] == [] and second["usage"] == {}

    with pytest.raises(TypeError):
        build_turn_result(run_id="r1")                        # 忘传 outcome
    with pytest.raises(TypeError):
        build_turn_result(outcome="answered", groundding={})  # 拼错键名
