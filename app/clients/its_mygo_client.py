"""Java 内部工具接口客户端。

票据从 ContextVar 取（由 gRPC metadata 传入），**模型不参与身份**。

失败处理分三类（2026-11-07 行动能力改造）：
- `unauthorized`：票据缺失/失效 → 明确提示重新发起会话，**不重试**；
- `transient`：超时、连接失败、429/5xx → **只读调用（查订单/目录/地址）有限重试**，
  写操作（prepare/send 草稿）**绝不自动重试**（避免重复草稿/消息）；
- `business`：Java 业务校验拒绝（HTTP 4xx 或 body code != 200）→ 原样转述原因，
  **不重试**，让主 agent 按提示调整或向用户解释。

工具层永远返回 `(data, error)`、不抛异常 —— 工具抛错会打断整轮对话。
`error` 是 `ToolError`（`str` 子类，带 `.kind`），调用方按分类处理，不再匹配中文文案。
"""
import time
from typing import Any

import httpx

from app.agent.runtime.tool_context import current_tool_context
from app.agent.runtime.tool_errors import ToolError
from app.conf.its_mygo_config import its_mygo_config
from app.core.logger import logger

# 视为暂时性故障的 HTTP 状态码
TRANSIENT_STATUS = {429, 500, 502, 503, 504}
# body 里的 code 若是这几个，也按暂时性故障处理（Java 网关/限流）
TRANSIENT_BODY_CODES = {429, 500, 502, 503, 504}
# 只读调用的重试次数（不含首次）
READ_RETRIES = 2
# 重试退避基数（秒）：0.3 / 0.6
RETRY_BACKOFF_SEC = 0.3

def _header_ticket() -> str:
    ctx = current_tool_context()
    return ctx.ticket if ctx else ""

def _transient_message(read_only: bool) -> str:
    if read_only:
        return f"平台服务暂时不可用（已重试 {READ_RETRIES} 次），请稍后再试。"
    return "平台服务暂时不可用，这次操作没有提交成功，请稍后再试。"

def _retry_pause(attempt: int, attempts: int) -> bool:
    """还有剩余次数就退避并让调用方 continue；用尽返回 False，由调用方给 transient 错误。

    三处暂时性故障分支（超时/传输异常、429/5xx 状态码、body code 429/5xx）
    共用这一份收尾逻辑。
    """
    if attempt < attempts:
        time.sleep(RETRY_BACKOFF_SEC * attempt)
        return True
    return False

def call(path: str, payload: dict | None = None, method: str = "POST",
         read_only: bool = False, params: dict | None = None) -> tuple[Any, str]:
    """调用 Java 内部接口，返回 `(data, error)`。

    :param path: Java 内部接口路径
    :param payload: POST body
    :param method: GET / POST
    :param read_only: 只读调用才允许重试（超时 / 429 / 5xx）；写操作绝不自动重试
    :param params: GET 查询参数
    :return: `(data, "")` 成功；`(None, 可读错误文案)` 失败
    """
    ticket = _header_ticket()
    if not ticket:
        return None, ToolError("unauthorized", "当前会话没有平台工具权限（仅在平台内的客服会话中调用）。")

    url = f"{its_mygo_config.base_url}{path}"
    headers = {"X-Agent-Ticket": ticket}
    attempts = 1 + (READ_RETRIES if read_only else 0)
    last_message = _transient_message(read_only)

    for attempt in range(1, attempts + 1):
        try:
            if method.upper() == "GET":
                resp = httpx.get(url, headers=headers, params=params,
                                 timeout=its_mygo_config.tool_timeout_seconds)
            else:
                resp = httpx.post(url, json=payload or {}, headers=headers,
                                  timeout=its_mygo_config.tool_timeout_seconds)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            logger.warning(f"[its_mygo_client] {path} 暂时性故障（{type(e).__name__}），"
                           f"第 {attempt}/{attempts} 次")
            if _retry_pause(attempt, attempts):
                continue
            return None, ToolError("transient", last_message)
        except Exception as e:
            # 非暂时性异常（编程错误等）：不重试，但必须留下堆栈，避免把 bug 伪装成平台抖动
            logger.error(f"[its_mygo_client] {path} 调用出现非预期异常："
                         f"{type(e).__name__}: {e}", exc_info=True)
            return None, ToolError("internal", "平台内部错误，请稍后再试。")

        # HTTP 层状态码
        if resp.status_code == 401:
            return None, ToolError("unauthorized", "平台工具凭证已失效，请重新发起会话后再试。")
        if resp.status_code in TRANSIENT_STATUS:
            logger.warning(f"[its_mygo_client] {path} 返回 {resp.status_code}，"
                           f"第 {attempt}/{attempts} 次")
            if _retry_pause(attempt, attempts):
                continue
            return None, ToolError("transient", last_message)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.warning(f"[its_mygo_client] {path} 返回 {e.response.status_code}："
                           f"{e.response.text[:200]}")
            return None, ToolError(
                "business", "操作未完成：平台暂时无法处理这次请求，请按提示核对后重试。")

        try:
            body = resp.json()
        except Exception:
            logger.warning(f"[its_mygo_client] {path} 返回非 JSON 响应")
            return None, ToolError("invalid_response", "平台返回格式异常，请稍后再试。")

        if not isinstance(body, dict) or body.get("code") != 200:
            code = body.get("code") if isinstance(body, dict) else None
            if code == 401:
                return None, ToolError(
                    "unauthorized", "平台工具凭证已失效，请重新发起会话后再试。")
            if code in TRANSIENT_BODY_CODES:
                logger.warning(f"[its_mygo_client] {path} body code={code}，"
                               f"第 {attempt}/{attempts} 次")
                if _retry_pause(attempt, attempts):
                    continue
                return None, ToolError("transient", last_message)
            message = body.get("message") if isinstance(body, dict) else ""
            return None, ToolError(
                "business",
                f"操作未完成：{message or '平台拒绝了这次请求'}（重试无效，请按提示调整）。")
        return body.get("data"), ""

    return None, ToolError("transient", last_message)
