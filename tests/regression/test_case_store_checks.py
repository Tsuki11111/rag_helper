"""app.eval.case_store 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
from pathlib import Path

import pytest

import app.eval.case_store as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_custom_case_store() -> List[str]:
    """离线回归：自建用例能落盘、合并、去重，且指代类必须带上文"""
    import tempfile

    global CUSTOM_CASES_PATH
    old_path = CUSTOM_CASES_PATH
    problems: List[str] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            CUSTOM_CASES_PATH = Path(tmp) / "cases_custom.yaml"
            created = create_case({
                "question": "测试自建用例",
                "category": "fact",
                "source": "constructed",
                "gold_chunks": [],
                "expected_outcome": "answered",
            }, created_by="selftest")
            if not created["id"].startswith("custom_"):
                problems.append(f"未自动生成 id：{created['id']}")
            if not created.get("custom"):
                problems.append("新建用例没有 custom 标记")
            all_cases = load_all_cases()
            if not any(c.get("id") == created["id"] and c.get("custom") for c in all_cases):
                problems.append("新建用例没有出现在合并列表里")
            if any(c.get("custom") for c in all_cases[:len(load_cases())]):
                problems.append("内置用例被错误标成自建")
            try:
                create_case({"id": created["id"], "question": "重复",
                             "category": "fact"})
                problems.append("重复 id 没有被拒绝")
            except ValueError:
                pass
            try:
                create_case({"question": "那它呢", "category": "anaphora"})
                problems.append("缺 context 的指代用例没有被拒绝")
            except ValueError:
                pass
    except Exception as exc:  # noqa: BLE001
        problems.append(f"自建用例存储自测抛异常：{type(exc).__name__}: {exc}")
    finally:
        CUSTOM_CASES_PATH = old_path
    return problems


PURE_CHECKS = [
    ("_check_custom_case_store", _check_custom_case_store),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_case_store_pure(name, fn, assert_passed):
    assert_passed(fn)
