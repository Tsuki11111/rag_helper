"""表单工具：下发退款原因 / 改地址表单（**只下发表单，不直接办理**）。

工具只负责构造表单并放进本轮收集器（`app/agent/context/collectors.py`）；
回传处理（校验 form_id、直接调工具）在 `app/agent/runtime/forms.py`。
"""
import time
import uuid
from typing import Any, Dict, List

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.agent.context.collectors import add_form

# 表单有效期（秒）：与 review 稿一致，前端/服务端共用这个默认值
FORM_TTL_SECONDS = 600


def build_form(form_type: str, title: str, fields: List[Dict[str, Any]],
               meta: Dict[str, Any] = None, description: str = "",
               submit_label: str = "提交", ttl: int = FORM_TTL_SECONDS) -> Dict[str, Any]:
    """构造一张表单（字段/选项结构按 proto FormRequest 的 JSON 形状）。"""
    now = int(time.time())
    return {
        "form_id": "form_" + uuid.uuid4().hex[:16],
        "form_type": form_type,
        "title": title,
        "description": description,
        "fields": fields,
        "submit_label": submit_label,
        "expires_in_seconds": int(ttl),
        "meta": {str(k): str(v) for k, v in (meta or {}).items()},
        # created_at 只在服务端用：过期判断；前端可以忽略
        "created_at": now,
    }


class _RefundFormArgs(BaseModel):
    order_no: str = Field(..., description="要申请退款的订单号（来自 query_orders 的真实订单）")


class _AddressFormArgs(BaseModel):
    address_id: int = Field(..., description="要修改的收货地址 id（来自 list_addresses 的真实地址）")


@tool("request_refund_reason_form", args_schema=_RefundFormArgs)
def request_refund_reason_form(order_no: str) -> str:
    """给用户下发「退款原因」表单（**只下发表单，不办理退款**）。

    用户要申请退款、但还没说原因时调用：先把订单号带上，用户选完后系统会
    直接生成退款草稿（不再让用户手打原因）。一轮只问这一件事，下发后不要继续办理。

    **选项由平台补全**（评审结论 §9）：本仓库不硬编码退款原因字典，下发时 options 为空，
    Java 在 SSE 转发时用售后原因接口（`AfterSaleService.reasons()`）填入。

    :param order_no: 要申请退款的订单号（来自 query_orders 的真实订单）
    """
    no = (order_no or "").strip()
    if not no:
        return "请先确认要退款的订单号，再下发退款原因表单。"
    form = build_form(
        form_type="refund_reason",
        title="选择退款原因",
        description="选一个最符合的原因，提交后会为您生成退款申请草稿（还需您在确认卡片上确认）。",
        fields=[{
            "name": "reason", "label": "退款原因", "type": "select", "required": True,
            "placeholder": "请选择退款原因", "options": [],
        }],
        meta={"orderNo": no},
        submit_label="提交退款原因",
    )
    add_form(form)
    return (f"已下发退款原因表单（订单 {no}）。请让用户在下方表单里选择原因并提交；"
            f"提交后会直接生成退款草稿，**现在还没有申请退款**。")


@tool("request_address_edit_form", args_schema=_AddressFormArgs)
def request_address_edit_form(address_id: int) -> str:
    """给用户下发「修改收货地址」表单（**只下发表单，不直接改地址**）。

    用户要改收货地址时调用：先确认是哪条地址（可先让 order-service 用 list_addresses
    列出，用户选定后把 id 传进来）。用户提交后系统会直接更新该地址。

    :param address_id: 要修改的收货地址 id（来自 list_addresses 的真实地址）
    """
    try:
        aid = int(address_id)
    except (TypeError, ValueError):
        return "收货地址 id 不正确，请先让用户确认要改哪条地址。"
    form = build_form(
        form_type="address_edit",
        title="修改收货地址",
        description="核对并修改后提交，提交后会直接更新这条收货地址。",
        fields=[
            {"name": "receiver", "label": "收货人", "type": "text", "required": True},
            {"name": "phone", "label": "手机号", "type": "text", "required": True},
            {"name": "province", "label": "省份", "type": "text", "required": True},
            {"name": "city", "label": "城市", "type": "text", "required": True},
            {"name": "district", "label": "区县", "type": "text", "required": True},
            {"name": "detail", "label": "详细地址", "type": "text", "required": True},
        ],
        meta={"addressId": aid},
        submit_label="保存地址",
    )
    add_form(form)
    return (f"已下发收货地址表单（地址 id={aid}）。请让用户修改后提交；"
            f"提交后会直接更新这条地址，**现在还没有改**。")
