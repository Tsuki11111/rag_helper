"""`search_product_kb` 工具：检索图的模型侧适配。

检索图本身是既有资产（五路召回 / RRF / 重排 / 有界循环），这里只做：
- 工具入口 `search_product_kb(query) -> str`
- `_rag_task`：把工具入参转成图 state，跑图，收集结局/配图，返回紧凑答案
- 子图结局 `_build_sub_outcome` 与评测证据提取

归属：它是 product_kb 这个工具域的对外入口，放在 `tools/product_kb/` 内，
主 agent 只是把它挂到 `MAIN_AGENT_TOOLS`。
"""
import math
import uuid

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langchain.tools import ToolRuntime
from pydantic import BaseModel, ConfigDict, Field

from app.agent.context import (
    TurnContext,
    add_sub_images,
    add_sub_outcome,
)
from app.agent.tools.product_kb.graph import get_retrieval_app
from app.agent.tools.product_kb.outcome import clarify_fallback_text, judge_outcome
from app.agent.tools.product_kb.state import from_messages
from app.conf.pipeline_config import pipeline_config
from app.core import stage_timing
from app.core.logger import logger
from app.core.request_context import bind_context, raw_context, reset_context
from app.core.usage_tracker import usage_context
from app.utils.task_utils import clear_task

# 日志前缀沿用主 agent 的叫法，便于和 HANDOFF 里的记录对照
NODE_NAME = "main_agent"


def _clean_text(value) -> str:
    """把任意值转成可安全写入 JSON/Mongo 的字符串（去掉孤立代理字符）"""
    if value is None:
        return ""
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _json_native(value):
    """把 numpy 标量 / 元组等转成 JSON-native，避免 save_query_run 静默失败"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _json_native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_native(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _json_native(item())
        except Exception:
            pass
    return _clean_text(value)


def _doc_evidence(doc: dict, include_text: bool) -> dict:
    """从 reranked_docs 的一条记录提取评测证据（local 与 web 都保留）"""
    source = _clean_text(doc.get("source") or "local")
    chunk_id = doc.get("chunk_id")
    if chunk_id is not None:
        try:
            chunk_id = int(chunk_id)
        except (TypeError, ValueError):
            chunk_id = None
    text = _clean_text(doc.get("text") or doc.get("content") or doc.get("snippet") or "")
    if include_text:
        text = text[:pipeline_config.max_context_chars_per_doc]
    else:
        text = ""
    return {
        "source": source,
        "chunk_id": chunk_id,
        "title": _clean_text(doc.get("title") or doc.get("file_title") or ""),
        "score": _json_native(doc.get("score")),
        "url": _clean_text(doc.get("url") or ""),
        "text": text,
    }


def _invoke_rag_subgraph(state_in: dict, sid: str) -> tuple:
    """
    跑一次检索子图，返回 `(final, stage_ms, sub_usage)`

    记账分两种（M4-T3 的约定）：
    - 有父累加器（正常问答轮）：复用父账本，`mark/since` 取差值留一份
      「本次子调用单独花了多少」；`bind_context` 只把 node 改成本段，跑完还原。
    - 没有父累加器（CLI / 单测直调）：临时开一本独立账，跑完取 `summary()`。
    """
    parent_acc = raw_context().get("acc")
    if parent_acc is not None:
        usage_mark = parent_acc.mark()
        token = bind_context(node="rag_subagent")
        try:
            final = get_retrieval_app().invoke(state_in)
            stage_ms = stage_timing.snapshot(sid)
        finally:
            reset_context(token)
        sub_usage = parent_acc.since(usage_mark)
    else:
        with usage_context(session_id=sid, node="rag_subagent") as child_acc:
            final = get_retrieval_app().invoke(state_in)
            stage_ms = stage_timing.snapshot(sid)
            sub_usage = child_acc.summary()
    return final, stage_ms, sub_usage


def _build_sub_outcome(final: dict, *, question: str, sid: str, sub_usage: dict,
                       stage_ms: dict, capture: bool) -> dict:
    """
    把一次检索子图的产出整理成 `context.collectors` 的一条结局（纯函数，16 键）

    `capture` 由调用方从 `TurnContext.capture_evidence` 读好传入，本函数不碰全局状态，
    这样用一份 state 就能离线断言。返回值由 `_finalize_turn` 汇总进 query_runs：
    - `outcome` / `web_only`：结局口径与「纯联网」信号
    - `topk_*` / `retrieval_*`：检索指标与循环指标（重试触发率 / 恢复率）
    - `evidence`：评测用切片正文；`capture=False` 时为空（不进运行记录）
    - `usage` / `stage_timings`：本次子调用的账目与分阶段耗时
    """
    judge_meta = final.get("retrieval_judge") or {}
    rounds = int(final.get("retrieval_round") or 1)
    docs = [d for d in (final.get("reranked_docs") or []) if isinstance(d, dict)]
    # 生成侧可能补了同章节证据（answer 节点），它只用于 judge 证据采集，
    # 不能混进 docs 的 TopK/Recall 口径。
    evidence_docs = [
        d for d in (final.get("evidence_docs") or docs) if isinstance(d, dict)
    ]
    local_ids = []
    topk_local = topk_web = 0
    for doc in docs:
        if doc.get("source") == "web":
            topk_web += 1
        else:
            topk_local += 1
            cid = doc.get("chunk_id")
            if cid is not None:
                try:
                    local_ids.append(int(cid))
                except (TypeError, ValueError):
                    pass
    ids = list(dict.fromkeys(str(cid) for cid in local_ids))
    evidence = []
    if capture:
        seen_evidence = set()
        for doc in evidence_docs[:20]:
            item = _doc_evidence(doc, include_text=True)
            key = (item["source"], item["chunk_id"] or item["url"])
            if key in seen_evidence:
                continue
            seen_evidence.add(key)
            evidence.append(item)
    return {
        "outcome": judge_outcome(final),
        "web_only": bool(final.get("web_only")),
        "rag_query": _clean_text(question),
        "answer_mode": final.get("answer_mode") or "",
        "rag_session_id": sid,
        "topk_total": len(docs),
        "topk_local": topk_local,
        "topk_web": topk_web,
        "topk_chunk_ids": ids,
        "evidence": evidence,
        "retrieval_rounds": rounds,
        "retrieval_verdict": judge_meta.get("verdict") or "",
        "retry_recovered": bool(
            rounds > 1 and judge_meta.get("verdict") == "sufficient"),
        "retrieval_queries": [
            h.get("query") for h in (final.get("retrieval_history") or [])
            if isinstance(h, dict) and h.get("query")
        ],
        "usage": _json_native(sub_usage),
        "stage_timings": stage_ms,
    }


def _rag_task(payload: dict, turn_ctx: TurnContext | None = None) -> dict:
    """
    RAG 检索图的工具适配层（`search_product_kb` 调它）。

    入参：`{"messages": [HumanMessage(query)]}` + 本轮 `TurnContext`；
    出参：`{"messages": [AIMessage(answer)]}`。

    三条刻意的约定：
    - `is_stream=False`：检索图没有 SSE 队列，流式分支只会推给空气
    - 用 `get_retrieval_app()`（**不带 checkpointer** 的编译版）：主 agent 不接 saver，
      检索图也不需要跨轮恢复
    - 复用父累加器：账目与日志归因到这次工具调用；子图记账同时并入整轮账本
      （没有父累加器时退回独立 `usage_context`）；session 是临时的，
      跑完 `clear_task` 清掉进度记录
    """
    ctx = turn_ctx or TurnContext()
    state_in = from_messages(payload.get("messages") or [],
                             session_id=f"rag_sub_{uuid.uuid4().hex[:8]}",
                             is_stream=False,
                             enable_web_search=ctx.enable_web_search,
                             user_question=ctx.user_question,
                             history_product=ctx.history_product,
                             prior_answer=ctx.prior_answer)
    sid, question = state_in["session_id"], state_in["original_query"]
    logger.info(f"[{NODE_NAME}] [rag_task] 收到任务：{question[:60]!r}")

    stage_timing.start(sid)
    try:
        final, stage_ms, sub_usage = _invoke_rag_subgraph(state_in, sid)
        if stage_ms:
            logger.info(f"[{NODE_NAME}] [stage_trace] {stage_ms}")
        # 子图结局收集：透传给主 agent 的运行记录（「知识盲区」等信号的原料，M4-T3）。
        # 检索循环字段（2026-10-20）用于量「重试触发率 / 恢复率」，不参与结局判定。
        # reranked_docs 是 retrieval_gate 最终选中的 Top-K（检索指标口径）；生成侧
        # 可能另补同章节证据，放在 evidence_docs，只用于 judge 证据采集。
        add_sub_outcome(_build_sub_outcome(
            final, question=question, sid=sid, sub_usage=sub_usage,
            stage_ms=stage_ms, capture=ctx.capture_evidence))
        # 结构化配图（含图注）交给收集器，随 final 事件与存档下发（M5）。
        # 不再以「[配图 N 张：url…]」文本附在答案尾部 —— 那种写法会逼主 agent
        # 把裸 URL 抄进回复，图注也在路上丢了；白名单过滤在上游 RAG 侧已完成
        add_sub_images(final.get("images") or [])
        text = (final.get("answer") or "").strip()
        if not text and final.get("need_confirm"):
            # 没锁定产品：把候选交给主 agent，由它用对话向用户澄清（无状态化后 RAG 不再自己问）
            text = clarify_fallback_text(final.get("clarify") or {})
        if not text:
            text = "检索没有返回可用内容，请换一种问法或确认产品型号。"
        logger.info(
            f"[{NODE_NAME}] [rag_task] 完成，返回 {len(text)} 字符；子调用记账："
            f"{sub_usage.get('calls', 0)} 次，tokens "
            f"{sub_usage.get('prompt_tokens', 0)}+{sub_usage.get('completion_tokens', 0)}，"
            f"成本 {sub_usage.get('cost', 0):.6f} 元"
        )
        return {"messages": [AIMessage(content=text)]}
    finally:
        stage_timing.clear(sid)
        clear_task(sid)


class _SearchProductKBArgs(BaseModel):
    # runtime 必须声明进 schema，StructuredTool 才会把框架注入的值透传给函数；
    # tool_call_schema 会过滤掉它，模型看不到（2026-12-05 修正：之前一直拿到 None）。
    model_config = ConfigDict(arbitrary_types_allowed=True)
    query: str = Field(
        ..., description="用户原话和已知产品型号一起传入；描述越具体检索越准")
    runtime: ToolRuntime = Field(default=None, exclude=True)


@tool("search_product_kb", args_schema=_SearchProductKBArgs)
def search_product_kb(query: str,
                      runtime: ToolRuntime[TurnContext] = None) -> str:
    """检索产品说明书 / 用户手册，回答怎么用、怎么安装、故障怎么处理、参数是什么。

    用户原话和已知产品型号一起传入（例如从订单里拿到的型号），描述越具体检索越准。
    只返回检索图的紧凑答案；配图走平台侧通道（不把裸 URL 写在正文里）。
    知识库没有就如实返回没查到，不要用通用知识补操作步骤。
    """
    turn_ctx = runtime.context if runtime is not None else TurnContext()
    result = _rag_task({"messages": [HumanMessage(content=query)]}, turn_ctx)
    messages = result.get("messages") or []
    if not messages:
        return "检索没有返回可用内容，请换一种问法或确认产品型号。"
    text = str(getattr(messages[-1], "content", "") or "").strip()
    return text or "检索没有返回可用内容，请换一种问法或确认产品型号。"
