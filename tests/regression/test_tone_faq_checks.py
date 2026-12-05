"""app.agent.tools.tone_faq 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.tools.tone_faq as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

# D48：工具已包装成 StructuredTool；本文件测业务行为，直接取回底层函数。
search_tone_faq = _mod.search_tone_faq.func


def _check_tone_faq_format() -> list:
    """回归：话术检索结果排版 / 低分过滤 / 降级提示（纯函数，不依赖 Milvus）。"""
    problems: list = []
    hits = [
        {"distance": 0.82, "entity": {"scenario": "退款安抚", "question": "怎么还没退？",
                                      "answer": "理解您着急，我先帮您查进度。"}},
        {"distance": 0.61, "entity": {"scenario": "物流延迟", "question": "怎么还没到？",
                                      "answer": "让您久等了，我先帮您看物流。"}},
        {"distance": 0.05, "entity": {"scenario": "无关", "question": "x", "answer": "y"}},
    ]
    kept = _filter_hits(hits)
    if len(kept) != 2:
        problems.append(f"低相似度应被过滤，实得 {len(kept)} 条")
    text = _format_hits(kept, 2)
    for marker in ("参考话术", "场景：退款安抚", "用户可能会说", "建议这样回"):
        if marker not in text:
            problems.append(f"话术排版缺少：{marker}")
    if "无关" in text:
        problems.append("低分命中泄漏进了结果")
    if not _format_hits([], 3):
        problems.append("空命中时应返回空串")
    if not search_tone_faq("   ").startswith("（没收到"):
        problems.append("空 query 应返回可读提示")
    return problems


def _check_tone_faq_retrieval() -> list:
    """回归（依赖 Milvus）：话术库已导入且能检索到相关场景。"""
    problems: list = []
    # 清空知识库后集合可能不存在/为空；这是数据状态，交给 __SKIP__，不要误报检索坏了
    try:
        from app.clients.milvus_clients import get_milvus_client
        client = get_milvus_client()
        if COLLECTION_NAME not in set(client.list_collections()):
            return ["__SKIP__: kb_tone_faq 未创建，先导入话术库"]
        if not client.query(collection_name=COLLECTION_NAME, filter="",
                            output_fields=["faq_id"], limit=1):
            return ["__SKIP__: kb_tone_faq 为空，先导入话术库"]
    except Exception as e:
        return [f"__SKIP__: 话术库状态检查失败（{type(e).__name__}）"]
    text = search_tone_faq("客户着急问退款怎么还没到账", 3)
    if "建议这样回" not in text:
        problems.append(f"话术库没检索到相关话术：{text[:120]}")
    if "退款" not in text:
        problems.append("命中的话术与退款场景无关")
    return problems


PURE_CHECKS = [
    ("_check_tone_faq_format", _check_tone_faq_format),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_tone_faq_pure(name, fn, assert_passed):
    assert_passed(fn)

MILVUS_CHECKS = [
    ("_check_tone_faq_retrieval", _check_tone_faq_retrieval),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MILVUS_CHECKS, ids=[n for n, _ in MILVUS_CHECKS])
def test_tone_faq_milvus(name, fn, milvus_ready, assert_passed):
    assert_passed(fn)
