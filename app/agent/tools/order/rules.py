"""订单动作规则：批量上限与各动作允许的订单状态。"""

BATCH_LIMIT = 10

# 申请退款/售后：订单还没进售后流程时才能发起
REFUNDABLE_STATUSES = {"PAID", "SHIPPED", "COMPLETED"}
# 催发货：只有待发货可催
URGE_SHIPPABLE_STATUSES = {"PAID"}
# 催退款：退款/售后进行中都可催（REFUNDING 旧整单退款、AFTER_SALE 售后中，D59）
URGE_REFUNDABLE_STATUSES = {"REFUNDING", "AFTER_SALE"}
