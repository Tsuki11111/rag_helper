"""app.importing.nodes.node_policy_chunks 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.importing.nodes.node_policy_chunks as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_policy_import_chunks() -> list:
    """回归：政策详情 → chunks 的字段与嵌入文本。"""
    problems = []
    detail = {
        "policyKey": "refund",
        "title": "退换货与售后政策",
        "version": "1.0",
        "sections": [
            {"sectionNo": 1, "heading": "3. 退款时效",
             "content": "商家审核通过后 1-3 个工作日原路退回。"},
            {"sectionNo": 2, "heading": "2. 申请流程", "content": "在订单详情页提交申请。"},
        ],
    }
    chunks = build_policy_chunks(detail, "refund")
    if len(chunks) != 2:
        problems.append(f"政策章节数不对：{len(chunks)}")
    first = chunks[0] if chunks else {}
    for field in ("title", "content", "policy_key", "section_no", "embedding_text"):
        if not first.get(field):
            problems.append(f"政策 chunk 缺少字段：{field}")
    if "《退换货与售后政策》3. 退款时效" not in (first.get("embedding_text") or ""):
        problems.append("政策 embedding_text 没有带政策标题/章节名")
    return problems


PURE_CHECKS = [
    ("_check_policy_import_chunks", _check_policy_import_chunks),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_policy_chunks_pure(name, fn, assert_passed):
    assert_passed(fn)
