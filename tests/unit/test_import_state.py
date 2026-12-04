"""导入切片形状契约：Chunk 覆盖各阶段的读写字段，节点不越界读键。"""
import ast
import importlib
from pathlib import Path
from typing import List, get_type_hints

import pytest

from app.importing.state import Chunk, ImportGraphState

EXPECTED_FIELDS = {
    # 切分
    "title", "content", "file_title", "parent_title", "part", "heading_path",
    # 产品名
    "item_name",
    # 向量
    "embedding_text", "dense_vector", "sparse_vector",
    # 稳定键
    "chunk_key", "chunk_id", "section_path", "section_index", "chunk_index",
    # 政策
    "policy_key", "policy_title", "section_no", "heading", "version",
}

NODES_DIR = Path(__file__).resolve().parents[2] / "app" / "importing" / "nodes"

# 各节点里指向切片 dict 的局部名字（函数参数 / 循环变量 / 首个元素）。
# 只扫固定的 chunk/usable 会漏掉这些别名里的键——拼错就静默通过。
# 政策节点里的 section 是 Java 详情（sectionNo 不是切片键），不在此列。
_CHUNK_ALIASES = {
    "node_document_split.py": {"section", "sections", "pre_section", "s"},
    "node_dashscope_embedding.py": {"doc", "c", "first", "item"},
    "node_import_milvus.py": {"c", "x"},
    "node_policy_chunks.py": {"first"},
    "node_import_kg.py": {"c"},
}


def test_chunk_covers_all_pipeline_fields():
    assert set(Chunk.__annotations__) == EXPECTED_FIELDS


def test_chunk_fields_are_all_optional():
    # 各节点分阶段填字段，total=False 是前提；改成必填会让合法中间状态在类型检查里报错
    assert Chunk.__required_keys__ == frozenset()
    assert Chunk.__optional_keys__ == frozenset(EXPECTED_FIELDS)


def test_import_state_chunks_are_chunk_list():
    hints = get_type_hints(ImportGraphState)
    assert hints["chunks"] == List[Chunk]


def _read_chunk_keys(path: Path, names: set) -> set:
    """收集 `名字.get("键")` 与 `名字["键"]` 里的字符串键（AST，不执行代码）"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keys = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and isinstance(node.func.value, ast.Name)
                and node.func.value.id in names and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            keys.add(node.args[0].value)
        if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
                and node.value.id in names
                and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)):
            keys.add(node.slice.value)
    return keys


def test_nodes_only_read_declared_chunk_keys():
    """节点读的切片字段必须都在 Chunk 里声明——拼错键名会静默拿到空值。"""
    declared = set(Chunk.__annotations__)
    for path in sorted(NODES_DIR.glob("*.py")):
        names = {"chunk", "usable", "texts_to_embed", "chunks_json_data"}
        names |= _CHUNK_ALIASES.get(path.name, set())
        keys = _read_chunk_keys(path, names)
        assert keys <= declared, (
            f"{path.name} 读了未声明的切片字段：{sorted(keys - declared)}")


@pytest.mark.parametrize("filename,expected", [
    ("node_dashscope_embedding.py", {"embedding_text", "dense_vector", "sparse_vector"}),
    ("node_import_kg.py", {"chunk_id", "parent_title"}),
    ("node_import_milvus.py", {"dense_vector", "file_title"}),
])
def test_alias_scan_reaches_chunk_reads(filename, expected):
    """别名必须真的被扫到：否则这些文件里的拼错键会绕过上面的断言。"""
    names = {"chunk", "usable", "texts_to_embed", "chunks_json_data"}
    names |= _CHUNK_ALIASES.get(filename, set())
    keys = _read_chunk_keys(NODES_DIR / filename, names)
    assert expected <= keys, f"{filename} 别名扫描漏了：{sorted(expected - keys)}"


NODE_MODULES = [
    "app.importing.nodes.node_document_split",
    "app.importing.nodes.node_item_name_recognition",
    "app.importing.nodes.node_dashscope_embedding",
    "app.importing.nodes.node_import_milvus",
    "app.importing.nodes.node_policy_chunks",
    "app.importing.nodes.node_import_policy_milvus",
    "app.importing.nodes.node_import_kg",
]


@pytest.mark.parametrize("module", NODE_MODULES)
def test_node_modules_import(module):
    """这些模块没有 from __future__ import annotations，注解在 def 时求值：
    漏导入 Chunk 会在这里直接 ImportError。"""
    importlib.import_module(module)
