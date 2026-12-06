"""售后查询应用服务：按售后单号 / 订单号查当前用户自己的售后单（D60）。

数据来源：Java 单体 `POST /internal/agent/after-sales/query`，凭本轮 Converse 的
短期票据鉴权。工具签名里没有 userId，模型无法指定查别人。
"""
from app.agent.tools.order.interface import OrderGateway
from app.clients.its_mygo_client import call


class AfterSaleQueryService:
    def __init__(self, call_fn: OrderGateway | None = None):
        self._call = call_fn or call

    def query_after_sales(self, after_sale_no: str = "", order_no: str = "",
                          status: str = "", limit: int = 5) -> str:
        """查询当前登录用户自己的售后单状态、商品与进度时间。"""
        safe_after_sale_no = str(after_sale_no or "").strip()
        safe_order_no = str(order_no or "").strip()
        safe_status = str(status or "").strip()
        try:
            safe_limit = int(limit or 5)
        except (TypeError, ValueError):
            safe_limit = 5
        payload = {
            "afterSaleNo": safe_after_sale_no,
            "orderNo": safe_order_no,
            "status": safe_status,
            "limit": safe_limit,
        }
        data, error = self._call("/internal/agent/after-sales/query", payload, read_only=True)
        if error:
            return error
        rows = data or []
        if not rows:
            return "没有查到符合条件的售后单。"
        return self._format_after_sales(rows)

    @staticmethod
    def _format_after_sales(rows: list) -> str:
        lines = [f"共查到 {len(rows)} 条售后单："]
        for idx, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                continue
            line = (
                f"{idx}. 售后单 {row.get('afterSaleNo') or '未知'}，"
                f"{row.get('statusLabel') or row.get('status') or '未知状态'}，"
                f"{row.get('typeLabel') or row.get('type') or '未知类型'}，"
                f"申请金额 ¥{row.get('applyAmount') or '未知'}，"
                f"订单号 {row.get('orderNo') or '未知'}，"
                f"店铺：{row.get('merchantName') or '未知店铺'}，"
                f"申请时间 {row.get('createdAt') or '未知'}"
            )
            line += f"\n   商品：{AfterSaleQueryService._format_items(row.get('items'))}"
            # 进度时间只把已有的挂上去，没有的字段不出现
            if row.get("refundAmount"):
                line += f"；已退 ¥{row.get('refundAmount')}"
            if row.get("reviewedAt"):
                line += f"；审核时间 {row.get('reviewedAt')}"
            if row.get("refundedAt"):
                line += f"；退款完成 {row.get('refundedAt')}"
            if row.get("returnTrackingNo"):
                line += f"；退货单号 {row.get('returnTrackingNo')}"
            if row.get("rejectReason"):
                line += f"；驳回原因 {row.get('rejectReason')}"
            lines.append(line)
        return "\n".join(lines)

    @staticmethod
    def _format_items(items) -> str:
        # 售后明细是「退哪些商品、各几件」，可能为空（异常数据兜底）
        parts = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            text = item.get("productName") or "未知商品"
            spec = item.get("specText") or ""
            if spec:
                text += f"（{spec}）"
            text += f" ×{item.get('quantity') or 0}"
            parts.append(text)
        return "；".join(parts) or "无明细"
