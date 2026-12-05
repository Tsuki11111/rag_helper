"""消费报告工具：把平台侧聚合的「个人消费报告」翻译成用户能听懂的摘要。

数据源是 Java 内部接口（只读）：
`GET /internal/agent/reports/consumption?period=month|year&date=YYYY-MM|YYYY`
返回个人维度的金额/订单数/品类/店铺/商品排行；本工具只做中文排版，
**不做任何金额推算**（所有数字必须来自接口返回）。

用于客服对话里的「我今年花了多少钱 / 帮我看看这个月消费」这类问题。
"""
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.clients.its_mygo_client import call

_PERIOD_LABEL = {"month": "本月", "year": "本年"}


class _ReportArgs(BaseModel):
    period: str = Field("month", description="month（按月，默认）/ year（按年）")
    date: str = Field("", description="指定月份 YYYY-MM 或年份 YYYY；不传则取最近一个月/年")


@tool("get_consumption_report", args_schema=_ReportArgs)
def get_consumption_report(period: str = "month", date: str = "") -> str:
    """查询当前登录用户的个人消费报告（金额、订单数、品类/店铺/商品排行）。

    :param period: month（按月，默认）/ year（按年）
    :param date: 指定月份 `YYYY-MM` 或年份 `YYYY`；不传则取最近一个月/年
    :return: 给用户看的消费摘要；出错时返回可读提示
    """
    clean_period = (period or "month").strip().lower()
    if clean_period not in ("month", "year"):
        clean_period = "month"
    params = {"period": clean_period}
    clean_date = (date or "").strip()
    if clean_date:
        params["date"] = clean_date
    # 只读调用：允许超时/5xx 有限重试（见 its_mygo_client 的失败三分）
    data, error = call("/internal/agent/reports/consumption", method="GET",
                       read_only=True, params=params)
    if error:
        return error
    if not isinstance(data, dict):
        return "暂时没拿到消费报告，请稍后再试。"

    label = data.get("label") or _PERIOD_LABEL.get(clean_period, "本期")
    order_count = int(data.get("orderCount") or 0)
    if order_count <= 0:
        return f"{label}还没有已支付的订单，暂无消费报告。"

    lines = [
        f"{label}消费报告：共 {order_count} 笔订单，"
        f"实付 ¥{data.get('paidAmount') or '0.00'}，"
        f"退款 ¥{data.get('refundedAmount') or '0.00'}，"
        f"净支出 ¥{data.get('netAmount') or '0.00'}。",
    ]
    if data.get("discountAmount") and str(data["discountAmount"]) not in ("0.00", "0"):
        lines.append(f"优惠共省 ¥{data['discountAmount']}；单笔均价 ¥{data.get('avgOrderAmount') or '—'}。")

    categories = [c for c in (data.get("categories") or []) if isinstance(c, dict)][:3]
    if categories:
        text = "、".join(f"{c.get('name') or '其他'} ¥{c.get('amount')}" for c in categories)
        lines.append(f"花得最多的品类：{text}。")

    merchants = [m for m in (data.get("merchants") or []) if isinstance(m, dict)][:3]
    if merchants:
        text = "、".join(f"{m.get('name') or '店铺'} ¥{m.get('amount')}" for m in merchants)
        lines.append(f"常买的店铺：{text}。")

    products = [p for p in (data.get("topProducts") or []) if isinstance(p, dict)][:3]
    if products:
        text = "、".join(f"{p.get('name') or '商品'}（{p.get('count') or 0} 件）" for p in products)
        lines.append(f"买得最多的商品：{text}。")

    monthly = [m for m in (data.get("monthly") or []) if isinstance(m, dict)]
    if clean_period == "year" and monthly:
        peak = max(monthly, key=lambda m: float(m.get("amount") or 0))
        lines.append(f"全年 {len(monthly)} 个月有消费，最高是 {peak.get('month')}"
                     f"（¥{peak.get('amount')}）。")
    return "\n".join(lines)
