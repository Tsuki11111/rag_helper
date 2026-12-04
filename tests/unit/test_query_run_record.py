"""query_runs 记录契约：4 个写入点的字段必须都在 QueryRunRecord 里。"""
import ast
from pathlib import Path
from types import SimpleNamespace

from app.clients.mongo_run_clients import QueryRunRecord, save_query_run
from app.core.logger import logger

MAIN_AGENT = Path(__file__).resolve().parents[2] / "app" / "agent" / "runtime" / "main_agent.py"


def _write_sites() -> list:
    """主 agent 里所有 save_query_run(...) 调用节点（AST，不导入模块）"""
    tree = ast.parse(MAIN_AGENT.read_text(encoding="utf-8"))
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == "save_query_run"
    ]


def test_all_write_sites_declared_in_contract():
    """4 个写入点都直传 dict 字面量，且键都已在契约里声明。"""
    sites = _write_sites()
    assert len(sites) == 4, f"写入点应为 4 处，实为 {len(sites)} 处"
    declared = set(QueryRunRecord.__annotations__)
    for site in sites:
        assert site.args, "save_query_run 必须直接传 dict 字面量"
        assert isinstance(site.args[0], ast.Dict), "save_query_run 的首参应是 dict 字面量"
        keys = {k.value for k in site.args[0].keys if isinstance(k, ast.Constant)}
        assert keys, "写入点的 dict 没有可读的键"
        assert keys <= declared, f"未在契约里声明的字段：{sorted(keys - declared)}"
    # 读写两侧自动补的字段也要在契约里；总字段数钉死，防漏登记
    assert {"datetime", "_id"} <= declared
    assert len(declared) == 28


def test_unknown_key_warns_but_still_writes(monkeypatch):
    """未知键只告警不拒写；已声明字段不告警。"""
    inserted: list = []
    fake_tool = SimpleNamespace(
        collection=SimpleNamespace(insert_one=inserted.append))
    monkeypatch.setattr(
        "app.clients.mongo_run_clients.get_query_run_tool", lambda: fake_tool)

    captured: list = []
    handler = logger.add(
        captured.append, level="WARNING", format="{message}",
        filter=lambda record: "运行记录" in record["message"])
    try:
        save_query_run({"trace_id": "t1", "ts": 1_700_000_000.0, "unknown_key": 1})
        assert inserted, "未知键不该导致整条记录被丢弃"
        assert inserted[-1]["unknown_key"] == 1
        assert inserted[-1]["datetime"], "可读时间没有补上"
        assert any("unknown_key" in str(m) for m in captured), "未知键没有告警"

        before = len(captured)
        save_query_run({"trace_id": "t2", "ts": 1_700_000_001.0})
        assert len(captured) == before, "已声明的字段不该告警"
    finally:
        logger.remove(handler)
