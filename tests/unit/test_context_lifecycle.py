"""context 生命周期：open/close 成对，复位后不把状态漏到下一轮。"""
from app.agent.context import (
    add_form,
    add_sub_outcome,
    capture_evidence_enabled,
    close_collectors,
    close_turn_context,
    current_forms,
    current_history_product,
    current_prior_answer,
    current_user_question,
    open_collectors,
    open_turn_context,
    web_search_enabled,
)


def test_turn_context_roundtrip():
    assert web_search_enabled() is True
    assert current_user_question() == ""

    tokens = open_turn_context(
        enable_web_search=False,
        user_question="烫金膜盒怎么装",
        history_product={"item_name": "HAK 180"},
        prior_answer="上次的回答",
        capture_evidence=True,
    )
    assert web_search_enabled() is False
    assert current_user_question() == "烫金膜盒怎么装"
    assert current_history_product() == {"item_name": "HAK 180"}
    assert current_prior_answer() == "上次的回答"
    assert capture_evidence_enabled() is True

    close_turn_context(tokens)
    assert web_search_enabled() is True
    assert current_user_question() == ""
    assert current_history_product() == {}
    assert current_prior_answer() == ""
    assert capture_evidence_enabled() is False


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
