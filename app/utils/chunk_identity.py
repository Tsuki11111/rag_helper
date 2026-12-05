"""切片稳定身份与章节定位字段。

`kb_chunks` 的主键不再是 Milvus 自增 `chunk_id`：自增 id 在重建后全变，评测 gold、
增量更新和去重都无从谈起。这里用「文档 + 章节 + 章节内序号」生成稳定 `chunk_key`。

身份中间量（`doc_id`/`section_id`/`content_hash`）只在函数内计算，**不落盘**：
2026-11-17 精简 schema 时删掉了这些列，因为没有任何读方。

注意：`chunk_id` 仅作为旧接口的兼容数值（仍然是 64 位整数），
新代码应优先使用 `chunk_key` 做稳定引用。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict

# 本模块产出的字段：schema 精简后只剩这 5 个（其余字段来自解析结果）
GENERATED_FIELDS = ("chunk_key", "chunk_id", "section_path", "section_index", "chunk_index")


def _sha1(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def _text(value: Any) -> str:
    return str(value or "").strip()


def build_chunk_fields(chunk: Dict[str, Any], *, ordinal: int = 0) -> Dict[str, Any]:
    """为一条切片生成稳定身份与章节定位字段。

    `ordinal` 是同一章节内的切片序号，用来区分同章节的多个 chunk。
    调用方负责按 `(file_title, parent_title, part)` 递增传入。
    """
    file_title = _text(chunk.get("file_title"))
    parent_title = _text(chunk.get("parent_title")) or _text(chunk.get("title"))
    title = _text(chunk.get("title"))
    part = int(chunk.get("part") or 0)

    doc_id = _sha1(file_title)[:16]
    section_id = _sha1(f"{doc_id}|{parent_title}|{part}")[:16]
    # 优先用切分阶段维护的真实标题层级路径；旧数据/未提供时回退到 parent > title。
    # heading_path 不参与 chunk_key，重导只更新 section_path。
    heading_path = _text(chunk.get("heading_path"))
    section_path = heading_path or (
        parent_title if parent_title == title else f"{parent_title} > {title}")

    # key 不含正文：正文修订后仍保持同一切片身份，便于 upsert。
    chunk_key = _sha1(f"{doc_id}|{section_id}|{ordinal}")[:32]
    legacy_chunk_id = chunk.get("chunk_id")
    try:
        chunk_id = int(legacy_chunk_id) if legacy_chunk_id not in (None, "") else int(chunk_key[:15], 16)
    except (TypeError, ValueError):
        chunk_id = int(chunk_key[:15], 16)

    return {
        "chunk_key": chunk_key,
        "chunk_id": chunk_id,
        "section_path": section_path[:512],
        "section_index": part,
        "chunk_index": ordinal,
    }
