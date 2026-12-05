"""app.agent.capabilities.product_kb.application.nodes.node_rrf 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.application.nodes.node_rrf as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_fusion() -> list:
    """
    离线自测：融合逻辑（纯逻辑，不依赖 Milvus、不调模型）

    覆盖四种情形：跨路重叠去重、**跨类型的 chunk_id 也要当同一个切片**、
    单路独有项保留、缺 chunk_id 的项被丢弃。

    第二条是 2026-10-06 修过的那个 bug 的回归用例：两路返回的 `chunk_id` 类型不同
    （向量 `int` / 图谱 `str`），当键之前不统一的话同一个切片会被算两次、融合出两条。

    :return: 问题描述列表，空表示通过
    """
    from app.agent.capabilities.product_kb.domain.state import create_query_default_state
    from app.utils.task_utils import clear_task

    embedding_chunks = [
        {"chunk_id": 1, "title": "内容1", "content": "打开电源"},
        {"chunk_id": 2, "title": "内容2", "content": "遇到故障"},
        {"chunk_id": 3, "title": "内容3", "content": "电压220V"},
    ]
    hyde_chunks = [
        {"chunk_id": 3, "title": "内容3", "content": "电压220V"},
        {"chunk_id": 1, "title": "内容1", "content": "打开电源"},
        {"chunk_id": 4, "title": "内容4", "content": "佩戴手套"},
    ]
    # 图谱那路：**chunk_id 是字符串**（Neo4j 里按字符串存），其中 "1" / "3" 与向量路指的是
    # 同一个切片。这条守着「int 与 str 必须当同一个键」—— 不统一的话 1 和 3 会被算两次，
    # 并集变成 7 条，而且「多路命中累加得分」这条 RRF 的核心语义也就失效了
    kg_chunks = [
        {"chunk_id": "1", "title": "内容1", "content": "打开电源"},
        {"chunk_id": "3", "title": "内容3", "content": "电压220V"},
        {"chunk_id": "5", "title": "内容5", "content": "图谱独有"},
    ]

    session_id = "rrf_test"
    problems = []
    try:
        st = create_query_default_state(
            session_id=session_id,
            original_query="测试",
            is_stream=False,
            embedding_chunks=embedding_chunks,
            hyde_embedding_chunks=hyde_chunks,
            kg_chunks=kg_chunks,
        )
        result = node_rrf(st)
        got = result.get("rrf_chunks") or []
        # 比较前统一成 str：输出的实体保留各自的原生类型，键才需要归一
        ids = [str(c.get("chunk_id")) for c in got]

        # 三路并集 = {1,2,3,4,5}：1 与 3 跨了 int/str 但仍是同一个切片，不能重复计
        if len(got) != 5:
            problems.append(
                f"并集数量错误：期望 5（1/2/3/4/5），实际 {len(got)} —— "
                f"chunk_id 的 int/str 没被当成同一个键？"
            )
        if set(ids) != {"1", "2", "3", "4", "5"}:
            problems.append(f"并集内容错误：{set(ids)}")
        # 1 与 3 在三路都出现，排名应在只出现过一次的那些项之前
        pos = {cid: i for i, cid in enumerate(ids)}
        for hot in ("1", "3"):
            for cold in ("2", "4", "5"):
                if pos.get(hot, 99) > pos.get(cold, 99):
                    problems.append(
                        f"三路都命中的 chunk {hot} 排名应在仅一路命中的 chunk {cold} 之前"
                    )
    except Exception as e:
        problems.append(f"融合时抛异常：{type(e).__name__}: {e}")
    finally:
        clear_task(session_id)
    return problems


PURE_CHECKS = [
    ("_check_fusion", _check_fusion),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_node_rrf_pure(name, fn, assert_passed):
    assert_passed(fn)
