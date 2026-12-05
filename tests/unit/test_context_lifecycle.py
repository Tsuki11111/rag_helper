"""TurnContext 是单轮只读输入；实例之间互不共享；收集器 open/close 成对。"""
from app.agent.context import (
    TurnContext,
    add_form,
    add_sub_outcome,
    close_collectors,
    current_forms,
    open_collectors,
)


def test_turn_context_defaults_and_isolation():
    default = TurnContext()
    assert default.enable_web_search is True
    assert default.user_question == ""
    assert default.history_product == {}
    assert default.prior_answer == ""
    assert default.capture_evidence is False

    first = TurnContext(
        enable_web_search=False,
        user_question="烫金膜盒怎么装",
        history_product={"item_name": "HAK 180"},
        prior_answer="上次的回答",
        capture_evidence=True,
    )
    second = TurnContext()
    first.history_product["mutated"] = True
    assert "mutated" not in second.history_product
    assert second.enable_web_search is True
    assert first.model_copy(update={"user_question": "x"}).user_question == "x"


def test_collectors_roundtrip():
    collectors = open_collectors()
    add_sub_outcome({"rag_query": "q"})
    add_form({"form_id": "form_1"})

    assert collectors.sub_outcomes == [{"rag_query": "q"}]
    assert current_forms() == [{"form_id": "form_1"}]

    close_collectors(collectors)
    assert current_forms() == []

    # 复位后的写入应被忽略，不能串到下一轮
    add_sub_outcome({"rag_query": "下一轮"})
    assert collectors.sub_outcomes == [{"rag_query": "q"}]
