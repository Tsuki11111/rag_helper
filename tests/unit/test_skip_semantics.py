"""检查函数的跳过语义：`__SKIP__: 原因` 只在没有真实问题时算跳过。

与 `app/core/regression.py` 的旧 runner 对齐；各 `test_*_checks.py` 共用
`tests/conftest.py` 的 `assert_passed` fixture，这里钉住它的三种输入。
"""
import pytest


def test_skip_only_when_no_real_problems(assert_passed):
    with pytest.raises(pytest.skip.Exception):
        assert_passed(lambda: ["__SKIP__: 数据未就绪"])

    # 同一轮既有跳过标记又有真实问题：仍按失败处理（跳过不能掩盖问题）
    with pytest.raises(AssertionError):
        assert_passed(lambda: ["__SKIP__: 数据未就绪", "真实问题"])

    assert_passed(lambda: [])
