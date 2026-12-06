"""主 Agent A/B 对比脚本（deepagents 基线 vs create_agent 工具化）。

这个脚本只做一件事：用同一组问题、同一套中间件，分别打两个 agent 版本，
记录首 token 延迟、总耗时、token 用量和工具选择，再输出对比表。

为什么走 gRPC 而不是 HTTP：
- 生产链路就是 gRPC，事件里带 delta / trace / usage，能直接算 TTFT 和 token；
- 订单、导购、报告、表单工具需要 Java 每轮签发的工具票据；HTTP `/query` 不带票据，
  那些工具只会返回“未授权”，测不出真实工具选择。

票据怎么来：
- 生产票据由 Java 的 `AgentToolTicketService` 写进共享 Redis，格式
  `its-my-go:agent:tool-ticket:<uuid>` → `<javaUserId>|<sessionId>`，TTL 10 分钟；
- 脚本用 `--java-user-id` 直接写一条 10 分钟临时票据，跑完就删。这样不需要登录 Java，
  也不会把票据写进结果文件。只在本机/联调环境使用，不要指向生产 Redis。

典型用法（联合环境已启动，中间件和 Java 在跑）：

    # 旧版：在临时 worktree 里起 8103 端口，使用独立的 Mongo 库
    .venv/Scripts/python.exe -m scripts.ab_main_agent run \
        --label old --spawn --ref 9d872b3 --port 8103 --java-user-id 1

    # 新版：当前 HEAD，起 8104 端口，同样用独立库
    .venv/Scripts/python.exe -m scripts.ab_main_agent run \
        --label new --spawn --ref HEAD --port 8104 --java-user-id 1

    # 对比
    .venv/Scripts/python.exe -m scripts.ab_main_agent compare \
        --old "output/ab/ab-old-*.json" --new "output/ab/ab-new-*.json"

没有 Java 用户 ID 时，只跑 core 用例（产品资料 / 政策 / 话术，不依赖 Java 工具）；
java 用例默认跳过，也可以加 `--include-java` 强行跑，但结果会标成 degraded。

结果默认写到 `output/ab/`（已在 .gitignore 的 output/ 下），不会入库。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import grpc
from dotenv import load_dotenv

from app.agent.api.proto_gen import agent_pb2, agent_pb2_grpc
from app.utils.path_util import PROJECT_ROOT

# 结果文件格式版本。字段有不兼容变化时 +1，compare 看到不同版本直接拒绝。
SCHEMA_VERSION = 1

# 最后一个 deepagents 版本（导购/政策已拍平，但 product-kb 与 order-service 仍是 subagent）。
DEFAULT_BASELINE_REF = "9d872b3"

DEFAULT_DATASET = PROJECT_ROOT / "scripts" / "ab_cases.json"
AB_OUTPUT_DIR = PROJECT_ROOT / "output" / "ab"
AB_WORKTREE_DIR = PROJECT_ROOT / ".ab-worktrees"

# 与 Java AgentToolTicketService 完全一致：前缀 + 10 分钟 TTL。
TICKET_PREFIX = "its-my-go:agent:tool-ticket:"
TICKET_TTL_SECONDS = 600

# 能力名：把两版不同的 trace 统一到同一套口径，才能比较“工具选择准确率”。
CAPABILITIES = ("product_kb", "guide", "policy", "order", "form", "report", "tone")
JAVA_CAPABILITIES = {"guide", "order", "form", "report"}

# 旧版（deepagents）的 trace：delegate 事件只给子 agent 名字，用它映射能力。
_OLD_AGENT_CAPABILITIES = {
    "产品知识库智能体": "product_kb",
    "商品导购智能体": "guide",
    "平台政策智能体": "policy",
    "订单服务智能体": "order",
}

# 两版共用的工具标签 → 能力。旧版子 agent 内部的工具事件也走这张表。
_TOOL_DETAIL_CAPABILITIES = {
    "检索产品资料": "product_kb",
    "读取用户偏好": "guide",
    "查询在售商品": "guide",
    "语义检索商品": "guide",
    "查询商品分类": "guide",
    "检索平台政策": "policy",
    "查询订单": "order",
    "查询售后": "order",
    "查询收货地址": "order",
    "整理下单草稿": "order",
    "整理退款草稿": "order",
    "整理催发货草稿": "order",
    "整理催退款草稿": "order",
    "批量整理退款草稿": "order",
    "批量整理催发货草稿": "order",
    "批量整理催退款草稿": "order",
    # 2026-12-06 催办改为免确认，trace 标签同步改名；旧标签保留兼容历史日志
    "通知商家催发货": "order",
    "通知商家催退款": "order",
    "批量通知商家催发货": "order",
    "批量通知商家催退款": "order",
    "收集退款原因": "form",
    "收集新地址": "form",
    "汇总消费报告": "report",
    "匹配话术参考": "tone",
}


@dataclass
class ABCase:
    """一条 A/B 用例。"""

    id: str
    question: str
    expected: list[str]
    forbidden: list[str] = field(default_factory=list)
    preload: list[str] = field(default_factory=list)
    tier: str = "core"
    note: str = ""

    @property
    def needs_java(self) -> bool:
        return self.tier == "java" or any(cap in JAVA_CAPABILITIES for cap in self.expected)


@dataclass
class RunResult:
    """一次实际调用（含预热的预置轮之后的目标轮）的记录。"""

    case_id: str
    tier: str
    repeat: int
    session_id: str
    question: str
    outcome: str
    error: str
    ttft_ms: Optional[int]
    total_ms: Optional[int]
    first_trace_ms: Optional[int]
    usage: dict
    trace: list[dict]
    capabilities: list[str]
    expected: list[str]
    forbidden: list[str]
    tool_ok: bool
    degraded: bool
    answer: str


class TicketIssuer:
    """往共享 Redis 写临时工具票据；只在本机联调使用。"""

    def __init__(self, redis_client, java_user_id: int):
        self._redis = redis_client
        self._java_user_id = java_user_id

    def issue(self, session_id: str) -> tuple[str, str]:
        ticket = f"ab-{uuid.uuid4().hex}"
        key = TICKET_PREFIX + ticket
        value = f"{self._java_user_id}|{session_id}"
        self._redis.set(key, value, ex=TICKET_TTL_SECONDS)
        return ticket, key

    def release(self, key: str) -> None:
        try:
            self._redis.delete(key)
        except Exception:
            # 删除失败不影响结果；TTL 到了也会自己消失
            pass


# ───────────────────────────── 数据集 ─────────────────────────────


def load_cases(path: Path) -> list[ABCase]:
    """读取并校验用例集；格式错误直接抛 ValueError，不带着坏数据跑。"""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError(f"用例集没有 cases 列表：{path}")

    cases: list[ABCase] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_cases, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {index} 条用例不是对象")
        case_id = str(raw.get("id") or "").strip()
        if not case_id:
            raise ValueError(f"第 {index} 条用例缺少 id")
        if case_id in seen_ids:
            raise ValueError(f"用例 id 重复：{case_id}")
        seen_ids.add(case_id)

        question = str(raw.get("question") or "").strip()
        if not question:
            raise ValueError(f"用例 {case_id} 缺少 question")

        expected = _normalize_capabilities(raw.get("expected"), case_id, "expected")
        forbidden = _normalize_capabilities(raw.get("forbidden"), case_id, "forbidden")
        if not expected:
            raise ValueError(f"用例 {case_id} 的 expected 不能为空")
        preload = [str(item).strip() for item in (raw.get("preload") or []) if str(item).strip()]
        tier = str(raw.get("tier") or "").strip().lower()
        if tier not in {"core", "java"}:
            tier = "java" if any(cap in JAVA_CAPABILITIES for cap in expected) else "core"

        cases.append(ABCase(
            id=case_id,
            question=question,
            expected=expected,
            forbidden=forbidden,
            preload=preload,
            tier=tier,
            note=str(raw.get("note") or ""),
        ))
    return cases


def _normalize_capabilities(raw: Any, case_id: str, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"用例 {case_id} 的 {field_name} 必须是列表")
    result: list[str] = []
    for item in raw:
        capability = str(item or "").strip()
        if capability not in CAPABILITIES:
            raise ValueError(
                f"用例 {case_id} 的 {field_name} 含未知能力 {capability!r}；"
                f"可选：{', '.join(CAPABILITIES)}")
        if capability not in result:
            result.append(capability)
    return result


def _dataset_digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ───────────────────────────── trace → 能力 ─────────────────────────────


def capability_for_trace(event: dict) -> Optional[str]:
    """把一条 trace 映射成能力名；节点事件、未知标签返回 None。"""
    kind = str(event.get("kind") or "")
    if kind == "delegate":
        # 旧版：task 派发子 agent，只有 agent 名字可用
        return _OLD_AGENT_CAPABILITIES.get(str(event.get("agent") or ""))
    if kind == "tool":
        # 新版：主层工具；旧版：子 agent 内部工具，标签与新版一致
        return _TOOL_DETAIL_CAPABILITIES.get(str(event.get("detail") or ""))
    return None


def capabilities_from_trace(trace: Iterable[dict]) -> list[str]:
    """按出现顺序去重；用于判断“这轮到底用了哪些能力”。"""
    result: list[str] = []
    for event in trace:
        capability = capability_for_trace(event)
        if capability and capability not in result:
            result.append(capability)
    return result


def tool_selection_ok(capabilities: list[str], expected: list[str],
                      forbidden: list[str]) -> bool:
    """期望能力全部出现，且禁用能力一个都没出现。"""
    for capability in expected:
        if capability not in capabilities:
            return False
    for capability in forbidden:
        if capability in capabilities:
            return False
    return True


# ───────────────────────────── 指标 ─────────────────────────────


def percentile(values: list[float], p: float) -> Optional[float]:
    """线性插值百分位；样本少时 p95 会接近最大值，报告里要注明。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (len(ordered) - 1) * p
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def _mean(values: list[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _valid_runs(runs: list[dict], include_degraded: bool = False) -> list[dict]:
    """延迟/Token 只统计正常结束的轮次；degraded 默认排除。"""
    result = []
    for run in runs:
        if run.get("outcome") not in {"answered", "paused"}:
            continue
        if run.get("degraded") and not include_degraded:
            continue
        result.append(run)
    return result


def aggregate_runs(runs: list[dict], include_degraded: bool = False) -> dict:
    """按一个版本聚合；返回 compare 直接可用的指标。"""
    valid = _valid_runs(runs, include_degraded=include_degraded)
    ttft = [float(r["ttft_ms"]) for r in valid if r.get("ttft_ms") is not None]
    total = [float(r["total_ms"]) for r in valid if r.get("total_ms") is not None]
    tokens = [
        float((r.get("usage") or {}).get("total_tokens") or 0)
        for r in valid if (r.get("usage") or {}).get("total_tokens") is not None
    ]
    calls = [
        float((r.get("usage") or {}).get("calls") or 0)
        for r in valid if (r.get("usage") or {}).get("calls") is not None
    ]

    def accuracy(items: list[dict]) -> Optional[float]:
        if not items:
            return None
        ok = sum(1 for item in items if item.get("tool_ok"))
        return ok / len(items)

    core = [r for r in valid if r.get("tier") == "core"]
    java = [r for r in valid if r.get("tier") == "java"]

    return {
        "runs": len(runs),
        "valid_runs": len(valid),
        "errors": sum(1 for r in runs if r.get("outcome") == "error"),
        "degraded_runs": sum(1 for r in runs if r.get("degraded")),
        "ttft_p50_ms": percentile(ttft, 0.50),
        "ttft_p95_ms": percentile(ttft, 0.95),
        "ttft_mean_ms": _mean(ttft),
        "total_p50_ms": percentile(total, 0.50),
        "total_p95_ms": percentile(total, 0.95),
        "total_mean_ms": _mean(total),
        "tokens_mean": _mean(tokens),
        "tokens_p50": percentile(tokens, 0.50),
        "calls_mean": _mean(calls),
        "tool_accuracy": accuracy(valid),
        "tool_accuracy_core": accuracy(core),
        "tool_accuracy_java": accuracy(java),
    }


def case_rollup(runs: list[dict]) -> dict[str, dict]:
    """按 case_id 汇总，重复跑时取中位数 / 通过率；compare 的明细表用。"""
    grouped: dict[str, list[dict]] = {}
    for run in runs:
        grouped.setdefault(str(run.get("case_id") or ""), []).append(run)

    result: dict[str, dict] = {}
    for case_id, items in grouped.items():
        valid = _valid_runs(items)
        ttft = [float(r["ttft_ms"]) for r in valid if r.get("ttft_ms") is not None]
        total = [float(r["total_ms"]) for r in valid if r.get("total_ms") is not None]
        tokens = [
            float((r.get("usage") or {}).get("total_tokens") or 0)
            for r in valid if (r.get("usage") or {}).get("total_tokens") is not None
        ]
        result[case_id] = {
            "tier": items[0].get("tier") if items else "",
            "runs": len(valid),
            "errors": sum(1 for r in items if r.get("outcome") == "error"),
            "degraded": sum(1 for r in items if r.get("degraded")),
            "tool_ok": sum(1 for r in valid if r.get("tool_ok")),
            "ttft_p50_ms": statistics.median(ttft) if ttft else None,
            "total_p50_ms": statistics.median(total) if total else None,
            "tokens_mean": _mean(tokens),
        }
    return result


# ───────────────────────────── gRPC 调用 ─────────────────────────────


def _metadata(api_key: str, user_id: str, ticket: str) -> list[tuple[str, str]]:
    metadata = [
        ("authorization", f"Bearer {api_key}"),
        ("x-user-id", user_id),
    ]
    if ticket:
        metadata.append(("x-agent-tool-ticket", ticket))
    return metadata


def converse_once(stub, *, question: str, session_id: str, metadata: list[tuple[str, str]],
                  timeout: float, stream: bool, enable_web_search: bool) -> dict:
    """调一次 Converse，把事件流收成一条结果。

    时间口径：
    - TTFT：从发起 RPC 到第一个 delta；
    - 总耗时：从发起 RPC 到 final / error / 流结束。
    """
    request = agent_pb2.ConverseRequest(
        session_id=session_id,
        message=question,
        stream=stream,
        enable_web_search=enable_web_search,
    )
    started_at = time.perf_counter()
    trace: list[dict] = []
    usage: dict = {}
    answer_parts: list[str] = []
    outcome = "unknown"
    error = ""
    ttft_ms: Optional[int] = None
    first_trace_ms: Optional[int] = None
    resolved_session_id = session_id

    def elapsed_ms() -> int:
        return int((time.perf_counter() - started_at) * 1000)

    try:
        for event in stub.Converse(request, metadata=metadata, timeout=timeout):
            kind = event.WhichOneof("kind")
            now_ms = elapsed_ms()
            if kind == "start":
                resolved_session_id = event.start.session_id or resolved_session_id
            elif kind == "trace":
                if first_trace_ms is None:
                    first_trace_ms = now_ms
                trace.append({
                    "kind": event.trace.kind,
                    "agent": event.trace.agent,
                    "detail": event.trace.detail,
                    "at_ms": now_ms,
                })
            elif kind == "delta":
                if ttft_ms is None:
                    ttft_ms = now_ms
                answer_parts.append(event.delta.delta)
            elif kind == "usage":
                usage = {
                    "calls": event.usage.calls,
                    "failed": event.usage.failed,
                    "total_tokens": event.usage.total_tokens,
                    "cost": event.usage.cost,
                    "elapsed_ms": event.usage.elapsed_ms,
                    "unpriced_calls": event.usage.unpriced_calls,
                }
            elif kind == "final":
                outcome = "answered"
                answer_parts = [event.final.answer or "".join(answer_parts)]
                break
            elif kind == "error":
                outcome = "error"
                error = event.error.message or "agent 返回 error 事件"
                break
        else:
            # 流正常结束但没有 final：Stop 分支会这样（proto 没有 paused 事件）
            outcome = "paused"
    except grpc.RpcError as exc:
        outcome = "error"
        error = f"{exc.code().name}: {exc.details()}"

    return {
        "session_id": resolved_session_id,
        "outcome": outcome,
        "error": error,
        "ttft_ms": ttft_ms,
        "total_ms": elapsed_ms(),
        "first_trace_ms": first_trace_ms,
        "usage": usage,
        "trace": trace,
        "answer": "".join(answer_parts),
    }


def run_case(stub, case: ABCase, *, repeat: int, api_key: str, user_id: str,
             issuer: Optional[TicketIssuer], ticket_override: Optional[str],
             timeout: float, enable_web_search: bool) -> RunResult:
    """跑一条用例的目标轮；preload 是同一 session 的前置轮，不单独记账。"""
    session_id = f"ab-{case.id}-{repeat}-{uuid.uuid4().hex[:8]}"

    # 票据和 session 绑定：必须在 session_id 确定之后再写 Redis
    ticket = ticket_override or ""
    ticket_key: Optional[str] = None
    if issuer:
        ticket, ticket_key = issuer.issue(session_id)
    degraded = case.needs_java and not ticket

    try:
        metadata = _metadata(api_key, user_id, ticket)

        for preload_question in case.preload:
            preload = converse_once(
                stub,
                question=preload_question,
                session_id=session_id,
                metadata=metadata,
                timeout=timeout,
                stream=False,
                enable_web_search=enable_web_search,
            )
            session_id = preload["session_id"]
            if preload["outcome"] == "error":
                return RunResult(
                    case_id=case.id, tier=case.tier, repeat=repeat,
                    session_id=session_id, question=case.question,
                    outcome="error", error=f"preload 失败：{preload['error']}",
                    ttft_ms=None, total_ms=None, first_trace_ms=None,
                    usage={}, trace=preload["trace"], capabilities=[],
                    expected=case.expected, forbidden=case.forbidden,
                    tool_ok=False, degraded=degraded,
                    answer="",
                )

        result = converse_once(
            stub,
            question=case.question,
            session_id=session_id,
            metadata=metadata,
            timeout=timeout,
            stream=True,
            enable_web_search=enable_web_search,
        )
    finally:
        if issuer and ticket_key:
            issuer.release(ticket_key)

    capabilities = capabilities_from_trace(result["trace"])
    return RunResult(
        case_id=case.id,
        tier=case.tier,
        repeat=repeat,
        session_id=result["session_id"],
        question=case.question,
        outcome=result["outcome"],
        error=result["error"],
        ttft_ms=result["ttft_ms"],
        total_ms=result["total_ms"],
        first_trace_ms=result["first_trace_ms"],
        usage=result["usage"],
        trace=result["trace"],
        capabilities=capabilities,
        expected=case.expected,
        forbidden=case.forbidden,
        tool_ok=tool_selection_ok(capabilities, case.expected, case.forbidden),
        degraded=degraded,
        answer=result["answer"],
    )


# ───────────────────────────── 进程 / worktree ─────────────────────────────


def _git_output(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, encoding="utf-8").strip()


def _git_rev(repo: Path, ref: str) -> str:
    try:
        return _git_output(repo, "rev-parse", ref)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"git 解析失败：{ref}（{exc}）") from exc


def _git_dirty(repo: Path) -> bool:
    try:
        return bool(_git_output(repo, "status", "--porcelain"))
    except subprocess.CalledProcessError:
        return False


def _venv_python(root: Path) -> Path:
    candidate = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not candidate.exists():
        raise RuntimeError(f"找不到虚拟环境 Python：{candidate}；先在该目录执行 uv sync")
    return candidate


def _ensure_worktree(repo: Path, ref: str, label: str) -> Path:
    """为某个 ref 建临时 worktree，并把未入库的 .env 复制进去。"""
    target_commit = _git_rev(repo, ref)
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{label}-{target_commit[:8]}")
    worktree = AB_WORKTREE_DIR / name
    if not worktree.exists():
        AB_WORKTREE_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach", str(worktree), target_commit],
            check=True,
        )
    env_file = repo / ".env"
    worktree_env = worktree / ".env"
    if env_file.exists() and not worktree_env.exists():
        shutil.copy2(env_file, worktree_env)
    return worktree


def _sync_worktree(worktree: Path) -> Path:
    """旧版本依赖可能与当前 venv 不同（例如还需要 deepagents），必须在 worktree 里单独同步。

    `--python` 固定成当前脚本解释器的版本：uv 默认会挑系统里最新的 Python（可能是 3.14），
    而两版 A/B 必须用同一个 Python 小版本，否则运行时差异会混进结果。
    """
    if not shutil.which("uv"):
        raise RuntimeError("找不到 uv；请先安装 uv，或改用 --target 指向已启动的 agent")
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    subprocess.run(
        ["uv", "sync", "--frozen", "--python", python_version],
        cwd=worktree, check=True,
    )
    return _venv_python(worktree)


def _ensure_bench_user(python: Path, worktree: Path, db_name: str, api_key: str) -> None:
    """在独立 Mongo 库里建一个与共享密钥对齐的 admin 用户。"""
    env = os.environ.copy()
    env["MONGO_DB_NAME"] = db_name
    env["RAG_AGENT_KEY"] = api_key
    subprocess.run(
        [str(python), "-m", "app.clients.mongo_user_clients", "ensure", "ab_bench", "admin"],
        cwd=worktree, env=env, check=True,
    )


def _start_agent(worktree: Path, python: Path, port: int, db_name: str,
                 label: str) -> tuple[subprocess.Popen, Any]:
    AB_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    log_path = AB_OUTPUT_DIR / f"agent-{label}.log"
    log_file = open(log_path, "a", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "SERVICE_GRPC_PORT": str(port),
        "GRPC_HOST": "127.0.0.1",
        "MONGO_DB_NAME": db_name,
    })
    process = subprocess.Popen(
        [str(python), "-m", "app.entrypoints.agent_grpc"],
        cwd=worktree, env=env, stdout=log_file, stderr=subprocess.STDOUT,
    )
    return process, log_file


def _tail(path: Path, lines: int = 20) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def _wait_grpc(target: str, log_path: Optional[Path], timeout: float = 120.0) -> None:
    channel = grpc.insecure_channel(target)
    try:
        grpc.channel_ready_future(channel).result(timeout=timeout)
    except grpc.FutureTimeoutError as exc:
        detail = f"；agent 日志最后几行：\n{_tail(log_path)}" if log_path else ""
        raise RuntimeError(f"等待 gRPC {target} 超时{detail}") from exc
    finally:
        channel.close()


def _stop_process(process: subprocess.Popen, log_file: Any) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def _read_api_key(explicit: Optional[str]) -> str:
    if explicit:
        return explicit.strip()
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    for name in ("AGENT_GRPC_KEY", "RAG_AGENT_KEY"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    key_file = PROJECT_ROOT / ".agent-key"
    if key_file.exists():
        value = key_file.read_text(encoding="utf-8").strip()
        if value:
            return value
    raise RuntimeError(
        "没有访问密钥：请传 --key，或在 .env 里配置 AGENT_GRPC_KEY / RAG_AGENT_KEY")


def _make_ticket_issuer(java_user_id: Optional[int]) -> Optional[TicketIssuer]:
    if not java_user_id:
        return None
    try:
        import redis
    except ImportError as exc:
        raise RuntimeError("缺少 redis 依赖，无法写工具票据；请先 uv sync") from exc
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    redis_url = os.getenv("REDIS_URL") or "redis://127.0.0.1:6379/0"
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    try:
        client.ping()
    except Exception as exc:
        raise RuntimeError(f"连不上 Redis（{redis_url}），无法写工具票据：{exc}") from exc
    return TicketIssuer(client, java_user_id)


# ───────────────────────────── 执行 / 输出 ─────────────────────────────


def _select_cases(cases: list[ABCase], tier: str, has_ticket: bool,
                  include_java: bool) -> list[ABCase]:
    selected = [case for case in cases if tier == "all" or case.tier == tier]
    if has_ticket or include_java:
        return selected
    kept = [case for case in selected if not case.needs_java]
    skipped = len(selected) - len(kept)
    if skipped:
        print(f"[提示] 没有工具票据，跳过 {skipped} 条 java 用例；"
              f"要测订单/导购/报告/表单，请传 --java-user-id（或 --include-java 强制跑 degraded）")
    return kept


def _default_output(label: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return AB_OUTPUT_DIR / f"ab-{label}-{stamp}.json"


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _print_run(run: RunResult, total: int, index: int) -> None:
    ttft = f"{run.ttft_ms}ms" if run.ttft_ms is not None else "-"
    total_ms = f"{run.total_ms}ms" if run.total_ms is not None else "-"
    tokens_value = (run.usage or {}).get("total_tokens")
    tokens = tokens_value if tokens_value is not None else "-"
    tools = ",".join(run.capabilities) or "-"
    mark = "OK" if run.tool_ok else "MISS"
    print(f"[{index}/{total}] {run.case_id} #{run.repeat} "
          f"{run.outcome} ttft={ttft} total={total_ms} tokens={tokens} "
          f"tools={tools} [{mark}]")


def execute_run(args: argparse.Namespace) -> int:
    cases = load_cases(Path(args.dataset))
    ticket_available = bool(args.ticket or args.java_user_id)
    selected = _select_cases(cases, args.tier, ticket_available, args.include_java)
    if not selected:
        print("没有选中任何用例")
        return 1

    if args.spawn:
        if args.target:
            raise SystemExit("--spawn 与 --target 不能同时使用")
        target = f"127.0.0.1:{args.port}"
    else:
        if not args.target:
            raise SystemExit("非 --spawn 模式必须传 --target，例如 127.0.0.1:8003")
        if args.ref or args.db:
            raise SystemExit("--ref / --db 只能与 --spawn 一起使用")
        target = args.target

    if args.dry_run:
        print(f"目标：{target}；用例 {len(selected)} 条；重复 {args.repeat} 次")
        for case in selected:
            print(f"  - {case.id} [{case.tier}] {case.question}")
        return 0

    # 真正开跑之前才读取密钥 / 票据；--dry-run 不依赖任何服务
    api_key = _read_api_key(args.key)
    issuer = _make_ticket_issuer(args.java_user_id)
    ticket_available = bool(issuer or args.ticket)

    out_path = Path(args.out) if args.out else _default_output(args.label)
    started_at = datetime.now().isoformat(timespec="seconds")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "label": args.label,
        "target": target,
        "git_ref": "",
        "git_dirty": None,
        "dataset": str(Path(args.dataset)),
        "dataset_sha256": _dataset_digest(Path(args.dataset)),
        "started_at": started_at,
        "finished_at": "",
        "options": {
            "repeat": args.repeat,
            "warmup": args.warmup,
            "tier": args.tier,
            "java_ticket": ticket_available,
            "java_user_id": args.java_user_id or None,
            "web": bool(args.web),
        },
        "runs": [],
    }

    process = None
    log_file = None
    try:
        if args.spawn:
            ref = args.ref or "HEAD"
            current = _git_rev(PROJECT_ROOT, "HEAD")
            target_commit = _git_rev(PROJECT_ROOT, ref)
            if target_commit == current:
                worktree = PROJECT_ROOT
                python = _venv_python(worktree)
                payload["git_ref"] = current[:8]
                payload["git_dirty"] = _git_dirty(worktree)
                if payload["git_dirty"]:
                    print("[警告] 当前工作区有未提交改动，新版结果对应的是工作区代码，不是纯 HEAD")
            else:
                worktree = _ensure_worktree(PROJECT_ROOT, target_commit, args.label)
                python = _sync_worktree(worktree)
                payload["git_ref"] = target_commit[:8]
            db_name = args.db or f"rag_helper_ab_{args.label}"
            payload["options"]["db_name"] = db_name
            _ensure_bench_user(python, worktree, db_name, api_key)
            process, log_file = _start_agent(worktree, python, args.port, db_name, args.label)
            _wait_grpc(target, AB_OUTPUT_DIR / f"agent-{args.label}.log")
            print(f"[启动] {args.label} @ {target}（库 {db_name}，日志 "
                  f"output/ab/agent-{args.label}.log）")
        else:
            # 外部已启动的 agent 不知道版本，--git-ref 只是人工标注；不要冒充当前 HEAD
            payload["git_ref"] = args.git_ref or "unknown"
            _wait_grpc(target, None, timeout=10.0)

        channel = grpc.insecure_channel(target)
        stub = agent_pb2_grpc.AgentServiceStub(channel)
        try:
            if args.warmup > 0:
                core_cases = [case for case in selected if case.tier == "core"]
                if core_cases:
                    warmup = core_cases[0]
                    print(f"[预热] {warmup.id}（不计入结果）")
                    run_case(stub, warmup, repeat=0, api_key=api_key,
                             user_id=args.user_id, issuer=None,
                             ticket_override=None, timeout=args.timeout,
                             enable_web_search=args.web)

            total = len(selected) * args.repeat
            index = 0
            for case in selected:
                for repeat in range(1, args.repeat + 1):
                    index += 1
                    try:
                        result = run_case(
                            stub, case, repeat=repeat, api_key=api_key,
                            user_id=args.user_id, issuer=issuer,
                            ticket_override=args.ticket,
                            timeout=args.timeout, enable_web_search=args.web)
                    except Exception as exc:
                        # 单条用例异常不终止整批；记一条 error，后面照常跑
                        result = RunResult(
                            case_id=case.id, tier=case.tier, repeat=repeat,
                            session_id="", question=case.question,
                            outcome="error",
                            error=f"{type(exc).__name__}: {exc}",
                            ttft_ms=None, total_ms=None, first_trace_ms=None,
                            usage={}, trace=[], capabilities=[],
                            expected=case.expected, forbidden=case.forbidden,
                            tool_ok=False,
                            degraded=case.needs_java and not (issuer or args.ticket),
                            answer="",
                        )
                    payload["runs"].append(asdict(result))
                    _write_json(out_path, payload)
                    _print_run(result, total, index)
        finally:
            channel.close()
    finally:
        if process is not None and log_file is not None:
            _stop_process(process, log_file)
        payload["finished_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(out_path, payload)

    summary = aggregate_runs(payload["runs"])
    print(f"\n结果已写入：{out_path}")
    print(f"  运行 {summary['runs']} 次，错误 {summary['errors']} 次，"
          f"degraded {summary['degraded_runs']} 次")
    if summary["ttft_p50_ms"] is not None:
        print(f"  TTFT p50/p95：{summary['ttft_p50_ms']:.0f} / "
              f"{summary['ttft_p95_ms']:.0f} ms")
    if summary["total_p50_ms"] is not None:
        print(f"  总耗时 p50/p95：{summary['total_p50_ms']:.0f} / "
              f"{summary['total_p95_ms']:.0f} ms")
    if summary["tool_accuracy"] is not None:
        print(f"  工具选择准确率：{summary['tool_accuracy'] * 100:.1f}%")
    return 0


# ───────────────────────────── 对比 ─────────────────────────────


def load_result(path: Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"结果文件版本不兼容：{path}（{payload.get('schema_version')} != {SCHEMA_VERSION}）")
    if not isinstance(payload.get("runs"), list):
        raise ValueError(f"结果文件没有 runs：{path}")
    return payload


def resolve_result_path(pattern: str) -> Path:
    """支持通配符（PowerShell 不会替原生命令展开 glob），多匹配时取最新的一份。"""
    raw = str(pattern or "").strip()
    if not raw:
        raise ValueError("结果路径为空")
    if any(char in raw for char in "*?["):
        path = Path(raw)
        matches = sorted(
            path.parent.glob(path.name),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        if not matches:
            raise ValueError(f"没有匹配的结果文件：{raw}")
        if len(matches) > 1:
            print(f"[提示] {raw} 匹配 {len(matches)} 个文件，取最新的 {matches[0]}")
        return matches[0]
    path = Path(raw)
    if not path.exists():
        raise ValueError(f"结果文件不存在：{path}")
    return path


def compare_results(old: dict, new: dict, include_degraded: bool = False) -> dict:
    old_summary = aggregate_runs(old["runs"], include_degraded=include_degraded)
    new_summary = aggregate_runs(new["runs"], include_degraded=include_degraded)
    old_cases = case_rollup(old["runs"])
    new_cases = case_rollup(new["runs"])

    case_ids: list[str] = []
    for case_id in list(old_cases.keys()) + list(new_cases.keys()):
        if case_id not in case_ids:
            case_ids.append(case_id)

    return {
        "old": {
            "label": old.get("label"),
            "target": old.get("target"),
            "git_ref": old.get("git_ref"),
            "summary": old_summary,
        },
        "new": {
            "label": new.get("label"),
            "target": new.get("target"),
            "git_ref": new.get("git_ref"),
            "summary": new_summary,
        },
        "dataset_same": old.get("dataset_sha256") == new.get("dataset_sha256"),
        "cases": [
            {
                "case_id": case_id,
                "old": old_cases.get(case_id),
                "new": new_cases.get(case_id),
            }
            for case_id in case_ids
        ],
    }


def _fmt_ms(value: Optional[float]) -> str:
    return f"{value:.0f}" if value is not None else "-"


def _fmt_num(value: Optional[float], digits: int = 0) -> str:
    return f"{value:.{digits}f}" if value is not None else "-"


def _fmt_pct(value: Optional[float]) -> str:
    return f"{value * 100:.1f}%" if value is not None else "-"


def _delta_pct(new_value: Optional[float], old_value: Optional[float]) -> str:
    if new_value is None or old_value is None:
        return "-"
    return f"{(new_value - old_value) * 100:+.1f}pp"


def _delta_num(new_value: Optional[float], old_value: Optional[float],
               digits: int = 0) -> str:
    if new_value is None or old_value is None:
        return "-"
    return f"{new_value - old_value:+.{digits}f}"


def render_markdown(comparison: dict) -> str:
    old = comparison["old"]
    new = comparison["new"]
    old_s = old["summary"]
    new_s = new["summary"]

    lines: list[str] = []
    lines.append(f"# 主 Agent A/B 对比：{old['label']} vs {new['label']}")
    lines.append("")
    lines.append(f"- {old['label']}：`{old['target']}`，ref `{old['git_ref']}`，"
                 f"运行 {old_s['runs']} 次（错误 {old_s['errors']}）")
    lines.append(f"- {new['label']}：`{new['target']}`，ref `{new['git_ref']}`，"
                 f"运行 {new_s['runs']} 次（错误 {new_s['errors']}）")
    if not comparison["dataset_same"]:
        lines.append("- **警告：两版使用的数据集 SHA256 不一致，结果不可直接比较**")
    lines.append("")
    lines.append("## 汇总")
    lines.append("")
    lines.append(f"| 指标 | {old['label']} | {new['label']} | Δ（{new['label']}-{old['label']}） |")
    lines.append("|---|---:|---:|---:|")
    lines.append(
        f"| TTFT p50 (ms) | {_fmt_ms(old_s['ttft_p50_ms'])} | {_fmt_ms(new_s['ttft_p50_ms'])} "
        f"| {_delta_num(new_s['ttft_p50_ms'], old_s['ttft_p50_ms'])} |")
    lines.append(
        f"| TTFT p95 (ms) | {_fmt_ms(old_s['ttft_p95_ms'])} | {_fmt_ms(new_s['ttft_p95_ms'])} "
        f"| {_delta_num(new_s['ttft_p95_ms'], old_s['ttft_p95_ms'])} |")
    lines.append(
        f"| 总耗时 p50 (ms) | {_fmt_ms(old_s['total_p50_ms'])} | {_fmt_ms(new_s['total_p50_ms'])} "
        f"| {_delta_num(new_s['total_p50_ms'], old_s['total_p50_ms'])} |")
    lines.append(
        f"| 总耗时 p95 (ms) | {_fmt_ms(old_s['total_p95_ms'])} | {_fmt_ms(new_s['total_p95_ms'])} "
        f"| {_delta_num(new_s['total_p95_ms'], old_s['total_p95_ms'])} |")
    lines.append(
        f"| 平均 tokens | {_fmt_num(old_s['tokens_mean'])} | {_fmt_num(new_s['tokens_mean'])} "
        f"| {_delta_num(new_s['tokens_mean'], old_s['tokens_mean'])} |")
    lines.append(
        f"| 平均模型调用次数 | {_fmt_num(old_s['calls_mean'], 1)} | {_fmt_num(new_s['calls_mean'], 1)} "
        f"| {_delta_num(new_s['calls_mean'], old_s['calls_mean'], 1)} |")
    lines.append(
        f"| 工具选择准确率（全部） | {_fmt_pct(old_s['tool_accuracy'])} | {_fmt_pct(new_s['tool_accuracy'])} "
        f"| {_delta_pct(new_s['tool_accuracy'], old_s['tool_accuracy'])} |")
    lines.append(
        f"| 工具选择准确率（core） | {_fmt_pct(old_s['tool_accuracy_core'])} | {_fmt_pct(new_s['tool_accuracy_core'])} "
        f"| {_delta_pct(new_s['tool_accuracy_core'], old_s['tool_accuracy_core'])} |")
    lines.append(
        f"| 工具选择准确率（java） | {_fmt_pct(old_s['tool_accuracy_java'])} | {_fmt_pct(new_s['tool_accuracy_java'])} "
        f"| {_delta_pct(new_s['tool_accuracy_java'], old_s['tool_accuracy_java'])} |")
    lines.append("")

    lines.append("## 分用例")
    lines.append("")
    lines.append(f"| 用例 | 层级 | {old['label']} 工具 | {new['label']} 工具 | "
                 f"{old['label']} TTFT | {new['label']} TTFT | "
                 f"{old['label']} tokens | {new['label']} tokens |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for item in comparison["cases"]:
        old_case = item.get("old") or {}
        new_case = item.get("new") or {}
        tier = old_case.get("tier") or new_case.get("tier") or ""
        if old_case:
            old_tool = f"{old_case['tool_ok']}/{old_case['runs']}"
        else:
            old_tool = "-"
        if new_case:
            new_tool = f"{new_case['tool_ok']}/{new_case['runs']}"
        else:
            new_tool = "-"
        lines.append(
            f"| {item['case_id']} | {tier} | {old_tool} | {new_tool} "
            f"| {_fmt_ms(old_case.get('ttft_p50_ms'))} | {_fmt_ms(new_case.get('ttft_p50_ms'))} "
            f"| {_fmt_num(old_case.get('tokens_mean'))} | {_fmt_num(new_case.get('tokens_mean'))} |")
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append("- TTFT：从发起 `Converse` 到第一个 `delta` 事件；总耗时到 `final` / `error` / 流结束。")
    lines.append("- tokens：取最后一个 `usage` 事件的累计值；平均模型调用次数同样来自 `usage.calls`。")
    lines.append("- 工具选择：trace 先映射成能力（product_kb / guide / policy / order / form / report / tone），"
                 "期望全部命中且禁用项未出现才算正确；重复跑按轮次统计。")
    lines.append("- p95 在样本少时接近最大值；要稳定分位数请用 `--repeat 3` 以上。")
    lines.append("- java 用例需要真实工具票据；没有 `--java-user-id` / `--ticket` 时默认跳过。")
    degraded = old_s["degraded_runs"] + new_s["degraded_runs"]
    if degraded:
        lines.append(f"- 本次有 {degraded} 次 degraded（缺工具票据），默认不计入延迟 / Token / "
                     f"工具准确率；如需计入，compare 时加 `--include-degraded`。")
    return "\n".join(lines)


def execute_compare(args: argparse.Namespace) -> int:
    old = load_result(resolve_result_path(args.old))
    new = load_result(resolve_result_path(args.new))
    comparison = compare_results(old, new, include_degraded=args.include_degraded)
    markdown = render_markdown(comparison)
    print(markdown)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown + "\n", encoding="utf-8")
        print(f"\n对比报告已写入：{out_path}")
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_path = AB_OUTPUT_DIR / f"ab-compare-{stamp}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown + "\n", encoding="utf-8")
        print(f"\n对比报告已写入：{out_path}")

    if args.json:
        _write_json(Path(args.json), comparison)
    return 0


# ───────────────────────────── CLI ─────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="主 Agent A/B 对比：TTFT / p50 / p95 / tokens / 工具选择准确率")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="跑一个版本的用例集")
    run_parser.add_argument("--label", required=True, help="版本名，例如 old / new")
    run_parser.add_argument("--target", help="已启动的 gRPC 地址，例如 127.0.0.1:8003")
    run_parser.add_argument("--spawn", action="store_true",
                            help="自动建 worktree、同步依赖并启动一个 agent 进程")
    run_parser.add_argument("--ref", default=None,
                            help=f"要跑的 git ref；默认 HEAD（基线参考 {DEFAULT_BASELINE_REF}）")
    run_parser.add_argument("--git-ref", default=None,
                            help="非 --spawn 时写进结果里的版本标注（默认 unknown）")
    run_parser.add_argument("--port", type=int, default=8103, help="--spawn 时监听的 gRPC 端口")
    run_parser.add_argument("--db", default=None,
                            help="--spawn 时使用的 Mongo 库名；默认 rag_helper_ab_<label>")
    run_parser.add_argument("--key", default=None,
                            help="访问密钥；默认读 .env 的 AGENT_GRPC_KEY / RAG_AGENT_KEY")
    run_parser.add_argument("--user-id", default="ab-bench",
                            help="gRPC metadata 的 x-user-id（会话归属用）")
    run_parser.add_argument("--java-user-id", type=int, default=None,
                            help="Java 用户 ID；用于往 Redis 写临时工具票据")
    run_parser.add_argument("--ticket", default=None,
                            help="直接使用已有工具票据（不再往 Redis 写临时票据）")
    run_parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="用例集 JSON")
    run_parser.add_argument("--repeat", type=int, default=1, help="每条用例重复次数")
    run_parser.add_argument("--warmup", type=int, default=1, help="预热轮数（不计入结果）")
    run_parser.add_argument("--tier", choices=["all", "core", "java"], default="all")
    run_parser.add_argument("--include-java", action="store_true",
                            help="没有票据也跑 java 用例（结果标 degraded）")
    run_parser.add_argument("--web", action=argparse.BooleanOptionalAction, default=True,
                            help="是否开启联网搜索（默认开）")
    run_parser.add_argument("--timeout", type=float, default=180.0, help="单轮超时秒数")
    run_parser.add_argument("--out", default=None, help="结果 JSON 路径")
    run_parser.add_argument("--dry-run", action="store_true", help="只校验用例并打印计划")
    run_parser.set_defaults(func=execute_run)

    compare_parser = subparsers.add_parser("compare", help="对比两份结果 JSON")
    compare_parser.add_argument("--old", required=True, help="旧版结果 JSON")
    compare_parser.add_argument("--new", required=True, help="新版结果 JSON")
    compare_parser.add_argument("--out", default=None, help="Markdown 报告路径")
    compare_parser.add_argument("--json", default=None, help="可选：另存结构化对比 JSON")
    compare_parser.add_argument("--include-degraded", action="store_true",
                                help="把 degraded 轮次也计入延迟/Token 聚合")
    compare_parser.set_defaults(func=execute_compare)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
