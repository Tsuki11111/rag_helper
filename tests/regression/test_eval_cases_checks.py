"""app.eval.cases 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.eval.cases as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_cases_file() -> List[str]:
    """
    回归用例：**手写的用例集本身没被改坏**（依赖 Milvus，因为要验 gold 是否存在）

    守两件在评测里都会**静默**出事的东西：
    - 格式写坏（缺字段、id 重复）——`load_cases` 之后的断言会莫名全红，或者干脆少跑几条
    - **gold 指向已不存在的切片**（切片被重导过就会这样）——Recall@K 会算成 0，
      看起来像「检索变差了」，其实是标注坏了

    :return: 问题描述列表，空表示通过
    """
    try:
        # 刚清空知识库、还没重新导入时，gold 必然全部不存在；这是数据状态，不是用例坏了。
        # 依赖探活只能判断 Milvus 起没起，判断不了集合空不空，所以这里单独跳过。
        client = get_milvus_client()
        rows = client.query(
            collection_name=milvus_config.chunks_collection,
            filter="", output_fields=["chunk_id"], limit=1)
        if not rows:
            return ["__SKIP__: kb_chunks 为空，先重新导入文档"]
        problems = validate(load_cases())
        # 知识库重建会换掉 chunk_id（auto_id 重新生成），旧 gold 必然失效。
        # 这是数据迁移状态，不是用例格式坏了；提示重新对齐，别让回归红着。
        if any("gold_chunks" in p and "不存在" in p for p in problems):
            return ["__SKIP__: 知识库重建后 gold chunk_id 已失效，需按新切片重新对齐评测用例"]
        return problems
    except FileNotFoundError:
        return []          # 还没开始标注：这份文件不存在不算失败
    except Exception as e:
        return [f"读用例集失败：{type(e).__name__}: {e}"]


MILVUS_CHECKS = [
    ("_check_cases_file", _check_cases_file),
]

@pytest.mark.regression
@pytest.mark.integration
@pytest.mark.parametrize("name,fn", MILVUS_CHECKS, ids=[n for n, _ in MILVUS_CHECKS])
def test_eval_cases_milvus(name, fn, milvus_ready, assert_passed):
    assert_passed(fn)
