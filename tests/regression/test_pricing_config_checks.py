"""app.conf.pricing_config 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.conf.pricing_config as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_pricing_table() -> list:
    """
    离线自测：计价与型号名兼容 + deepseek-flash 的四档计价（纯逻辑）

    时间戳钉死在工作日 10:00（高峰）与周六 10:00 / 工作日 12:30（空闲）——
    不随运行时刻忽高忽低。**2026-10-14 是周三、2026-10-17 是周六**，
    改测试日期前先核对星期。

    :return: 问题描述列表，空表示通过
    """
    problems = []

    # ① 型号兼容：已知型号算得出成本、带日期后缀同价、未知型号返回 None
    compat = [
        ("qwen-plus", 3000, 500, True),
        ("qwen-plus-2025-04-28", 3000, 500, True),
        ("qwen-max", 3000, 500, True),
        ("deepseek-flash", 3000, 500, True),
        ("deepseek-v4-pro", 3000, 500, True),
        ("text-embedding-v2", 10000, 0, True),
        ("gte-rerank-v2", 2000, 0, True),
        ("qwen3.7-text-embedding", 10000, 0, True),
        ("qwen3.7-text-rerank", 2000, 0, True),
        ("qwen3-vl-plus", 1000, 100, True),
        ("some-unknown-model", 100, 100, False),
    ]
    for model, pin, pout, should in compat:
        cost = estimate_cost(model, pin, pout)
        if (cost is not None) != should:
            problems.append(f"{model}：成本应{'有' if should else '无'}，实得 {cost}")

    # ② 四档计价（期望值手算；命中价必须比未命中价便宜，防两档接反）
    peak_at = datetime(2026, 10, 14, 10, 0)     # 周三上午 → 高峰
    off_at = datetime(2026, 10, 17, 10, 0)      # 周六上午 → 空闲
    noon_at = datetime(2026, 10, 14, 12, 30)    # 周三午休 → 空闲
    quad = [
        (peak_at, 0,    3000, 500, (3000 * 2.0 + 500 * 8.0) / 1e6, "高峰·未命中"),
        (off_at,  0,    3000, 500, (3000 * 1.0 + 500 * 4.0) / 1e6, "空闲·未命中"),
        (off_at,  2000, 3000, 500,
         (2000 * 0.02 + 1000 * 1.0 + 500 * 4.0) / 1e6, "空闲·部分命中"),
        (peak_at, 3000, 3000, 500,
         (3000 * 0.04 + 500 * 8.0) / 1e6, "高峰·全命中"),
        (noon_at, 0,    1000, 0,   (1000 * 1.0) / 1e6, "午休=空闲"),
    ]
    for at, hit, pin, pout, want, label in quad:
        got = estimate_cost("deepseek-flash", pin, pout, hit, at=at)
        if got is None or abs(got - want) > 1e-9:
            problems.append(f"{label}：期望 {want}，实得 {got}")

    # ③ 命中数比输入还大时按输入封顶（防御脏数据，不该算成负的未命中）
    got = estimate_cost("deepseek-flash", 100, 0, 99999, at=off_at)
    if got is None or abs(got - (100 * 0.02) / 1e6) > 1e-9:
        problems.append(f"缓存命中数超过输入时没有封顶：{got}")
    return problems


PURE_CHECKS = [
    ("_check_pricing_table", _check_pricing_table),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_pricing_config_pure(name, fn, assert_passed):
    assert_passed(fn)
