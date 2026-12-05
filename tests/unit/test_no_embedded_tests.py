"""生产代码里不得再出现测试代码（D46，2026-12-05）。

- `app/**` 不允许定义 `_check_*` 自测函数；历史用例已迁到 `tests/regression/`。
- `app/**` 的 `if __name__ == "__main__"` 只允许真正的 CLI / 服务入口；
  手工联调脚本在 `scripts/dev/`，自动化测试在 `tests/`。
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 真正的进程入口 / 运维 CLI；新增条目应当是明确的入口，而不是自测块。
ALLOWED_MAIN = {
    "app/agent/api/grpc_client.py",
    "app/agent/api/grpc_service.py",
    "app/agent/runtime/main_agent.py",
    "app/clients/mongo_user_clients.py",
    "app/core/knowledge_gaps.py",
    "app/core/log_query.py",
    "app/entrypoints/agent_grpc.py",
    "app/entrypoints/agent_http.py",
    "app/entrypoints/import_http.py",
    "app/eval/cases.py",
    "app/eval/judge.py",
    "app/utils/init_buckets.py",
}


def _python_files(base: Path):
    return (
        path for path in base.rglob("*.py")
        if "__pycache__" not in path.parts
    )


def _main_blocks(tree: ast.Module) -> list[ast.If]:
    blocks = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
            continue
        names = [n.id for n in ast.walk(node.test) if isinstance(n, ast.Name)]
        if "__name__" in names:
            blocks.append(node)
    return blocks


def test_no_check_functions_in_production():
    offenders = []
    for base in ("app", "scripts"):
        for path in _python_files(ROOT / base):
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore").lstrip("﻿"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name.startswith("_check_"):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}::{node.name}")
    assert not offenders, (
        "生产代码里仍有 `_check_*` 自测函数，请迁到 tests/regression/：\n  "
        + "\n  ".join(offenders)
    )


def test_main_blocks_are_real_entrypoints_only():
    offenders = []
    for path in _python_files(ROOT / "app"):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore").lstrip("﻿"))
        for node in _main_blocks(tree):
            if rel not in ALLOWED_MAIN:
                offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "app/ 里出现了非入口的 `__main__` 自测块，请迁到 scripts/dev/：\n  "
        + "\n  ".join(offenders)
    )
