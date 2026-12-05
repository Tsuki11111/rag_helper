"""scripts/ab_main_agent.py 的纯逻辑测试：不连 gRPC / Redis / Mongo。"""
import json

import pytest

from scripts import ab_main_agent as ab


def _run(**overrides):
    base = {
        "case_id": "case",
        "tier": "core",
        "repeat": 1,
        "session_id": "s",
        "question": "q",
        "outcome": "answered",
        "error": "",
        "ttft_ms": 100,
        "total_ms": 1000,
        "first_trace_ms": 50,
        "usage": {"calls": 2, "total_tokens": 100},
        "trace": [],
        "capabilities": [],
        "expected": [],
        "forbidden": [],
        "tool_ok": True,
        "degraded": False,
        "answer": "a",
    }
    base.update(overrides)
    return base


def test_capability_mapping_old_delegate_and_new_tool():
    old_product = {"kind": "delegate", "agent": "产品知识库智能体", "detail": "检索资料"}
    old_order = {"kind": "delegate", "agent": "订单服务智能体", "detail": "处理您的订单"}
    new_product = {"kind": "tool", "agent": "买小购", "detail": "检索产品资料"}
    new_order = {"kind": "tool", "agent": "买小购", "detail": "查询订单"}
    new_form = {"kind": "tool", "agent": "买小购", "detail": "收集新地址"}
    node_event = {"kind": "node", "agent": "产品知识库智能体", "detail": "五路召回"}

    assert ab.capability_for_trace(old_product) == "product_kb"
    assert ab.capability_for_trace(old_order) == "order"
    assert ab.capability_for_trace(new_product) == "product_kb"
    assert ab.capability_for_trace(new_order) == "order"
    assert ab.capability_for_trace(new_form) == "form"
    assert ab.capability_for_trace(node_event) is None


def test_capabilities_deduplicate_in_order():
    trace = [
        {"kind": "tool", "detail": "查询订单"},
        {"kind": "tool", "detail": "查询收货地址"},
        {"kind": "tool", "detail": "收集新地址"},
        {"kind": "tool", "detail": "查询订单"},
    ]
    assert ab.capabilities_from_trace(trace) == ["order", "form"]


def test_all_current_trace_labels_are_mapped():
    """工具标签改了但 A/B 映射没跟上，准确率会静默变成 0；这里提前拦住。"""
    from app.agent.runtime.trace_labels import TRACE_TOOL_LABELS

    unmapped = [
        label for label in TRACE_TOOL_LABELS.values()
        if label != "处理请求" and label not in ab._TOOL_DETAIL_CAPABILITIES
    ]
    assert not unmapped, f"这些 trace 标签没有能力映射：{unmapped}"


def test_tool_selection_requires_expected_and_forbids():
    assert ab.tool_selection_ok(["product_kb"], ["product_kb"], [])
    assert not ab.tool_selection_ok(["guide"], ["product_kb"], [])
    assert not ab.tool_selection_ok(["product_kb", "order"], ["product_kb"], ["order"])
    assert ab.tool_selection_ok(["policy", "tone"], ["policy"], ["order"])


def test_percentile_linear_interpolation():
    assert ab.percentile([], 0.5) is None
    assert ab.percentile([7], 0.95) == 7
    assert ab.percentile([1, 2, 3, 4], 0.5) == 2.5
    # rank = (4-1)*0.95 = 2.85 → 3 + 0.85*(4-3)
    assert ab.percentile([1, 2, 3, 4], 0.95) == pytest.approx(3.85)


def test_aggregate_counts_errors_and_splits_tiers():
    runs = [
        _run(ttft_ms=100, total_ms=1000, usage={"calls": 1, "total_tokens": 100}),
        _run(ttft_ms=300, total_ms=3000, usage={"calls": 2, "total_tokens": 300},
             tool_ok=False),
        _run(tier="java", ttft_ms=200, total_ms=2000,
             usage={"calls": 3, "total_tokens": 200}),
        _run(outcome="error", error="boom", ttft_ms=None, total_ms=None,
             usage={}, tool_ok=False),
    ]
    summary = ab.aggregate_runs(runs)
    assert summary["runs"] == 4
    assert summary["valid_runs"] == 3
    assert summary["errors"] == 1
    assert summary["ttft_p50_ms"] == 200
    assert summary["ttft_p95_ms"] == pytest.approx(290)
    assert summary["tokens_mean"] == 200
    assert summary["tool_accuracy"] == pytest.approx(2 / 3)
    assert summary["tool_accuracy_core"] == pytest.approx(1 / 2)
    assert summary["tool_accuracy_java"] == 1.0


def test_aggregate_excludes_degraded_by_default():
    runs = [
        _run(tier="java", degraded=True, ttft_ms=5, total_ms=5),
        _run(tier="java", degraded=False, ttft_ms=100, total_ms=100),
    ]
    default = ab.aggregate_runs(runs)
    included = ab.aggregate_runs(runs, include_degraded=True)
    assert default["valid_runs"] == 1
    assert default["ttft_p50_ms"] == 100
    assert included["valid_runs"] == 2
    assert included["ttft_p50_ms"] == pytest.approx(52.5)


def test_load_cases_defaults_tier_and_validates(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": [
        {"id": "a", "question": "q", "expected": ["product_kb"]},
        {"id": "b", "question": "q2", "expected": ["order"]},
    ]}, ensure_ascii=False), encoding="utf-8")
    cases = ab.load_cases(path)
    assert [case.tier for case in cases] == ["core", "java"]
    assert cases[1].needs_java is True

    path.write_text(json.dumps({"cases": [
        {"id": "a", "question": "q", "expected": ["unknown"]},
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="未知能力"):
        ab.load_cases(path)

    path.write_text(json.dumps({"cases": [
        {"id": "a", "question": "q", "expected": []},
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected 不能为空"):
        ab.load_cases(path)

    path.write_text(json.dumps({"cases": [
        {"id": "a", "question": "q", "expected": ["product_kb"]},
        {"id": "a", "question": "q2", "expected": ["product_kb"]},
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        ab.load_cases(path)


def test_compare_results_and_markdown():
    old = {
        "schema_version": ab.SCHEMA_VERSION,
        "label": "old",
        "target": "127.0.0.1:8103",
        "git_ref": "oldref",
        "dataset_sha256": "aaa",
        "runs": [_run(case_id="kb", ttft_ms=400, total_ms=4000, tool_ok=True)],
    }
    new = {
        "schema_version": ab.SCHEMA_VERSION,
        "label": "new",
        "target": "127.0.0.1:8104",
        "git_ref": "newref",
        "dataset_sha256": "bbb",
        "runs": [_run(case_id="kb", ttft_ms=200, total_ms=2000, tool_ok=False)],
    }
    comparison = ab.compare_results(old, new)
    assert comparison["dataset_same"] is False
    assert comparison["old"]["summary"]["ttft_p50_ms"] == 400
    assert comparison["new"]["summary"]["ttft_p50_ms"] == 200

    markdown = ab.render_markdown(comparison)
    assert "TTFT p50" in markdown
    assert "数据集 SHA256 不一致" in markdown
    assert "| kb | core |" in markdown
    assert "1/1" in markdown
    assert "0/1" in markdown


def test_resolve_result_path_supports_glob(tmp_path):
    older = tmp_path / "ab-old-1.json"
    newer = tmp_path / "ab-old-2.json"
    older.write_text("{}", encoding="utf-8")
    newer.write_text("{}", encoding="utf-8")
    # 让 newer 的 mtime 明确更大，避免文件系统时间精度导致不稳定
    import os
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))
    assert ab.resolve_result_path(str(tmp_path / "ab-old-*.json")) == newer
    with pytest.raises(ValueError, match="没有匹配"):
        ab.resolve_result_path(str(tmp_path / "nope-*.json"))


class _FakeStub:
    """按脚本预置的 Event 列表回放，用来测 converse_once 的事件收口。"""

    def __init__(self, events):
        self._events = events

    def Converse(self, request, metadata=None, timeout=None):
        return iter(self._events)


def test_converse_once_collects_events_and_metrics():
    events = [
        ab.agent_pb2.Event(start=ab.agent_pb2.SessionStart(session_id="s1", run_id="r1")),
        ab.agent_pb2.Event(trace=ab.agent_pb2.Trace(
            kind="tool", agent="买小购", detail="检索产品资料")),
        ab.agent_pb2.Event(delta=ab.agent_pb2.Delta(delta="你")),
        ab.agent_pb2.Event(usage=ab.agent_pb2.Usage(
            calls=2, failed=0, total_tokens=120, cost=0.001, elapsed_ms=900)),
        ab.agent_pb2.Event(final=ab.agent_pb2.FinalEvent(answer="你好")),
    ]
    result = ab.converse_once(
        _FakeStub(events), question="q", session_id="s0",
        metadata=[("x-user-id", "u")], timeout=10, stream=True,
        enable_web_search=False)

    assert result["session_id"] == "s1"
    assert result["outcome"] == "answered"
    assert result["answer"] == "你好"
    assert result["ttft_ms"] is not None
    assert result["total_ms"] is not None
    assert result["first_trace_ms"] is not None
    assert result["usage"]["total_tokens"] == 120
    assert result["trace"][0]["detail"] == "检索产品资料"
    assert ab.capabilities_from_trace(result["trace"]) == ["product_kb"]


def test_converse_once_error_event():
    events = [
        ab.agent_pb2.Event(start=ab.agent_pb2.SessionStart(session_id="s1", run_id="r1")),
        ab.agent_pb2.Event(error=ab.agent_pb2.ErrorEvent(message="boom")),
    ]
    result = ab.converse_once(
        _FakeStub(events), question="q", session_id="s0",
        metadata=[], timeout=10, stream=True, enable_web_search=False)
    assert result["outcome"] == "error"
    assert result["error"] == "boom"


def test_run_case_preload_shares_session():
    requests = []

    class _RecordingStub:
        def Converse(self, request, metadata=None, timeout=None):
            requests.append((request.session_id, request.message, request.stream))
            return iter([
                ab.agent_pb2.Event(start=ab.agent_pb2.SessionStart(
                    session_id=request.session_id, run_id="r")),
                ab.agent_pb2.Event(final=ab.agent_pb2.FinalEvent(answer="ok")),
            ])

    case = ab.ABCase(
        id="multi", question="那它怎么清洁？", expected=["product_kb"],
        preload=["烫金机怎么装膜？"], tier="core")
    result = ab.run_case(
        _RecordingStub(), case, repeat=1, api_key="k", user_id="u",
        issuer=None, ticket_override=None, timeout=10, enable_web_search=False)

    assert result.outcome == "answered"
    assert len(requests) == 2
    assert requests[0][0] == requests[1][0]
    assert requests[0][2] is False
    assert requests[1][2] is True
    assert requests[0][1] == "烫金机怎么装膜？"
    assert requests[1][1] == "那它怎么清洁？"
