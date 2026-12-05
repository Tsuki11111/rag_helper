"""项目级接线回归用例（从 app/core/regression.py 迁出，2026-12-05 D46）。

这些用例依赖 FastAPI 路由表或仓库文件布局，不适合放单元测试；
保留原 `_check_*` 的「空列表 = 通过」契约。
"""
import pytest


def _iter_routes(router):
    """展开 FastAPI 的 _IncludedRouter（0.141 起 include_router 是惰性挂载）。"""
    for route in getattr(router, "routes", []) or []:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _iter_routes(inner)
        else:
            yield route


def _dependency_names(route) -> set:
    """收集 FastAPI 路由依赖树里的函数名。"""
    names = set()

    def walk(dep) -> None:
        call = getattr(dep, "call", None)
        if call is not None and getattr(call, "__name__", ""):
            names.add(call.__name__)
        for child in getattr(dep, "dependencies", []) or []:
            walk(child)

    walk(route.dependant)
    return names


def _check_admin_guard_wiring() -> list:
    """管理端写接口必须真的挂上 require_admin（helper 写了但没接线等于没做）。"""
    problems = []
    from app.agent.api.query_service import app as query_app
    from app.importing.api import app as import_app

    expected = [
        (query_app, "/eval/cases", "POST"),
        (query_app, "/eval/run", "POST"),
        (query_app, "/eval/jobs/{job_id}/stop", "POST"),
        (import_app, "/upload", "POST"),
        (import_app, "/documents/{file_title}", "DELETE"),
        (import_app, "/knowledge-gaps/draft", "POST"),
        (import_app, "/knowledge-gaps/status", "POST"),
        (import_app, "/knowledge-gaps/publish", "POST"),
    ]
    for app_obj, path, method in expected:
        found = False
        for route in _iter_routes(app_obj):
            if getattr(route, "path", None) != path:
                continue
            if method not in getattr(route, "methods", set()):
                continue
            found = True
            if "require_admin" not in _dependency_names(route):
                problems.append(f"{method} {path} 没挂 require_admin")
        if not found:
            problems.append(f"路由不存在：{method} {path}")
    return problems


def _check_runtime_packaging() -> list:
    """运行镜像：Dockerfile 带 scripts；MinIO 端口默认回环；示例口令不是 minioadmin。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    problems = []
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    env_example = (root / ".env.example").read_text(encoding="utf-8")

    if "scripts.create_collections" in compose and "COPY scripts" not in dockerfile:
        problems.append("Dockerfile 未 COPY scripts，collections-init 会失败")
    for var in ("RAG_MINIO_PORT", "RAG_MINIO_CONSOLE_PORT"):
        line = next((l for l in compose.splitlines() if var in l), "")
        if "127.0.0.1" not in line and "RAG_BIND_HOST" not in line:
            problems.append(f"{var} 没有默认绑定回环地址")
    if "MINIO_ACCESS_KEY=minioadmin" in env_example:
        problems.append(".env.example 仍在使用默认 MinIO 口令 minioadmin")
    return problems


def _check_config_boundary() -> list:
    """业务目录只使用 app/conf 配置对象；启动/CLI/自测例外显式白名单。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    allowed = {
        "app/clients/mongo_user_clients.py",   # ensure 命令的 RAG_AGENT_KEY
        "app/clients/neo4j_clients.py",        # 自测临时开关 NEO4J_ENABLED
        "app/agent/api/grpc_client.py",        # CLI 测试客户端的 ticket
    }
    targets = [
        root / "app/clients",
        root / "app/agent/capabilities",
        root / "app/agent/api",
        root / "app/importing",
    ]
    problems = []
    for base in targets:
        for path in base.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if rel in allowed:
                continue
            text = path.read_text(encoding="utf-8")
            if "os.getenv" in text or "os.environ" in text:
                problems.append(f"{rel} 仍在直接读环境变量")
    return problems


PURE_CHECKS = [
    ("_check_admin_guard_wiring", _check_admin_guard_wiring),
    ("_check_runtime_packaging", _check_runtime_packaging),
    ("_check_config_boundary", _check_config_boundary),
]


@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_project_wiring(name, fn, assert_passed):
    assert_passed(fn)
