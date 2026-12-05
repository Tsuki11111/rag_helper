"""导购应用服务：用例编排，不直接依赖 Java/embedding 实现。"""
from app.agent.capabilities.product_guide.application.formatter import ProductTextFormatter
from app.agent.capabilities.product_guide.application.semantic_search_service import (
    SemanticSearchService,
)
from app.agent.capabilities.product_guide.domain.models import ProductQuery, SortMode
from app.agent.capabilities.product_guide.domain.ports import (
    CardSink,
    CatalogGateway,
)
from app.agent.capabilities.product_guide.infrastructure.catalog_gateway import CatalogError
from app.conf.product_guide_config import product_guide_config


class ProductGuideService:
    def __init__(self, catalog: CatalogGateway, semantic: SemanticSearchService,
                 formatter: ProductTextFormatter, card_sink: CardSink):
        self._catalog = catalog
        self._semantic = semantic
        self._formatter = formatter
        self._card_sink = card_sink

    def search(self, keyword: str = "", category_id: int | None = None,
               price_min: float | None = None, price_max: float | None = None,
               sort: str = "recommend",
               limit: int = product_guide_config.default_limit) -> str:
        safe_limit = _limit(limit)
        query = ProductQuery(
            keyword=(keyword or "").strip(),
            category_id=_int_or_none(category_id),
            price_min=_float_or_none(price_min),
            price_max=_float_or_none(price_max),
            sort=_sort(sort),
            limit=safe_limit,
        )
        try:
            products = self._catalog.search(query)
        except CatalogError as e:
            return str(e)

        source = "关键词"
        if len(products) < 2 and query.keyword:
            semantic = self._semantic.search(query.keyword, safe_limit)
            if semantic:
                products = _merge(products, semantic)
                source = "关键词 + 语义"

        products = products[:safe_limit]
        if not products:
            return ("没有找到符合条件的在售商品。可以换个说法，或告诉我预算/用途/品类，"
                    "我再用语义检索找找。")
        self._card_sink.add(ProductTextFormatter.cards(products))
        return self._formatter.format(products, source)

    def semantic_search(self, query: str,
                        limit: int = product_guide_config.default_limit) -> str:
        q = (query or "").strip()
        if not q:
            return "请提供要搜索的自然语言描述，例如「能打游戏的笔记本」。"
        safe_limit = _limit(limit)
        products = [p for p in self._semantic.search(q, safe_limit) if isinstance(p, dict)]
        if not products:
            return "语义检索没有找到相关商品；可以换个说法，或直接告诉我预算和用途。"
        self._card_sink.add(ProductTextFormatter.cards(products))
        return self._formatter.format(products, "语义检索")

    def list_categories(self) -> str:
        try:
            nodes = self._catalog.categories()
        except CatalogError as e:
            return str(e)
        if not nodes:
            return "当前没有可用分类。"
        return self._formatter.format_categories(nodes)


def _limit(value) -> int:
    try:
        return max(1, min(int(value or product_guide_config.default_limit),
                          product_guide_config.max_limit))
    except (TypeError, ValueError):
        return product_guide_config.default_limit


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sort(value) -> SortMode:
    try:
        return SortMode(str(value or "recommend"))
    except ValueError:
        return SortMode.RECOMMEND


def _merge(primary: list[dict], secondary: list[dict]) -> list[dict]:
    out, seen = [], set()
    for product in list(primary) + list(secondary):
        product_id = str(product.get("productId") or "")
        if not product_id or product_id in seen:
            continue
        seen.add(product_id)
        out.append(product)
    return out




class _Embed:
    def embed(self, texts, text_type="document"):
        return [[1.0, 0.0] for _ in texts]
