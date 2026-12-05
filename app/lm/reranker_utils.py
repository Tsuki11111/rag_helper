"""
重排序工具（DashScope qwen3.7-text-rerank）

与教程的差异：教程用本地 BGE（FlagEmbedding 的 FlagReranker），本项目改走 DashScope
重排 API。取舍同嵌入模型：项目已是全 DashScope API 架构（LLM / 嵌入 / 重排共用一个 key），
本地方案要额外装 torch（约 2GB）+ 下载 1.3GB 模型，且本机无 CUDA、只能 CPU 推理，
而重排是每次查询都要跑的环节。

**分数尺度提醒**：本地 BGE 返回无界 logits，本 API 返回 0~1 归一化分数。
调用方 node_rerank 里按 BGE 尺度设定的断崖阈值需据此重新审视。
"""
import httpx

from app.conf.reranker_config import reranker_config
from app.core.logger import logger
from app.core.retry import retry_call
from app.core.usage_tracker import Timer, record

# 重排是“锦上添花”的一路：超时还没返回就退回 RRF 顺序，别让整轮生成被它拖死。
TIMEOUT = reranker_config.timeout_sec


class RerankError(Exception):
    """重排调用失败：配置缺失、接口报错或返回结构异常"""


class RerankHTTPError(Exception):
    """
    接口返回非 2xx —— 包成异常是为了让 `error_policy.classify()` 看得见状态码

    `httpx` 默认**不把 4xx/5xx 当异常**，直接传 Response 给重试层的话，
    「429 该退避重试」和「400 重试没用」这两件事就都识别不出来。
    """

    def __init__(self, status_code: int, headers=None, detail: str = ""):
        super().__init__(f"HTTP {status_code}：{detail}")
        self.status_code = status_code
        self.headers = headers
        self.detail = detail


def rerank(query: str, documents: list, top_n: int = None) -> list:
    """
    调 DashScope 重排模型，为「查询-文档」对打分

    :param query: 查询文本（通常是改写后的问题）
    :param documents: 待排序的文档正文列表
    :param top_n: 只返回前 N 条，None 表示全部
    :return: [{"index": 原文档下标, "score": 相关性分数}, ...]，按分数降序
    :raises RerankError: 配置缺失或接口报错
    """
    if not reranker_config.api_key:
        raise RerankError("RERANK_API_KEY / OPENAI_API_KEY 未配置")
    if not documents:
        return []

    payload = {
        "model": reranker_config.model,
        "input": {"query": query, "documents": documents},
        "parameters": {
            "return_documents": False,
            # 显式要全量：接口默认只回前若干条，而截断应交给 node_rerank 的动态 TopK 决定
            "top_n": top_n or len(documents),
        },
    }

    timer = Timer()

    def _post_once():
        response = httpx.post(
            reranker_config.base_url,
            headers={
                "Authorization": "Bearer " + reranker_config.api_key,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=TIMEOUT,
        )
        # 非 2xx 显式抛出来 —— httpx 不抛，而重试层要靠状态码分辨「429 该退避」
        # 与「400 重试没用」
        if response.status_code >= 400:
            raise RerankHTTPError(response.status_code, getattr(response, "headers", None),
                                  response.text[:200])
        return response

    try:
        # 计时把重试等待也含进去 —— 那本来就是这次调用真实花掉的时间
        with timer:
            resp = retry_call(_post_once, what="重排打分")
    except RerankHTTPError as e:
        record("rerank", model=reranker_config.model, latency_ms=timer.ms, ok=False,
               error=f"HTTP {e.status_code}", docs=len(documents))
        raise RerankError(f"重排接口返回 HTTP {e.status_code}：{e.detail}") from e
    except Exception as e:
        # 记账后再抛：失败的调用同样入账，用于观察错误率
        record("rerank", model=reranker_config.model, latency_ms=timer.ms, ok=False,
               error=f"请求失败：{e}", docs=len(documents))
        raise RerankError(f"重排请求失败：{e}") from e

    body = resp.json()
    results = (body.get("output") or {}).get("results")
    if results is None:
        record("rerank", model=reranker_config.model, latency_ms=timer.ms, ok=False,
               error="返回结构异常", docs=len(documents))
        raise RerankError(f"重排返回结构异常：{str(body)[:200]}")

    # 接口按 index 指回入参下标，这里一并带出，供调用方还原文档
    scored = [
        {"index": int(r["index"]), "score": float(r["relevance_score"])}
        for r in results
    ]
    scored.sort(key=lambda x: x["score"], reverse=True)

    usage = body.get("usage") or {}
    total_tokens = usage.get("total_tokens") or 0
    record("rerank", model=reranker_config.model, prompt_tokens=total_tokens,
           latency_ms=timer.ms, docs=len(documents))
    logger.info(
        f"[重排] {len(scored)} 条打分完成，"
        f"分数区间 {scored[0]['score']:.4f}~{scored[-1]['score']:.4f}，"
        f"tokens={usage.get('total_tokens')}"
    )
    return scored
