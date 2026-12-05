"""app.utils.chunk_identity 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.utils.chunk_identity as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_chunk_identity() -> list:
    """回归：同一章节同一序号身份稳定；正文变化不改 key；只产出精简后的 5 个字段。"""
    base = {
        "file_title": "某说明书",
        "parent_title": "3.4 安装",
        "title": "3.4.1 全幅",
        "content": "第一版正文",
        "part": 1,
    }
    first = build_chunk_fields(dict(base), ordinal=0)
    changed = build_chunk_fields(dict(base, content="第二版正文"), ordinal=0)
    next_chunk = build_chunk_fields(dict(base), ordinal=1)
    with_legacy = build_chunk_fields(dict(base, chunk_id=12345), ordinal=0)
    with_path = build_chunk_fields(
        dict(base, heading_path="# 手册 > ## 3.4 安装 > ### 3.4.1 全幅"), ordinal=0)
    problems = []
    if first["chunk_key"] != changed["chunk_key"]:
        problems.append("正文变化不应改变 chunk_key")
    if first["chunk_key"] == next_chunk["chunk_key"]:
        problems.append("同章节不同序号应生成不同 chunk_key")
    if not isinstance(first["chunk_id"], int) or first["chunk_id"] <= 0:
        problems.append(f"chunk_id 不合法：{first['chunk_id']!r}")
    if with_legacy["chunk_id"] != 12345:
        problems.append(f"应复用旧 chunk_id：{with_legacy['chunk_id']!r}")
    if set(first) != set(GENERATED_FIELDS):
        problems.append(f"产出字段与精简 schema 不一致：{sorted(first)}")
    if first["section_path"] != "3.4 安装 > 3.4.1 全幅":
        problems.append(f"section_path 拼接不对：{first['section_path']!r}")
    if with_path["section_path"] != "# 手册 > ## 3.4 安装 > ### 3.4.1 全幅":
        problems.append(f"heading_path 没有优先于默认拼接：{with_path['section_path']!r}")
    if first["section_index"] != 1 or next_chunk["chunk_index"] != 1:
        problems.append(f"section_index/chunk_index 不对：{first['section_index']!r}/{next_chunk['chunk_index']!r}")
    return problems


PURE_CHECKS = [
    ("_check_chunk_identity", _check_chunk_identity),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_chunk_identity_pure(name, fn, assert_passed):
    assert_passed(fn)
