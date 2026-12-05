"""app.agent.capabilities.product_guide.application.product_guide_service 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_guide.application.product_guide_service as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_product_guide_tools() -> list:
    """导购服务：格式化、语义回退、分类树、错误可读、商品卡片入桶。"""
    class _Catalog:
        def __init__(self, products=None, error=None):
            self.products = products or []
            self.error = error

        def search(self, query):
            if self.error:
                raise CatalogError(self.error)
            return [dict(p) for p in self.products]

        def all_products(self):
            return [dict(p) for p in self.products]

        def categories(self):
            return [{"id": 1, "name": "电脑",
                     "children": [{"id": 2, "name": "笔记本", "children": []}]}]

    class _Semantic:
        def __init__(self, products=None):
            self.products = products or []

        def search(self, query, limit=5):
            return [dict(p) for p in self.products]

    class _Sink:
        def __init__(self):
            self.cards = []

        def add(self, cards):
            self.cards.extend(cards)

    product = {
        "productId": 1, "name": "游戏本", "subtitle": "高性能独显",
        "description": "适合打游戏和视频剪辑，16G 内存。", "mainImage": "img",
        "price": "6999.00", "totalStock": 3, "sales": 12, "rating": "4.8",
        "reviewCount": 5, "merchantName": "数码店", "categoryName": "电脑",
        "skus": [{"skuId": 11, "specText": "颜色:黑", "price": "6999.00", "stock": 3}],
    }
    problems = []
    sink = _Sink()
    service = ProductGuideService(
        _Catalog([product]), SemanticSearchService(_Catalog([product]), _Embed()),
        ProductTextFormatter(), sink)
    text = service.search("游戏本", limit=3)
    for expected in ("游戏本", "卖点：高性能独显", "简介：适合打游戏和视频剪辑",
                     "skuId=11", "6999.00", "库存 3", "销量 12", "评分 4.8",
                     "数码店", "/product/1", "2~3 句话介绍"):
        if expected not in text:
            problems.append(f"关键词结果缺少 {expected!r}")
    if len(sink.cards) != 1 or sink.cards[0].get("productId") != "1":
        problems.append(f"商品卡片未入桶：{sink.cards!r}")

    sink.cards.clear()
    service = ProductGuideService(
        _Catalog([]), SemanticSearchService(_Catalog([product]), _Embed()),
        ProductTextFormatter(), sink)
    text = service.search("能打游戏的本子", limit=3)
    if "语义" not in text or "游戏本" not in text:
        problems.append(f"语义回退没有生效：{text!r}")
    if not sink.cards:
        problems.append("语义结果的商品卡片未入桶")

    text = service.list_categories()
    for expected in ("电脑（id=1）", "笔记本（id=2）"):
        if expected not in text:
            problems.append(f"分类树缺少 {expected!r}")

    broken = ProductGuideService(
        _Catalog(error="平台服务暂时不可用"), SemanticSearchService(_Catalog([]), _Embed()),
        ProductTextFormatter(), sink)
    if "暂时不可用" not in broken.search("游戏本"):
        problems.append("错误提示不清晰")
    return problems


PURE_CHECKS = [
    ("_check_product_guide_tools", _check_product_guide_tools),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_product_guide_service_pure(name, fn, assert_passed):
    assert_passed(fn)
