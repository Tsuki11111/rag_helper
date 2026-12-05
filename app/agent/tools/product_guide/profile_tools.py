"""用户画像工具：把 Java 聚合出的购买/浏览偏好翻译成导购可用的中文摘要。

数据源是 Java 内部接口（只读）：
`GET /internal/agent/profile`，只返回当前票据用户的聚合事实，
不返回订单号、地址或聊天原文。本工具不做任何金额推算。

画像只用于导购筛选与排序；回复用户时不要直接报出累计消费/订单明细。
"""
from langchain_core.tools import tool

from app.clients.its_mygo_client import call

def _names(items, limit: int = 3) -> str:
    names = []
    for item in items or []:
        if isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
        if len(names) >= limit:
            break
    return "、".join(names)

def _price_band(band) -> str:
    if not isinstance(band, dict):
        return ""
    low, high = band.get("min"), band.get("max")
    if low is None or high is None:
        return ""
    return f"¥{low}~¥{high}"

@tool("get_user_profile")
def get_user_profile() -> str:
    """查询当前登录用户的消费/浏览画像，用于导购推荐。

    :return: 给模型看的画像摘要；没有记录/接口异常时返回可读提示
    """
    data, error = call("/internal/agent/profile", method="GET", read_only=True)
    if error:
        return error
    if not isinstance(data, dict):
        return "暂时没拿到用户画像，先按用户这次说的预算和用途推荐。"

    if data.get("coldStart"):
        return "用户还没有足够的购买/浏览记录（冷启动），先问清预算和用途再推荐，不要臆测偏好。"

    lines = []
    order_count = int(data.get("orderCount") or 0)
    if order_count > 0:
        lines.append(f"用户有 {order_count} 笔已支付订单。")
    categories = _names(data.get("topCategories"))
    if categories:
        lines.append(f"常买品类：{categories}。")
    brands = _names(data.get("topBrands"))
    if brands:
        lines.append(f"常买品牌：{brands}。")
    band = _price_band(data.get("priceBand"))
    if band:
        lines.append(f"常买价格带：{band}（优先在这个带内挑，不要硬拒绝更便宜或略贵的）。")
    views = _names(data.get("recentViews"))
    if views:
        lines.append(f"近期浏览品类：{views}。")
    favorites = _names(data.get("favoriteCategories"))
    if favorites:
        lines.append(f"收藏品类：{favorites}。")
    if data.get("avgRating") is not None:
        lines.append(f"历史评价均分：{data['avgRating']}。")
    lines.append("推荐时优先匹配以上品类/品牌/价格带；对用户不要直接复述累计消费金额或订单明细。")
    return "\n".join(lines)
