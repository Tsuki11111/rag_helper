"""表单工具：下发退款原因 / 改地址表单（**只下发表单，不直接办理**）。

D48 Phase 5：表单改用 LangGraph `interrupt()` —— 工具在下发处挂起，状态存进
checkpointer；用户提交后由 `Command(resume=...)` 从断点继续，同一个工具接着
执行真正的业务动作（退款草稿 / 改地址）。因此不再需要 Redis 一次性认领，
也不需要按历史回放找表单。

**工具在恢复后会从头重跑**（LangGraph 的中断语义），所以 `form_id` 必须由
`thread_id + tool_call_id` 确定性生成；每次随机的话，用户提交的 id 会对不上。
"""
import hashlib
import time
import uuid
from typing import Any, Dict, List

from langchain.tools import ToolRuntime
from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from app.agent.context import TurnContext
from app.core.logger import logger

# 表单有效期（秒）：与 review 稿一致，前端/服务端共用这个默认值
FORM_TTL_SECONDS = 600


def build_form(form_type: str, title: str, fields: List[Dict[str, Any]],
               meta: Dict[str, Any] = None, description: str = "",
               submit_label: str = "提交", ttl: int = FORM_TTL_SECONDS,
               form_id: str = "") -> Dict[str, Any]:
    """构造一张表单（字段/选项结构按 proto FormRequest 的 JSON 形状）。

    `form_id` 为空时才随机生成；表单工具会传入确定性 id（见 `_form_id`）。
    """
    now = int(time.time())
    return {
        "form_id": form_id or "form_" + uuid.uuid4().hex[:16],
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


def _form_id(runtime: ToolRuntime | None) -> str:
    """由 `thread_id + tool_call_id` 生成稳定 id（恢复时工具重跑也要一致）。"""
    if runtime is None:
        return ""
    config = getattr(runtime, "config", None) or {}
    thread_id = str((config.get("configurable") or {}).get("thread_id") or "")
    tool_call_id = str(getattr(runtime, "tool_call_id", "") or "")
    if not thread_id and not tool_call_id:
        return ""
    seed = f"{thread_id}:{tool_call_id}"
    return "form_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


def _same_form(resume: Any, form_id: str) -> bool:
    """恢复值必须带回同一张表单的 id；对不上按失效处理。"""
    if not isinstance(resume, dict):
        return False
    return str(resume.get("form_id") or "") == form_id


def _resume_values(resume: Dict[str, Any]) -> Dict[str, str]:
    values = resume.get("values")
    if not isinstance(values, dict):
        return {}
    return {str(k): str(v) for k, v in values.items()}


def _handle_refund_form(order_no: str, values: Dict[str, str]) -> str:
    """恢复后真正生成退款草稿（只 prepare，Java 确认后才提交）。"""
    reason = (values.get("reason") or "").strip()
    if not reason:
        return "退款原因还没有选，请重新选一个原因后提交。"
    # 局部导入：避免表单工具与订单工具在模块级互相引用
    from app.agent.tools.order.actions import prepare_refund
    text = prepare_refund.invoke({"order_no": order_no, "reason": reason})
    logger.info(f"[forms] refund_reason 表单已回传：订单={order_no} 原因={reason}")
    return text


def _handle_address_form(address_id: int, values: Dict[str, str]) -> str:
    """恢复后真正更新收货地址（Java 内部接口，立即生效）。"""
    required = ("receiver", "phone", "province", "city", "district", "detail")
    missing = [k for k in required if not (values.get(k) or "").strip()]
    if missing:
        return "地址信息不完整，请把必填项都填上再提交。"
    from app.clients.its_mygo_client import call
    data, error = call("/internal/agent/actions/address", {
        "addressId": address_id,
        "receiver": values["receiver"].strip(),
        "phone": values["phone"].strip(),
        "province": values["province"].strip(),
        "city": values["city"].strip(),
        "district": values["district"].strip(),
        "detail": values["detail"].strip(),
    })
    if error:
        return error
    address = ((data or {}).get("summary") or {}).get("address") or {}
    logger.info(f"[forms] address_edit 表单已回传：地址={address_id}")
    return (f"收货地址已更新：{address.get('receiver') or values['receiver']}，"
            f"{address.get('address') or ''}。")


class _RefundFormArgs(BaseModel):
    # runtime 是框架注入的隐藏参数：声明进 schema 才会被 StructuredTool 透传给函数，
    # tool_call_schema 会自动把它过滤掉，模型看不到（LangChain 1.x 的注入约定）。
    model_config = ConfigDict(arbitrary_types_allowed=True)
    order_no: str = Field(..., description="要申请退款的订单号（来自 query_orders 的真实订单）")
    runtime: ToolRuntime = Field(default=None, exclude=True)


class _AddressFormArgs(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    address_id: int = Field(..., description="要修改的收货地址 id（来自 list_addresses 的真实地址）")
    runtime: ToolRuntime = Field(default=None, exclude=True)


@tool("request_refund_reason_form", args_schema=_RefundFormArgs)
def request_refund_reason_form(
        order_no: str,
        runtime: ToolRuntime[TurnContext] = None) -> str:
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
        form_id=_form_id(runtime),
    )
    prompt = (f"已下发退款原因表单（订单 {no}）。请让用户在下方表单里选择原因并提交；"
              f"提交后会直接生成退款草稿，**现在还没有申请退款**。")
    # 在这里挂起：状态存进 checkpointer；用户提交后从下一行走（工具会重新执行到此）。
    resume = interrupt({"type": "form", "prompt": prompt, "form": form})
    if not _same_form(resume, form["form_id"]):
        return "这张表单已经失效或提交过了，请重新告诉我要办理的业务。"
    return _handle_refund_form(no, _resume_values(resume))


@tool("request_address_edit_form", args_schema=_AddressFormArgs)
def request_address_edit_form(
        address_id: int,
        runtime: ToolRuntime[TurnContext] = None) -> str:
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
        form_id=_form_id(runtime),
    )
    prompt = (f"已下发收货地址表单（地址 id={aid}）。请让用户修改后提交；"
              f"提交后会直接更新这条地址，**现在还没有改**。")
    resume = interrupt({"type": "form", "prompt": prompt, "form": form})
    if not _same_form(resume, form["form_id"]):
        return "这张表单已经失效或提交过了，请重新告诉我要办理的业务。"
    return _handle_address_form(aid, _resume_values(resume))
