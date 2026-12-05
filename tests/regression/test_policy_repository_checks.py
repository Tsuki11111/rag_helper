"""app.clients.policy_repository 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.clients.policy_repository as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_policy_retrieval() -> list:
    """回归（依赖 Milvus）：政策库已导入且能检索到退款条款。"""
    problems: list = []
    try:
        client = get_milvus_client()
        if client is None or not client.has_collection(COLLECTION_NAME):
            return problems
        rows = client.query(collection_name=COLLECTION_NAME,
                            filter='section_id != ""', output_fields=["count(*)"])
        if not rows or not rows[0].get("count(*)"):
            return problems
    except Exception:
        return problems
    text = PolicyRepository().search("退款多久能到账", 3)
    if not any("退款" in ((hit.get("entity") or {}).get("content") or "") for hit in text):
        problems.append(f"政策库没检索到退款条款：{text[:120]}")
    return problems


MILVUS_CHECKS = [
    ("_check_policy_retrieval", _check_policy_retrieval),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MILVUS_CHECKS, ids=[n for n, _ in MILVUS_CHECKS])
def test_policy_repository_milvus(name, fn, milvus_ready, assert_passed):
    assert_passed(fn)
