"""app.agent.capabilities.product_guide.application.semantic_search_service 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_guide.application.semantic_search_service as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_product_semantic_index() -> list:
    """语义索引：向量排序、缓存复用、embedding 失败降级。"""
    products = [
        {"productId": 1, "name": "游戏本", "subtitle": "高性能独显",
         "description": "适合打游戏", "skus": [], "categoryName": "电脑"},
        {"productId": 2, "name": "办公本", "subtitle": "轻薄长续航",
         "description": "适合办公", "skus": [], "categoryName": "电脑"},
    ]

    class _Catalog:
        def __init__(self):
            self.calls = 0

        def all_products(self):
            self.calls += 1
            return [dict(p) for p in products]

        def search(self, query):
            return []

        def categories(self):
            return []

    class _Embed:
        def __init__(self):
            self.calls = 0

        def embed(self, texts, text_type="document"):
            self.calls += 1
            if len(texts) == 2:
                return [[1.0, 0.0], [0.0, 1.0]]
            return [[1.0, 0.0]]

    problems = []
    catalog, embed = _Catalog(), _Embed()
    service = SemanticSearchService(catalog, embed)
    top = service.search("想打游戏", limit=1)
    if not top or top[0].get("productId") != 1:
        problems.append(f"语义排序不对：{top!r}")
    service.search("再来一次", limit=1)
    if catalog.calls != 1:
        problems.append(f"索引没有复用缓存，商品接口被调了 {catalog.calls} 次")

    class _Boom:
        def embed(self, texts, text_type="document"):
            raise RuntimeError("embedding down")

    service = SemanticSearchService(_Catalog(), _Boom())
    if service.search("游戏", limit=1):
        problems.append("embedding 失败时没有降级为空列表")
    return problems


PURE_CHECKS = [
    ("_check_product_semantic_index", _check_product_semantic_index),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_semantic_search_pure(name, fn, assert_passed):
    assert_passed(fn)
