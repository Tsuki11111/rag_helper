"""商品卡片通道；工具只负责把卡片交给主 agent 收尾。"""
from app.agent.context.collectors import add_product_cards


class ContextVarCardSink:
    def add(self, cards: list[dict]) -> None:
        add_product_cards(cards)
