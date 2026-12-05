"""表单回传处理（协议见 proto/agent.proto + docs/form-protocol-review.md）。

Java 把用户提交的 `FormResult` 放回下一轮 Converse → 这里按 `form_type`
**直接调工具**（不经过模型猜参数），并校验 form_id「本会话下发过、未过期、只用一次」。

下发表单的工具在 `app/agent/tools/forms.py`；本轮收集器在 `app/agent/context/`；
一次性认领（Redis）在 `app/agent/memory/forms.py`。
"""
import time
from typing import Any, Dict, List, Optional

from app.agent.memory.forms import claim_form, release_form_claim
from app.agent.tools.forms import FORM_TTL_SECONDS
from app.core.logger import logger


def _find_pending_form(history: List[Dict[str, Any]], form_id: str) -> Optional[Dict[str, Any]]:
    """在会话历史里找这张表单；找不到/已用过/已过期都返回 None。"""
    form = None
    used = False
    for msg in history or []:
        if not isinstance(msg, dict):
            continue
        if msg.get("form_result_for") == form_id:
            used = True
        for f in (msg.get("forms") or []):
            if isinstance(f, dict) and f.get("form_id") == form_id:
                form = f
    if used or form is None:
        return None
    created_at = int(form.get("created_at") or 0)
    ttl = int(form.get("expires_in_seconds") or FORM_TTL_SECONDS)
    if created_at and time.time() - created_at > ttl:
        return None
    return form


def dispatch_form_result(form_id: str, values: Dict[str, str],
                         history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    处理用户提交的表单：校验 → 按 form_type 直接调用工具。

    :return: {"ok": bool, "answer": 给用户的最终回答,
              "kind": dispatched/duplicate/expired/invalid/unsupported,
              "tool": 实际调用的工具名（可选）, "form": 命中的表单}
    """
    fid = (form_id or "").strip()
    if not fid:
        return {"ok": False, "kind": "invalid", "answer": "表单信息不完整，请重新发起一次。"}
    form = _find_pending_form(history, fid)
    if form is None:
        return {"ok": False, "kind": "expired",
                "answer": "这张表单已经失效或提交过了，请重新告诉我要办理的业务。"}
    form_type = form.get("form_type") or ""
    meta = form.get("meta") or {}
    clean_values = {str(k): str(v) for k, v in (values or {}).items()}

    if form_type == "refund_reason":
        reason = (clean_values.get("reason") or "").strip()
        order_no = str(meta.get("orderNo") or "").strip()
        if not reason:
            return {"ok": False, "kind": "invalid", "form": form,
                    "answer": "退款原因还没有选，请重新选一个原因后提交。"}
        if not order_no:
            return {"ok": False, "kind": "invalid", "form": form,
                    "answer": "表单里缺少订单信息，请重新发起退款申请。"}
        if not claim_form(form, FORM_TTL_SECONDS):
            return {"ok": False, "kind": "duplicate", "form": form,
                    "answer": "这张表单正在处理或已经提交过了，请勿重复提交。"}
        # 局部导入：避免 forms 与订单工具在模块级互相引用
        from app.agent.tools.order.actions import prepare_refund
        from app.agent.common.tool_errors import is_failure_text
        try:
            text = prepare_refund.invoke({"order_no": order_no, "reason": reason})
        except Exception:
            release_form_claim(form)
            raise
        ok = not is_failure_text(text)
        if not ok:
            release_form_claim(form)
        logger.info(f"[forms] refund_reason 表单已回传：订单={order_no} 原因={reason} 成功={ok}")
        return {"ok": ok, "kind": "dispatched", "answer": text, "tool": "prepare_refund",
                "form": form}

    if form_type == "address_edit":
        try:
            address_id = int(meta.get("addressId"))
        except (TypeError, ValueError):
            return {"ok": False, "kind": "invalid", "form": form,
                    "answer": "表单里缺少地址信息，请重新发起修改地址。"}
        required = ("receiver", "phone", "province", "city", "district", "detail")
        missing = [k for k in required if not (clean_values.get(k) or "").strip()]
        if missing:
            return {"ok": False, "kind": "invalid", "form": form,
                    "answer": "地址信息不完整，请把必填项都填上再提交。"}
        if not claim_form(form, FORM_TTL_SECONDS):
            return {"ok": False, "kind": "duplicate", "form": form,
                    "answer": "这张表单正在处理或已经提交过了，请勿重复提交。"}
        from app.clients.its_mygo_client import call
        try:
            data, error = call("/internal/agent/actions/address", {
                "addressId": address_id, "receiver": clean_values["receiver"].strip(),
                "phone": clean_values["phone"].strip(), "province": clean_values["province"].strip(),
                "city": clean_values["city"].strip(), "district": clean_values["district"].strip(),
                "detail": clean_values["detail"].strip(),
            })
        except Exception:
            release_form_claim(form)
            raise
        if error:
            release_form_claim(form)
            return {"ok": False, "kind": "dispatched", "answer": error, "tool": "update_address",
                    "form": form}
        address = ((data or {}).get("summary") or {}).get("address") or {}
        answer = (f"收货地址已更新：{address.get('receiver') or clean_values['receiver']}，"
                  f"{address.get('address') or ''}。")
        logger.info(f"[forms] address_edit 表单已回传：地址={address_id} 成功=True")
        return {"ok": True, "kind": "dispatched", "answer": answer, "tool": "update_address",
                "form": form}

    return {"ok": False, "kind": "unsupported", "form": form,
            "answer": "暂不支持这种表单，请用文字说明。"}
