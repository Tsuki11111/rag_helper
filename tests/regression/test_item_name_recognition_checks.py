"""app.importing.nodes.node_item_name_recognition 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.importing.nodes.node_item_name_recognition as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_item_name_write_guard() -> List[str]:
    """回归：产品名「先来先占」判定（纯逻辑，不碰 Milvus）"""
    problems: List[str] = []
    cases = [
        ("", "docA", True, "upsert", "无旧行 → 正常写入"),
        ("docA", "docA", True, "upsert", "同一文档重导 → 允许覆盖"),
        ("docA", "docB", True, "skip", "先来文档仍在 → 不覆盖"),
        ("docA", "docB", False, "upsert", "先来文档已删（孤儿行）→ 允许接管"),
    ]
    for old, cur, alive, want, desc in cases:
        got = decide_item_name_write(old, cur, alive)
        if got != want:
            problems.append(f"{desc}：期望 {want}，实为 {got}")
    return problems


PURE_CHECKS = [
    ("_check_item_name_write_guard", _check_item_name_write_guard),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_item_name_recognition_pure(name, fn, assert_passed):
    assert_passed(fn)
