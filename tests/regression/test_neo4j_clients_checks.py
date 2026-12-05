"""app.clients.neo4j_clients 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import os

import pytest

import app.clients.neo4j_clients as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_neo4j_switch() -> list:
    """回归：NEO4J_ENABLED 默认关闭时，所有图谱入口都短路且不建连。"""
    problems = []
    old = os.environ.get("NEO4J_ENABLED")
    try:
        os.environ.pop("NEO4J_ENABLED", None)
        if neo4j_enabled():
            problems.append("未设置 NEO4J_ENABLED 时不应默认开启")
        if is_neo4j_available():
            problems.append("关闭状态下 is_neo4j_available() 应返回 False")
        try:
            get_neo4j_driver()
            problems.append("关闭状态下仍能拿到 Neo4j 驱动")
        except RuntimeError:
            pass
        if query_kg_chunks(["测试产品"], "怎么安装"):
            problems.append("关闭状态下图谱检索应返回空列表")
        if count_graph_by_file_titles(["测试文档"]):
            problems.append("关闭状态下图谱统计应返回空字典")
        if read_doc_graph("测试文档").get("available"):
            problems.append("关闭状态下图谱可视化应返回不可用")
        deleted = delete_doc_graph("测试文档")
        if not deleted.get("ok") or not deleted.get("disabled"):
            problems.append(f"关闭状态下撤回图谱应是 no-op 成功：{deleted!r}")
        written = write_doc_graph("测试文档", "测试产品", [], [], [], [])
        if written.get("ok") or not written.get("disabled"):
            problems.append(f"关闭状态下图谱写入不应真正执行：{written!r}")

        os.environ["NEO4J_ENABLED"] = "true"
        if not neo4j_enabled():
            problems.append("显式设置 NEO4J_ENABLED=true 后应开启")
    finally:
        if old is None:
            os.environ.pop("NEO4J_ENABLED", None)
        else:
            os.environ["NEO4J_ENABLED"] = old
    return problems


PURE_CHECKS = [
    ("_check_neo4j_switch", _check_neo4j_switch),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_neo4j_clients_pure(name, fn, assert_passed):
    assert_passed(fn)
