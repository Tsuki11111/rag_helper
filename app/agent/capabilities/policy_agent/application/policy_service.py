"""政策应用服务：只负责格式化与降级，检索细节在 Repository 端口之后。"""
from app.agent.capabilities.policy_agent.domain.ports import (
    DEFAULT_TOP_K,
    PolicyRepositoryPort,
)
from app.core.logger import logger

_NOT_FOUND = "（政策库没有检索到相关条款，不要猜测；可建议用户查看对应政策页面或转人工。）"
_DEGRADED = "（政策库暂时不可用；如需引用政策，请让用户查看政策页面，不要编造条款。）"


class PolicyService:
    def __init__(self, repository: PolicyRepositoryPort):
        self._repository = repository

    def search(self, query: str, top_k: int = DEFAULT_TOP_K) -> str:
        q = (query or "").strip()
        if not q:
            return "（没收到要检索的政策问题）"
        try:
            hits = self._repository.search(q, top_k)
        except Exception as exc:
            # Milvus/embedding 异常种类多，政策问答允许降级；
            # 但堆栈、异常类型和 query 必须留下，否则编程错误会伪装成服务抖动
            logger.warning(
                f"[policy_kb] 检索失败，降级：{type(exc).__name__}: {exc}，query={q!r}",
                exc_info=True,
            )
            return _DEGRADED
        if not hits:
            logger.info("[policy_kb] 无高相似政策条款，返回降级提示")
            return _NOT_FOUND
        logger.info(f"[policy_kb] 命中 {len(hits)} 条政策章节")
        return _format_hits(hits, top_k)


def _format_hits(hits: list[dict], limit: int) -> str:
    lines = ["平台政策参考（回答时注明政策标题与章节，不要编造未命中的条款）："]
    for index, hit in enumerate(hits[:limit], start=1):
        entity = hit.get("entity") or {}
        title = entity.get("policy_title") or "平台政策"
        heading = entity.get("heading") or ""
        version = entity.get("version") or ""
        content = (entity.get("content") or "").strip()
        lines.append(f"{index}) 《{title}》{f' · {heading}' if heading else ''}"
                     f"{f'（v{version}）' if version else ''}")
        if content:
            lines.append(f"   原文：{content}")
    return "\n".join(lines)
