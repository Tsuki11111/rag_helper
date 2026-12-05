"""app.agent.capabilities.product_kb.application.nodes.node_rerank 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.application.nodes.node_rerank as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_local_priority() -> list:
    """
    离线自测：**本地优先的分区选择**（纯逻辑，不调任何接口）

    守的是产品规则（不是调参）：向量库搜得到时，结果**必须**含本地切片、
    联网至多补 `pipeline_config.web_max_slots` 条**且排在本地之后**；只有向量库一条都搜不到时
    才允许纯联网作答（那种情况要标 `web_only`，前端据此挂「内容来自网络」横幅）。

    分数照抄「Brother HAK 180 烫金机长什么样」那一轮的**真实值**：联网新闻
    0.8886~0.6760，而本地那条「HAK 180设备外观示意图」只有 0.3384 ——
    按分数混排它会掉出榜（改前实测本地 0 条），按现在的规则它必须在榜。

    :return: 问题描述列表，空表示通过
    """
    problems = []

    web = [{"source": "web", "score": s, "title": f"新闻{i}"}
           for i, s in enumerate([0.8886, 0.8025, 0.7577, 0.7214, 0.6760], 1)]
    local_low = {"source": "local", "score": 0.3384, "title": "HAK 180设备外观示意图"}
    local_junk = {"source": "local", "score": 0.0059, "title": "(Start) （启动）。"}

    # 1. 本地分再低也必须在榜 —— 规则是「必须有本地」，不是「挑够好的本地」
    picked, web_only = step_3_topk([*web, local_low, local_junk])
    if web_only:
        problems.append("本地有切片却被标成了「纯联网」")
    for must in (local_low, local_junk):
        if must not in picked:
            problems.append(f"本地切片 {must['title']!r} 被联网挤掉了（本地优先没生效）")

    # 2. 联网条数封顶
    n_web = sum(1 for d in picked if d["source"] == "web")
    if n_web > pipeline_config.web_max_slots:
        problems.append(f"联网占了 {n_web} 条，超过上限 {pipeline_config.web_max_slots}")

    # 3. 联网**永远**排在本地之后（这是「挤出榜」的反面）
    srcs = [d["source"] for d in picked]
    if "web" in srcs and "local" in srcs:
        last_local = max(i for i, s in enumerate(srcs) if s == "local")
        first_web = min(i for i, s in enumerate(srcs) if s == "web")
        if first_web < last_local:
            problems.append(f"联网排到了本地前面：{srcs}")

    # 4. 本地一条都没有 → 才允许纯联网，且必须标出来
    only_web, flag = step_3_topk(list(web))
    if not flag:
        problems.append("本地为空时没标出「纯联网」")
    if not only_web:
        problems.append("本地为空时联网结果没被采用")

    # 5. 两边都空 → 空结果，且**不该**标记（否则前端挂一条没内容的横幅）
    empty, flag2 = step_3_topk([])
    if empty or flag2:
        problems.append(f"两边都空时应返回空且不标记，实际 {empty!r} / {flag2!r}")
    return problems


PURE_CHECKS = [
    ("_check_local_priority", _check_local_priority),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_node_rerank_pure(name, fn, assert_passed):
    assert_passed(fn)
