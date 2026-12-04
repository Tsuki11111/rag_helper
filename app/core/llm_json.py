"""LLM 输出的 JSON 解析：剥 Markdown 围栏只保留这一份。

模型即便开了 `json_mode`，也偶尔会把 JSON 包进 ```json 代码块；各节点原先各写
一份 `replace("```json", "")`，行为还不完全一致（大小写、缺结尾围栏）。这里统一，
并保持解析严格：失败就抛 `ValueError`，由调用方按自己的 fail-open 策略处理，
不会静默把坏 JSON 当成空对象。
"""
import json
import re
from typing import Any

# 开围栏：```json / ```JSON / ``` 后面可跟空白
_FENCE_OPEN_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
# 闭围栏：结尾的 ```
_FENCE_CLOSE_RE = re.compile(r"\s*```$")


def strip_json_fence(content: str) -> str:
    """去掉整段输出的 Markdown 代码围栏；没有围栏时原样（去首尾空白）返回。"""
    text = (content or "").strip()
    if not text.startswith("```"):
        return text
    text = _FENCE_OPEN_RE.sub("", text, count=1)
    text = _FENCE_CLOSE_RE.sub("", text, count=1)
    return text.strip()


def parse_json_object(content: str) -> dict[str, Any]:
    """剥围栏后按严格 JSON 解析，要求顶层是对象。

    :raise ValueError: JSON 不合法、或顶层不是对象（调用方决定 fail-open 还是失败）
    """
    text = strip_json_fence(content)
    try:
        data = json.loads(text)
    except Exception as exc:
        raise ValueError(f"模型输出不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"模型输出顶层不是对象：{type(data).__name__}")
    return data


def parse_json_object_or_empty(content: str) -> dict[str, Any]:
    """同 `parse_json_object`，但任何失败都返回空 dict（给 fail-open 的调用点）。"""
    try:
        return parse_json_object(content)
    except ValueError:
        return {}
