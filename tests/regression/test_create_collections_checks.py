"""scripts.create_collections 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import scripts.create_collections as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_chunks_schema() -> list:
    """回归：kb_chunks 必须是精简后的 12 个字段（多一列就报错）。"""
    client = MilvusClient(uri=milvus_config.milvus_url)
    schema = build_chunks_schema(client, embedding_config.dimension)
    client.close()
    fields = {f.name: f for f in schema.fields}
    problems = []
    expected = {
        "chunk_key", "chunk_id", "file_title", "title", "parent_title", "section_path",
        "section_index", "chunk_index", "content", "item_name",
        "dense_vector", "sparse_vector",
    }
    missing = expected - set(fields)
    if missing:
        problems.append(f"kb_chunks 缺少字段：{sorted(missing)}")
    extra = set(fields) - expected
    if extra:
        problems.append(f"kb_chunks 有多余字段（精简后不该存在）：{sorted(extra)}")
    if not fields.get("chunk_key") or not fields["chunk_key"].is_primary:
        problems.append("kb_chunks 的 chunk_key 必须是主键")
    if fields.get("dense_vector") is None:
        problems.append("kb_chunks 缺少 dense_vector")
    if fields.get("sparse_vector") is None or fields["sparse_vector"].dtype != DataType.SPARSE_FLOAT_VECTOR:
        problems.append(f"kb_chunks 的 sparse_vector 类型不对：{fields.get('sparse_vector')!r}")
    if fields.get("section_index") is not None and fields["section_index"].dtype != DataType.INT32:
        problems.append(f"kb_chunks 的 section_index 类型应为 INT32：{fields['section_index'].dtype!r}")
    if fields.get("chunk_index") is not None and fields["chunk_index"].dtype != DataType.INT32:
        problems.append(f"kb_chunks 的 chunk_index 类型应为 INT32：{fields['chunk_index'].dtype!r}")
    if fields.get("content") is not None and fields["content"].params.get("max_length") != CHUNK_CONTENT_MAX_LENGTH:
        problems.append(
            f"kb_chunks 的 content 长度应为 {CHUNK_CONTENT_MAX_LENGTH}："
            f"{fields['content'].params.get('max_length')!r}"
        )
    return problems


MILVUS_CHECKS = [
    ("_check_chunks_schema", _check_chunks_schema),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MILVUS_CHECKS, ids=[n for n, _ in MILVUS_CHECKS])
def test_create_collections_milvus(name, fn, milvus_ready, assert_passed):
    assert_passed(fn)
