"""app.agent.capabilities.product_kb.application.nodes.node_retrieval_gate 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.application.nodes.node_retrieval_gate as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_gate_routing_and_evidence() -> list:
    """
    离线自测：检索循环的路由与证据回落（纯逻辑，零依赖、不调模型）

    守四件事：
    1. 充分 → 作答；不足且轮次/预算允许 → 重试
    2. 达上限 / 预算不足 / 循环关闭 → 一律作答（绝不无限循环）
    3. 充分轮用充分轮证据；循环耗尽用**第一轮**证据（防漂移的核心）
    4. 红灯判定覆盖：无证据 / 纯联网 / 重排降级 / 本地过少；健康轮次不触发判定

    :return: 问题描述列表，空表示通过
    """
    problems = []

    route_cases = [
        ("充分", dict(round_no=1, max_rounds=2, verdict="sufficient", budget_ok=True), "answer"),
        ("不足且可重试", dict(round_no=1, max_rounds=2, verdict="retry", budget_ok=True), "retrieve"),
        ("达轮次上限", dict(round_no=2, max_rounds=2, verdict="retry", budget_ok=True), "answer"),
        ("预算不足", dict(round_no=1, max_rounds=2, verdict="retry", budget_ok=False), "answer"),
        ("循环关闭", dict(round_no=1, max_rounds=1, verdict="retry", budget_ok=True), "answer"),
    ]
    for name, kwargs, expect in route_cases:
        got = _decide_next(**kwargs)
        if got != expect:
            problems.append(f"路由「{name}」：期望 {expect}，实得 {got}")

    docs1 = [{"text": "第一轮", "score": 0.5, "source": "local"}]
    docs2 = [{"text": "第二轮", "score": 0.9, "source": "local"}]
    # 重试轮不改写证据
    got, _ = _choose_evidence(
        next_route="retrieve", round_no=1, docs=docs1, web_only=False,
        best_docs=[], best_web_only=False, anchor_docs=docs1, anchor_web_only=False)
    if got is not None:
        problems.append(f"重试轮不该改写证据，实得 {got!r}")
    # 充分轮用充分轮证据（第二轮充分 → 第二轮）
    got, web = _choose_evidence(
        next_route="answer", round_no=2, docs=docs2, web_only=False,
        best_docs=docs2, best_web_only=False, anchor_docs=docs1, anchor_web_only=True)
    if got != docs2 or web is not False:
        problems.append(f"充分轮证据不对：{got!r} / web_only={web!r}")
    # 循环耗尽 → 第一轮证据（即使第二轮分数更高）
    got, web = _choose_evidence(
        next_route="answer", round_no=2, docs=docs2, web_only=False,
        best_docs=[], best_web_only=False, anchor_docs=docs1, anchor_web_only=True)
    if got != docs1 or web is not True:
        problems.append(f"耗尽应回落到第一轮证据，实得 {got!r} / web_only={web!r}")

    red_cases = [
        ("无证据", [], False, True),
        ("纯联网", [{"source": "web", "score": 0.8}], True, True),
        ("重排降级", [{"source": "local", "score": 0.0}] * 3, False, True),
        ("本地过少", [{"source": "local", "score": 0.8}], False, True),
        ("健康轮次",
         [{"source": "local", "score": 0.8}] * pipeline_config.rerank_min_topk,
         False, False),
    ]
    # 用例必须与用户 .env 无关：RETRIEVAL_JUDGE_ALWAYS=true 时健康轮次也会有红灯，
    # 那是配置行为、不是用例要守的东西 —— 这里临时关掉再判
    saved_always = pipeline_config.retrieval_judge_always
    pipeline_config.retrieval_judge_always = False
    try:
        for name, docs, web_only, expect in red_cases:
            got, reason = _is_red_flagged(docs, web_only)
            if bool(got) != expect:
                problems.append(f"红灯判定「{name}」：期望 {expect}，实得 {got}（{reason}）")
    finally:
        pipeline_config.retrieval_judge_always = saved_always

    # 检索词回退：探针 → 意图锚 → 原始问题
    fallback_cases = [
        ({"retrieval_query": "探针", "rewritten_query": "锚", "original_query": "原"}, "探针"),
        ({"rewritten_query": "锚", "original_query": "原"}, "锚"),
        ({"original_query": "原"}, "原"),
        ({}, ""),
    ]
    for state, expect in fallback_cases:
        got = resolve_retrieval_query(state)
        if got != expect:
            problems.append(f"检索词回退：期望 {expect!r}，实得 {got!r}")

    return problems


PURE_CHECKS = [
    ("_check_gate_routing_and_evidence", _check_gate_routing_and_evidence),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_node_retrieval_gate_pure(name, fn, assert_passed):
    assert_passed(fn)
