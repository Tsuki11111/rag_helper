"""主 agent 对外契约（事件 + 返回值）。

`run_main_agent` 产出的 `final` 事件是 HTTP SSE / gRPC / CLI 共用的原料。此前
HTTP 桥接只映射了 answer/images/web_only/forms，漏掉 products；gRPC 又各自
手写一份字段映射，新增字段很容易只补一条链路。这里把 final 的字段收敛为
一个构造函数，所有 transport 都从同一份 payload 取值。

同一模块也收口 `run_main_agent` 的返回值字段：TURN_RESULT_FIELDS +
build_turn_result，各执行分支都从这里构造结果，键永远齐全。
"""
from typing import Any

# final 事件的规范字段（新增字段只改这里与两个适配器）
FINAL_FIELDS = ("text", "images", "products", "forms", "web_only")


def build_final_event(ev: dict) -> dict[str, Any]:
    """把内部 final 事件收敛成 transport 共用的规范 payload。

    :param ev: `run_main_agent` 的 `{"type": "final", ...}` 事件
    :return: 含 text/images/products/forms/web_only 的 dict（缺省为空/False）
    """
    return {
        "text": ev.get("text") or "",
        "images": [i for i in (ev.get("images") or []) if isinstance(i, dict)],
        "products": [p for p in (ev.get("products") or []) if isinstance(p, dict)],
        "forms": [f for f in (ev.get("forms") or []) if isinstance(f, dict)],
        "web_only": bool(ev.get("web_only")),
    }


# run_main_agent 返回值的规范字段（新增字段只改这里与 build_turn_result 的默认值）
TURN_RESULT_FIELDS = (
    "run_id", "reply", "outcome", "error", "usage_text", "usage",
    "images", "products", "forms", "web_only", "sub_outcomes", "grounding",
)


def build_turn_result(outcome: str, **overrides: Any) -> dict[str, Any]:
    """把一轮执行结果收敛成固定键集的 dict（HTTP / gRPC / eval / CLI 共用）。

    :param outcome: 本轮结局（answered / blocked / rejected / paused / error /
        internal_event），必须显式传；默认成 answered 会让漏传看起来像成功。
        它只能走这个形参，不要放进 overrides。
    :param overrides: 覆盖默认值的字段，键必须是 TURN_RESULT_FIELDS 之一
    :return: 含 TURN_RESULT_FIELDS 全部字段的 dict
    """
    unknown = set(overrides) - set(TURN_RESULT_FIELDS)
    if unknown:
        raise TypeError(f"build_turn_result 未知字段：{sorted(unknown)}")
    # 默认值必须每次新建：提成模块级常量会让多个返回值共享同一份 list/dict
    result = {
        "run_id": "",
        "reply": "",
        "outcome": outcome,
        "error": "",
        "usage_text": "",
        "usage": {},
        "images": [],
        "products": [],
        "forms": [],
        "web_only": False,
        "sub_outcomes": [],
        "grounding": {},
    }
    result.update(overrides)
    return result
