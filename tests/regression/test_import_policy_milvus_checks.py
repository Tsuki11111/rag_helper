"""app.importing.nodes.node_import_policy_milvus 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.importing.nodes.node_import_policy_milvus as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_policy_import_rows() -> list:
    """回归：chunks → 政策集合行的字段与幂等主键。"""
    problems = []
    rows = build_policy_rows([{
        "policy_key": "refund",
        "policy_title": "退换货与售后政策",
        "section_no": 3,
        "heading": "3. 退款时效",
        "content": "1-3 个工作日原路退回。",
        "version": "1.0",
        "dense_vector": [0.1, 0.2],
    }])
    row = rows[0] if rows else {}
    if row.get("section_id") != "refund#3":
        problems.append(f"政策主键不对：{row.get('section_id')}")
    if row.get("policy_key") != "refund" or row.get("section_no") != 3:
        problems.append("政策行缺少 policy_key/section_no")
    return problems


PURE_CHECKS = [
    ("_check_policy_import_rows", _check_policy_import_rows),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_import_policy_milvus_pure(name, fn, assert_passed):
    assert_passed(fn)
