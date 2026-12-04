"""文本归一化的公共小工具：NFKC 大小写折叠与余弦相似度。

原先多处各自手写 `unicodedata.normalize("NFKC", text).casefold()`，
聚类与语义检索各有一份余弦相似度实现。这里只抽这两件**完全相同**的事；
各模块自己的标点/噪声清理规则不同，仍留在各自模块里。
"""
from __future__ import annotations

import math
import unicodedata
from typing import Sequence


def nfkc_casefold(text: str) -> str:
    """全角/半角、大小写归一：NFKC 后再 casefold（比 lower 更彻底，如 ß→ss）。"""
    return unicodedata.normalize("NFKC", text or "").casefold()


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """余弦相似度；空向量、长度不等或任一为零向量时返回 0.0（调用方不必再判）。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
