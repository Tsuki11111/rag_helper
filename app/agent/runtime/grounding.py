"""
终稿接地校验：事实台账 + 高风险 token 确定性核对 + LLM 校验/一次修复

用户看到的是主 agent 的转述稿。工具返回即使有依据，主 agent 在转述时仍可能
补上工具没给的价格、型号、外观、步骤顺序。本模块在 `_finalize_turn` 里做最后一道闸：

1. **确定性核对**（零模型调用）：回复里的价格、订单/物流号、型号必须能在本轮
   工具返回或用户原话里找到；不通过才进入 LLM 校验。
2. **LLM 校验**（flash）：判断哪些句子在台账中无依据；只有台账里存在实质工具返回、
   且回复达到长度阈值时才调用，避免每轮都加延迟。
3. **一次修复**：只基于台账重写，删除/降级无依据内容；不得新增事实。
4. **失败 fail-open**：校验/修复异常时保留原文，只记录 metadata；不阻断主流程。

它只负责“终稿是否可追溯”，不替代 RAG 生成侧的引用约束与离线 judge。
"""
import json
import re
from typing import Iterable

from langchain_core.messages import HumanMessage

from app.conf.grounding_config import grounding_config
from app.conf.lm_config import lm_config
from app.core.budget import remaining_wall_clock
from app.core.llm_json import parse_json_object_or_empty
from app.core.load_prompt import load_prompt
from app.core.logger import logger
from app.core.retry import invoke_with_retry
from app.core.text_utils import nfkc_casefold
from app.lm.lm_utils import get_llm_client

NODE_NAME = "grounding"

MONEY_RE = re.compile(
    r"(?:¥|￥)\s*([0-9][0-9,]*(?:\.[0-9]+)?)|([0-9][0-9,]*(?:\.[0-9]+)?)\s*元")
# 10 位以上的字母数字串（至少含一个数字）：订单号、物流单号、哈希类 id
LONG_ID_RE = re.compile(r"(?<![A-Za-z0-9-])(?=[A-Za-z0-9-]{10,}(?![A-Za-z0-9-]))"
                        r"(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{10,}(?![A-Za-z0-9-])")
# 型号类：至少有 2 个字母 + 2 位数字，如 HAK 180 / GS3104T-PRO / ER2100
MODEL_RE = re.compile(r"(?<![A-Za-z0-9-])[A-Za-z]{2,}[- ]?\d{2,}[A-Za-z0-9-]*(?![A-Za-z0-9-])")
URL_RE = re.compile(r"https?://[^\s)]+")

FALLBACK_UNCOVERED = "这部分我暂时没法确认，建议以平台页面显示为准。"

def _norm(text: str) -> str:
    text = nfkc_casefold(text)
    return re.sub(r"[^0-9a-z一-鿿]+", "", text)

def _strip_urls(text: str) -> str:
    return URL_RE.sub(" ", text or "")

def _money_values(text: str, include_plain: bool = False) -> list:
    text = _strip_urls(text)
    vals = []
    for m in MONEY_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").replace(",", "")
        try:
            vals.append(float(raw))
        except ValueError:
            pass
    if include_plain:
        # 台账里的价格可能只写 199.00 / 1299.00，没有 ¥
        for raw in re.findall(r"(?<![\d.])(\d{1,7}\.\d{2})(?![\d])", text):
            try:
                vals.append(float(raw))
            except ValueError:
                pass
    return vals

def high_risk_tokens(text: str) -> list:
    """
    提取需要核对的高风险 token：价格 / 长订单号 / 型号

    :return: [{"kind": "money|order_or_tracking|model", "token": "原文", "norm": "规范化"}]
    """
    text = _strip_urls(text)
    out, seen = [], set()

    def _add(kind, token):
        norm = _norm(token)
        if not norm or (kind, norm) in seen:
            return
        seen.add((kind, norm))
        out.append({"kind": kind, "token": token.strip(), "norm": norm})

    for m in MONEY_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").strip()
        if raw:
            _add("money", raw)
    for m in LONG_ID_RE.finditer(text):
        _add("order_or_tracking", m.group(0))
    for m in MODEL_RE.finditer(text):
        _add("model", m.group(0))
    return out

def deterministic_issues(reply: str, ledger_text: str, user_text: str = "") -> list:
    """
    确定性核对：回复里的高风险 token 必须出现在台账或用户原话里

    只做高置信度信号；不判断普通句子是否 grounded。价格按数值比较，
    订单/物流号与型号按规范化字符串包含比较。
    """
    ledger = _strip_urls(ledger_text or "")
    user = _strip_urls(user_text or "")
    ledger_money = _money_values(ledger, include_plain=True) + _money_values(user, include_plain=True)
    ledger_norm = _norm(ledger + "\n" + user)

    issues = []
    for token in high_risk_tokens(reply):
        kind, raw, norm = token["kind"], token["token"], token["norm"]
        supported = False
        if kind == "money":
            try:
                value = float(raw.replace(",", ""))
                supported = any(abs(value - x) < 0.005 for x in ledger_money)
            except ValueError:
                supported = False
        else:
            supported = norm in ledger_norm
        if not supported:
            issues.append({
                "kind": kind,
                "token": raw,
                "severity": "critical",
                "reason": "台账与用户原话里都找不到这个事实" if kind != "money"
                          else "台账与用户原话里没有这个金额",
            })
    return issues

def _build_ledger_text(ledger: Iterable[dict]) -> str:
    parts, total = [], 0
    for entry in ledger or []:
        if not isinstance(entry, dict):
            continue
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        content = content[:grounding_config.max_tool_chars]
        label = str(entry.get("tool") or "tool")
        block = f"[{label}]\n{content}"
        if total + len(block) > grounding_config.max_ledger_chars:
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts) or "（本轮没有工具返回）"

def _should_verify(reply: str, ledger: list, issues: list) -> bool:
    if not grounding_config.enabled or not reply:
        return False
    # 确定性核对已经命中高风险 token（价格/订单号/型号）时必须校验，
    # 不受工具返回长度阈值限制 —— 否则短工具返回会让错误价格直接漏过去。
    if issues:
        return True
    tool_entries = [
        e for e in (ledger or [])
        if isinstance(e, dict) and e.get("tool") != "user"
        and len(str(e.get("content") or "")) >= grounding_config.min_tool_chars
    ]
    # 没有命中时只对「有实质工具返回 + 长回复」主动跑校验，避免每轮加延迟
    return bool(tool_entries) and len(reply) >= grounding_config.min_reply_chars

def _verify_llm(question: str, ledger_text: str, reply: str) -> dict:
    """调 flash 校验；失败返回 error，不抛异常（fail-open 由调用方处理）"""
    try:
        client = get_llm_client(
            model=grounding_config.verifier_model,
            json_mode=True,
            base_url=lm_config.main_agent_base_url,
            api_key=lm_config.main_agent_api_key,
            retry_transient=True,
        )
        prompt = load_prompt("reply_verifier", question=question or "",
                             ledger=ledger_text, reply=reply or "")
        response = invoke_with_retry(
            client, [HumanMessage(content=prompt)], "校验回答依据")
        data = parse_json_object_or_empty(response.content)
        raw_items = data.get("unsupported") or []
        unsupported = []
        for item in raw_items[:20] if isinstance(raw_items, list) else []:
            if isinstance(item, str):
                text, reason, severity = item, "", "minor"
            elif isinstance(item, dict):
                text = str(item.get("text") or "").strip()
                reason = str(item.get("reason") or "").strip()
                severity = str(item.get("severity") or "minor").lower()
            else:
                continue
            if text:
                unsupported.append({
                    "text": text,
                    "reason": reason,
                    "severity": "critical" if severity == "critical" else "minor",
                })
        return {"unsupported": unsupported, "error": ""}
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 接地校验调用失败（fail-open）：{type(e).__name__}: {e}")
        return {"unsupported": [], "error": f"{type(e).__name__}: {e}"}

def _repair_llm(question: str, ledger_text: str, reply: str, unsupported: list) -> str:
    """按台账重写一次；失败返回空串，由调用方走确定性降级"""
    try:
        client = get_llm_client(
            model=grounding_config.verifier_model,
            json_mode=True,
            base_url=lm_config.main_agent_base_url,
            api_key=lm_config.main_agent_api_key,
            retry_transient=True,
        )
        prompt = load_prompt(
            "reply_repair", question=question or "", ledger=ledger_text,
            reply=reply or "",
            unsupported=json.dumps(unsupported, ensure_ascii=False),
        )
        response = invoke_with_retry(
            client, [HumanMessage(content=prompt)], "修复回答依据")
        data = parse_json_object_or_empty(response.content)
        return str(data.get("reply") or "").strip()
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 回答修复调用失败（降级）：{type(e).__name__}: {e}")
        return ""

def _strip_sentences_with_issues(reply: str, issues: list) -> str:
    """最后的确定性降级：删掉包含高风险 token 的句子；空则明确说未覆盖"""
    tokens = [i.get("token") for i in issues if i.get("severity") == "critical"]
    if not tokens:
        return reply
    sentences = re.split(r"(?<=[。！？!?；;\n])", reply or "")
    kept = []
    for sentence in sentences:
        if any(tok and tok in sentence for tok in tokens):
            continue
        kept.append(sentence)
    out = "".join(kept).strip()
    return out or FALLBACK_UNCOVERED

def ground_reply(reply: str, ledger: list, user_message: str = "") -> tuple:
    """
    终稿接地校验入口（纯逻辑 + 可选 LLM）

    :return: `(最终回复, metadata)`；metadata 随 `query_runs.grounding` 落库
    """
    meta = {
        "enabled": bool(grounding_config.enabled),
        "checked": False,
        "verifier_used": False,
        "repair_used": False,
        "deterministic_issues": [],
        "unsupported": [],
        "error": "",
        "model": grounding_config.verifier_model,
    }
    if not grounding_config.enabled or not reply:
        return reply, meta

    ledger_text = _build_ledger_text(ledger)
    issues = deterministic_issues(reply, ledger_text, user_message)
    meta["checked"] = True
    meta["deterministic_issues"] = issues

    if not _should_verify(reply, ledger, issues):
        return reply, meta

    # 整轮预算不足时不再加校验/修复调用；答案已经生成，保留原文
    remaining = remaining_wall_clock()
    if remaining is not None and remaining < 10:
        meta["skipped"] = "low_budget"
        return reply, meta

    meta["verifier_used"] = True
    verified = _verify_llm(user_message, ledger_text, reply)
    meta["unsupported"] = verified.get("unsupported") or []
    meta["error"] = verified.get("error") or ""

    if meta["unsupported"]:
        # 修复也要占整轮预算：校验已经花掉一部分时，剩余不足就保留原文，
        # 只做确定性高风险 token 降级（如果有）。
        remaining = remaining_wall_clock()
        if remaining is not None and remaining < 10:
            meta["skipped"] = "low_budget"
            if issues:
                reply = _strip_sentences_with_issues(reply, issues)
            return reply, meta
        meta["repair_used"] = True
        repaired = _repair_llm(user_message, ledger_text, reply, meta["unsupported"])
        if repaired:
            reply = repaired
        else:
            reply = _strip_sentences_with_issues(reply, issues)
    elif meta["error"] and issues:
        # 校验器不可用但确定性检查已经发现高风险 token：走确定性降级
        reply = _strip_sentences_with_issues(reply, issues)

    # 修复后再核对一次高风险 token；仍不通过就删句
    remaining = deterministic_issues(reply, ledger_text, user_message)
    meta["remaining_issues"] = remaining
    if remaining:
        reply = _strip_sentences_with_issues(reply, remaining)
    return reply, meta
