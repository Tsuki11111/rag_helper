"""售后查询（D60）：售后单号 / 订单号查询与订单商品关键词。"""
from app.agent.tools.order.after_sale_query_service import AfterSaleQueryService
from app.agent.tools.order.order_query_service import OrderQueryService


def test_query_after_sales_passes_filters_and_formats():
    calls = []

    def fake_call(path, payload=None, **kwargs):
        calls.append((path, payload, kwargs))
        return [{
            "afterSaleNo": "AS20261206171555617540",
            "status": "PENDING_REVIEW",
            "statusLabel": "待审核",
            "type": "REFUND_ONLY",
            "typeLabel": "仅退款",
            "applyAmount": "1099.00",
            "refundAmount": "",
            "orderNo": "20261205232512600599",
            "merchantName": "平台自营",
            "createdAt": "2026-12-06 17:15:55",
            "reviewedAt": "",
            "refundedAt": "",
            "rejectReason": "",
            "returnTrackingNo": "",
            "items": [{"productName": "联想海豚系列打印机", "specText": "",
                       "quantity": 1, "refundAmount": "1099.00"}],
        }], None

    text = AfterSaleQueryService(call_fn=fake_call).query_after_sales(
        after_sale_no=" AS20261206171555617540 ", limit=3)

    assert calls[0][0] == "/internal/agent/after-sales/query"
    assert calls[0][1]["afterSaleNo"] == "AS20261206171555617540"
    assert calls[0][1]["limit"] == 3
    assert calls[0][2]["read_only"] is True
    assert "待审核" in text
    assert "联想海豚系列打印机" in text
    assert "¥1099.00" in text


def test_query_after_sales_empty_result_is_readable():
    service = AfterSaleQueryService(call_fn=lambda *args, **kwargs: ([], None))
    assert "没有查到" in service.query_after_sales(order_no="X")


def test_query_orders_passes_keyword_to_java():
    calls = []

    def fake_call(path, payload=None, **kwargs):
        calls.append((path, payload, kwargs))
        return [], None

    OrderQueryService(call_fn=fake_call).query_orders(keyword="打印机", limit=5)

    assert calls[0][0] == "/internal/agent/orders/query"
    assert calls[0][1]["keyword"] == "打印机"
