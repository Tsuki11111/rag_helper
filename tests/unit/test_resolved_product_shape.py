"""产品解析结果的键集契约：三个构造器同一套键，死键不再出现。"""
from app.agent.subagents.product_kb.application.nodes.node_item_name_confirm import (
    _align_result_from_resolved,
)
from app.agent.subagents.product_kb.application.product_resolver import (
    ProductEntry, ProductResolver, ResolvedProduct, empty_result,
)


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
