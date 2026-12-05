"""app.lm.bm25_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.lm.bm25_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_bm25_ranking() -> list:
    """离线自测：中文二字切词、型号保留、标题加权、产品过滤、空查询"""
    problems = []
    rows = [
        {"chunk_id": 1, "title": "3.4.1 装入全幅烫金膜盒", "content": "打开上盖，将烫金膜盒装入导轨。", "item_name": "Brother HAK 180 烫金机"},
        {"chunk_id": 2, "title": "1.2 产品简介", "content": "本机为桌面式烫金设备，支持 220V 电压。", "item_name": "Brother HAK 180 烫金机"},
        {"chunk_id": 3, "title": "3.4.2 装入半幅烫金膜盒", "content": "半幅膜盒的安装方式与全幅不同。", "item_name": "Brother HAK 180 烫金机"},
        {"chunk_id": 4, "title": "参数", "content": "GS3104T-PRO 机械键盘的参数。", "item_name": "GANSS GS3104T-PRO 机械键盘"},
    ]
    index = BM25Index(rows)
    hits = index.search("HAK 180 烫金膜盒怎么装入", limit=3)
    if not hits or hits[0]["chunk_id"] not in (1, 3):
        problems.append(f"BM25 未把膜盒章节排到前面：{[h['chunk_id'] for h in hits]}")
    filtered = index.search("GS3104T-PRO 参数", limit=5, item_names=["Brother HAK 180 烫金机"])
    if any(h["entity"]["item_name"] != "Brother HAK 180 烫金机" for h in filtered):
        problems.append("产品名过滤失效，混入了其他产品切片")
    if index.search("", limit=3):
        problems.append("空查询应返回空列表")
    if "gs3104t-pro" not in tokenize("GS3104T-PRO"):
        problems.append("型号 token 未保留")
    return problems


PURE_CHECKS = [
    ("_check_bm25_ranking", _check_bm25_ranking),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_bm25_utils_pure(name, fn, assert_passed):
    assert_passed(fn)
