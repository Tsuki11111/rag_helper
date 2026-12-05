"""
重排序节点 (node_rerank)

作用：把本地知识库切片与联网搜索结果合并后统一打分重排，再用动态 Top-K 截断，
输出 reranked_docs 供答案生成使用。

三步走（与教程一致）：
1. step_1_merge_docs   —— 合并两路异构结果，统一成 {text, title, source, ...}
2. step_2_rerank_docs  —— 调重排模型给「问题-文档」对打分
3. step_3_topk         —— 按分数断崖动态截断

与教程的差异：打分改用 DashScope 重排 API（教程是本地 BGE），见 app/lm/reranker_utils.py。
"""
import hashlib
import json
import sys

from app.clients.kb_cache import get_kb_cache_version
from app.clients.redis_clients import (
    REDIS_DOWN_ERRORS,
    TaskStoreUnavailable,
    get_redis,
    note_store_failure,
)
from app.core.error_policy import degrade
from app.core.logger import logger
from app.conf.pipeline_config import pipeline_config
from app.lm.reranker_utils import rerank
from app.agent.capabilities.product_kb.domain.state import QueryGraphState
from app.utils.task_utils import add_running_task, add_done_task

# 节点名，与 main_graph.py 中 add_node 注册的名称保持一致，用于日志前缀
NODE_NAME = "node_rerank"

# 同一问题的召回结果缓存：改写 / HyDE / 联网每一步都有随机性，
# 同一问题短时间内问两次可能拿到不同切片，答案就会互相矛盾。
# 按「原问题 + 产品名」缓存最终选中的文档，TTL 内复用同一份上下文。
RETRIEVAL_CACHE_TTL = 600
RETRIEVAL_CACHE_PREFIX = "rag:retrieval:v1"

# -----------------------------
# 动态 TopK 参数（数值见 app/conf/pipeline_config.py，.env 可覆盖）
# -----------------------------
# 硬上限：最多取前 N 条（pipeline_config.rerank_max_topk）
# 硬下限：至少保留前 N 条（pipeline_config.rerank_min_topk）。
# 教程取 1，但实测出现过「首尾分差过大导致只剩 1 条上下文」的情况，
# 而答案生成只有一条切片支撑显然不够，故抬到 3。
# 断崖阈值：相邻分数的相对跌幅超过它就截断（pipeline_config.rerank_gap_ratio）。
#
# 教程还配了个绝对阈值 GAP_ABS=0.5，但那是按本地 BGE 的**无界 logits** 定的；
# 本项目改用的 DashScope gte-rerank-v2 返回 **0~1 归一化分数**（实测相邻最大落差
# 仅约 0.14），绝对阈值永远不会触发，是死参数，因此这里直接去掉，只保留相对阈值。

# 本地搜到时，联网最多补几条（pipeline_config.web_max_slots，补的这几条**永远排在本地之后**）
#
# **这条规则不是调参，是产品要求**：检索结果**必须**含向量库结果，联网只是补充，
# 真实答案以向量库为主；**只有向量库里一条都搜不到**时才允许纯联网作答
# （那种情况前端会挂一条「内容来自网络，仅供参考」的横幅）。
#
# 为什么不用「给本地加权」实现：加权只能让本地在分数接近时翻上来
# （实测 52 轮里两边都在榜时「联网最高分 ÷ 本地最高分」的中位只有 1.21×），
# 翻不过差距大的那些（最大 2.87×）。而这里要的是**无条件优先**，
# 所以做成**分区选择**：本地与联网各自截断、再拼，联网永远压在本地后面，
# **不可能把本地挤出榜**。
#
# 数值由 pipeline_config 从 .env 读取（WEB_MAX_SLOTS，默认 2）。
# 不要在这个模块 import 时改写 pipeline_config：那会让 .env 静默失效（2026-12-04 删除）。


def step_1_merge_docs(state: QueryGraphState) -> list:
    """
    阶段一：合并本地切片与联网结果

    两路字段结构完全不同（本地是 Milvus 切片实体，联网是标题+摘要+链接），
    统一成同一格式，其中 text 是后续打分的依据。
    """
    rrf_docs = state.get("rrf_chunks") or []
    web_docs = state.get("web_search_docs") or []
    logger.info(
        f"[{NODE_NAME}] 合并输入：本地 RRF {len(rrf_docs)} 条，联网 {len(web_docs)} 条"
    )

    doc_items = []

    # 本地切片：text 取 content
    for i, doc in enumerate(rrf_docs):
        if not isinstance(doc, dict):
            logger.warning(f"[{NODE_NAME}] 跳过结构异常的本地文档(index={i})：{type(doc).__name__}")
            continue
        content = (doc.get("content") or "").strip()
        if not content:
            continue
        doc_id = doc.get("chunk_id") or doc.get("id")
        doc_items.append({
            "text": content,
            "doc_id": doc_id,
            "chunk_id": doc_id,
            "title": doc.get("title") or doc.get("item_name") or "",
            # 证据覆盖扩展要用：同一章节的其他切片靠这两个字段回查。
            # 旧缓存里可能没有，answer 侧会跳过；不影响现有排序。
            "file_title": doc.get("file_title") or "",
            "parent_title": doc.get("parent_title") or "",
            # 生成上下文头部标注出处（requirements 2.23）：手册名 · 章节路径
            "section_path": doc.get("section_path") or "",
            "url": "",
            "source": "local",
        })

    # 联网结果：text 取 snippet，天然没有切片主键
    for i, doc in enumerate(web_docs):
        if not isinstance(doc, dict):
            logger.warning(f"[{NODE_NAME}] 跳过结构异常的联网结果(index={i})：{type(doc).__name__}")
            continue
        text = (doc.get("snippet") or doc.get("content") or "").strip()
        if not text:
            continue
        doc_items.append({
            "text": text,
            "doc_id": None,
            "chunk_id": None,
            "title": (doc.get("title") or "").strip(),
            "url": (doc.get("url") or "").strip(),
            "source": "web",
        })

    logger.info(f"[{NODE_NAME}] 合并完成，共 {len(doc_items)} 条待打分")
    return doc_items


def step_2_rerank_docs(state: QueryGraphState, doc_items: list) -> tuple[list, bool]:
    """
    阶段二：调重排模型打分并按分数降序

    重排失败时降级为原始顺序（分数记 0），保证链路不中断。

    :return: `(排序后的文档, 是否降级)`。降级结果**不能进检索缓存** ——
        否则一次重排接口抖动会让同一问题在 TTL 内一直拿到 0 分排序。
    """
    # 注意：这里刻意**不用**检索探针 retrieval_query —— 重排要判「证据是否对得上
    # 用户原意」，循环改写的探针只负责把证据捞回来（2026-10-20，防目标漂移）
    question = state.get("rewritten_query") or state.get("original_query") or ""
    if not doc_items or not question:
        logger.warning(f"[{NODE_NAME}] 无文档或无问题，跳过重排")
        return [], False

    texts = [d["text"] for d in doc_items]
    try:
        scored = rerank(question, texts)
    except Exception as e:
        # 重排失败降级为原始顺序（分数记 0），保证链路不中断
        fallback = degrade(NODE_NAME, "重排打分",
                           [{**d, "score": 0.0} for d in doc_items], e)
        return fallback, True

    # 接口按 index 指回入参下标，这里还原成完整文档
    out = [{**doc_items[s["index"]], "score": s["score"]} for s in scored]
    out.sort(key=lambda x: x["score"], reverse=True)
    return out, False


def _cliff_truncate(docs: list) -> list:
    """
    按分数**断崖**截断（`docs` 需已按分降序）

    不用机械的「取前 N 条」，而是在 [MIN_TOPK, MAX_TOPK] 区间内找分数断崖：
    相邻两条落差过大说明相关性骤降，就在那里截断，避免低分文档混入候选。
    """
    if not docs:
        return []

    max_topk = min(pipeline_config.rerank_max_topk, len(docs))
    topk = max_topk  # 没触发断崖就取满上限

    if topk > pipeline_config.rerank_min_topk:
        # 从 MIN_TOPK 之后开始探测相邻落差（索引从 0 起，故起点为 MIN_TOPK-1），
        # 这样 MIN_TOPK 就是硬地板，断崖再陡也不会把上下文截到它以下
        for i in range(pipeline_config.rerank_min_topk - 1, max_topk - 1):
            s1 = docs[i].get("score") or 0.0
            s2 = docs[i + 1].get("score") or 0.0
            gap = s1 - s2  # 已降序，gap 恒 >= 0
            rel = gap / (abs(s1) + 1e-6)  # 1e-6 防除零
            if rel >= pipeline_config.rerank_gap_ratio:
                logger.info(
                    f"[{NODE_NAME}] 触发断崖截断 @ 第 {i + 1} 条 "
                    f"(score {s1:.4f} -> {s2:.4f}, gap={gap:.4f}, rel={rel:.3f})"
                )
                topk = i + 1
                break

    return docs[:topk]


def step_3_topk(scored_docs: list) -> tuple:
    """
    阶段三：Top-K —— **本地优先的分区选择**（产品规则，不是调参）

    - **向量库搜到了 → 结果里必须有本地切片**；联网只作补充（至多 `pipeline_config.web_max_slots` 条），
      且**永远排在本地之后**，不可能把本地挤出榜
    - **只有向量库一条都搜不到**时，才允许纯联网作答；调用方据此挂
      「内容来自网络，仅供参考」的横幅

    做法是**两边各自断崖截断、再拼**，而不是把两边混在一起按分数截 ——
    混合截断正是以前本地被整体挤掉的原因（实测 52 轮里 **88% 的第一名是联网**）。

    :return: `(选中的文档, 是否只有联网)`。第二个值会一路传到前端做提示
    """
    if not scored_docs:
        return [], False

    local = [d for d in scored_docs if d.get("source") == "local"]
    # 目前非本地只有联网一种来源，故「非本地」即联网
    other = [d for d in scored_docs if d.get("source") != "local"]

    if not local:
        picked = _cliff_truncate(other)
        # 两边都空时不算「纯联网」—— 否则前端会挂一条没有内容的横幅
        web_only = bool(picked)
        if web_only:
            logger.info(f"[{NODE_NAME}] 向量库这一轮没有可用切片，改用联网结果作答")
        return picked, web_only

    picked = _cliff_truncate(local) + _cliff_truncate(other)[:pipeline_config.web_max_slots]
    n_local = sum(1 for d in picked if d.get("source") == "local")
    logger.info(
        f"[{NODE_NAME}] 本地优先：本地 {n_local} 条 + 联网 {len(picked) - n_local} 条"
        f"（联网补充上限 {pipeline_config.web_max_slots}）"
    )
    return picked, False


def _retrieval_cache_key(state) -> str:
    """缓存键：知识库版本 + 产品名 + 用户原话 + 联网开关（不含会话）

    original_query 是主 agent 生成的任务描述，措辞每轮可能不同；缓存必须按
    user_question（本轮用户实际问法）命中，否则每次都是新 key。
    版本号来自 Redis，导入/撤回后自增；没有它，旧切片会在 TTL 内继续被复用。
    联网开关必须入键：同一个问题开/关联网，证据来源不同，不能共用结果。
    """
    query = (state.get("user_question") or state.get("original_query")
             or state.get("rewritten_query") or "").strip()
    items = "|".join(sorted(state.get("item_names") or []))
    web = "1" if state.get("enable_web_search") else "0"
    version = get_kb_cache_version()
    digest = hashlib.sha1(
        f"v={version}\nweb={web}\n{items}\n{query}".encode("utf-8")).hexdigest()
    return f"{RETRIEVAL_CACHE_PREFIX}:{digest}"


def _load_cached_retrieval(key: str) -> dict | None:
    """读缓存；Redis 不可用时静默降级（缓存只是稳定性优化，不能拖垮检索）"""
    try:
        raw = get_redis().get(key)
    except TaskStoreUnavailable:
        return None
    except REDIS_DOWN_ERRORS as e:
        note_store_failure(e)
        return None
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _save_cached_retrieval(key: str, docs: list, web_only: bool) -> None:
    try:
        get_redis().setex(
            key,
            RETRIEVAL_CACHE_TTL,
            json.dumps({"docs": docs, "web_only": web_only}, ensure_ascii=False),
        )
    except TaskStoreUnavailable:
        pass
    except REDIS_DOWN_ERRORS as e:
        note_store_failure(e)
    except Exception as e:
        logger.warning(f"[{NODE_NAME}] 检索缓存写入失败：{e}")


def node_rerank(state: QueryGraphState) -> QueryGraphState:
    """
    节点: 重排序 (node_rerank)

    :param state: 需包含 session_id，以及 rrf_chunks / web_search_docs 至少一路
    :return: `{"reranked_docs": [...], "web_only": bool}`；无有效输入时返回空列表。
        `web_only` 表示**向量库一条都没搜到、全靠联网作答** —— 前端据此挂
        「内容来自网络，仅供参考」的横幅，别把这个标记丢了
    """
    function_name = sys._getframe().f_code.co_name
    logger.info(f"[{NODE_NAME}] [{function_name}] 开始处理")
    add_running_task(state["session_id"], function_name, state.get("is_stream"))

    try:
        # 同一问题（同产品）在 TTL 内复用上一次的召回结果 —— 改写 / HyDE / 联网
        # 都有随机性，不缓存的话同一个问题会给出互相矛盾的上下文。
        # 只对首轮（retrieval_round=0）生效：检索循环的后续轮次是**故意**换 query
        # 重检，读到上一轮缓存会让自纠正失效。
        use_cache = (state.get("retrieval_round") or 0) == 0
        cache_key = _retrieval_cache_key(state)
        if use_cache:
            cached = _load_cached_retrieval(cache_key)
            # 空结果不入缓存；老缓存里可能有空列表，读到也当 miss
            if cached is not None and cached.get("docs"):
                docs = cached.get("docs") or []
                logger.info(
                    f"[{NODE_NAME}] [{function_name}] 命中检索缓存，复用 {len(docs)} 条"
                )
                return {"reranked_docs": docs, "web_only": bool(cached.get("web_only"))}

        doc_items = step_1_merge_docs(state)
        scored_docs, rerank_degraded = step_2_rerank_docs(state, doc_items)
        topk_docs, web_only = step_3_topk(scored_docs)

        logger.info(f"[{NODE_NAME}] [{function_name}] 最终输出 {len(topk_docs)} 条")
        for rank, d in enumerate(topk_docs, 1):
            logger.info(
                f"[{NODE_NAME}] [{function_name}]   {rank}. "
                f"[{d['source']}] score={d['score']:.4f} "
                f"{d['title'][:36]!r}"
            )
        if use_cache and topk_docs and not rerank_degraded:
            _save_cached_retrieval(cache_key, topk_docs, web_only)
        return {"reranked_docs": topk_docs, "web_only": web_only}

    except Exception as e:
        # 重排失败不中断链路：返回空结果，答案生成会拿到空上下文
        return degrade(NODE_NAME, "重排序", {"reranked_docs": [], "web_only": False}, e)
    finally:
        add_done_task(state["session_id"], function_name, state.get("is_stream"))
        logger.info(f"[{NODE_NAME}] [{function_name}] 处理结束")
