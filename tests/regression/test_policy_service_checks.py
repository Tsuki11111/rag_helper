"""app.agent.capabilities.policy_agent.application.policy_service 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.policy_agent.application.policy_service as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_policy_format() -> list:
    """回归：政策检索结果排版 / 低分过滤 / 降级提示（纯逻辑）。"""
    problems: list = []
    hits = [
        {"distance": 0.82, "entity": {"policy_title": "退换货与售后政策",
                                      "heading": "三、申请退款", "version": "1.0",
                                      "content": "待发货订单可申请退款。"}},
    ]
    text = _format_hits(hits, 3)
    for marker in ("平台政策参考", "《退换货与售后政策》", "三、申请退款", "原文："):
        if marker not in text:
            problems.append(f"政策排版缺少：{marker}")

    class _Repo:
        def search(self, query, limit):
            raise RuntimeError("down")

    if "暂时不可用" not in PolicyService(_Repo()).search("退款"):
        problems.append("政策库故障时没有可读降级")
    if not PolicyService(_Repo()).search("   ").startswith("（没收到"):
        problems.append("空 query 应返回可读提示")
    return problems


PURE_CHECKS = [
    ("_check_policy_format", _check_policy_format),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_policy_service_pure(name, fn, assert_passed):
    assert_passed(fn)
