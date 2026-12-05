"""产品解析结果的键集契约：三个构造器同一套键，死键不再出现。"""
import app.agent.capabilities.product_kb.application.nodes.node_item_name_confirm as confirm_node
from app.agent.capabilities.product_kb.application.nodes.node_item_name_confirm import (
    _align_result_from_resolved,
)
from app.agent.capabilities.product_kb.application.product_resolver import (
    ProductEntry, ProductResolver, ResolvedProduct, empty_result,
)
from app.agent.capabilities.product_kb.domain.outcome import SERVICE_UNAVAILABLE_ANSWER


def _resolver() -> ProductResolver:
    entry = ProductEntry(
        "Brother HAK 180 烫金机", "hak180使用说明书",
        aliases=("HAK 180",), models=("hak180",),
        variants=("全幅", "半幅"), category="烫金机")
    return ProductResolver([entry])


def test_three_constructors_share_key_set():
    resolver = _resolver()
    entry = resolver.entries[0]
    results = [
        empty_result(),
        resolver._confirmed(entry, "alias"),
        resolver._candidates([(1.0, entry, "bm25")]),
    ]
    for result in results:
        assert set(result) == set(ResolvedProduct.__required_keys__)
        assert len(result) == 10


def test_dead_result_keys_removed():
    resolver = _resolver()
    entry = resolver.entries[0]
    results = [
        empty_result(),
        resolver._confirmed(entry, "alias"),
        resolver._candidates([(1.0, entry, "bm25")]),
    ]
    for result in results:
        assert "product_ids" not in result
        assert "model_names" not in result


def test_constructor_values_pass_through():
    resolver = _resolver()
    entry = resolver.entries[0]
    confirmed = resolver._confirmed(entry, "part", "", list(entry.variants))
    assert confirmed["status"] == "confirmed"
    assert confirmed["item_names"] == ["Brother HAK 180 烫金机"]
    assert confirmed["manual_id"] == "hak180使用说明书"
    assert confirmed["provenance"] == "part"
    assert confirmed["variant_options"] == ["全幅", "半幅"]
    assert confirmed["needs_variant"] is True   # 有规格可选、尚未选定

    candidates = resolver._candidates([(0.8, entry, "bm25")])
    assert candidates["status"] == "candidates"
    assert candidates["item_names"] == []
    assert candidates["candidates"] == [{
        "item_name": "Brother HAK 180 烫金机",
        "file_title": "hak180使用说明书",
        "score": 0.8, "near": False, "provenance": "bm25",
    }]


def test_unavailable_status_ends_turn_with_service_answer(monkeypatch):
    """产品目录不可用 → resolver 给 unavailable，节点必须给服务故障话术，不能当查无产品。"""
    monkeypatch.setattr(confirm_node, "step_3_rewrite_query",
                        lambda question, history: {"rewritten_query": question})
    monkeypatch.setattr(confirm_node, "resolve_product",
                        lambda query, context="": empty_result("unavailable"))
    monkeypatch.setattr(confirm_node, "add_running_task", lambda *a, **k: None)
    monkeypatch.setattr(confirm_node, "add_done_task", lambda *a, **k: None)
    out = confirm_node.node_item_name_confirm({
        "session_id": "selftest_unavailable",
        "original_query": "烫金机怎么装",
        "is_stream": False,
    })
    assert out["answer"] == SERVICE_UNAVAILABLE_ANSWER
    assert out["item_names"] == []


def test_align_result_from_resolved_maps_item_names():
    align = _align_result_from_resolved({
        "status": "confirmed",
        "item_names": ["Brother HAK 180 烫金机"],
        "manual_id": "hak180使用说明书",
        "target_model": "HAK180",
        "candidates": [], "near": [],
        "variant_options": ["全幅", "半幅"],
        "needs_variant": True,
    })
    assert align["confirmed_item_names"] == ["Brother HAK 180 烫金机"]
    assert align["corrections"] == {}
    assert align["manual_id"] == "hak180使用说明书"
    assert align["target_model"] == "HAK180"
    assert align["needs_variant"] is True


def test_align_result_from_resolved_defaults():
    align = _align_result_from_resolved({})
    assert align["status"] == "none"
    assert align["confirmed_item_names"] == []
    assert align["manual_id"] == "" and align["target_model"] == ""
    assert align["variant_options"] == []
    assert align["needs_variant"] is False
