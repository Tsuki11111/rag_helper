"""BM25 打分核心：语料统计与打分公式只保留这一份。

项目里有两处 BM25 打分，语料完全不同，但公式一模一样：
- `app/lm/bm25_utils.py`：知识库切片的检索索引（带缓存、产品过滤、Milvus 输出结构）
- `product_resolver.py`：产品目录的候选排序（几十到几百个条目）

所以这里只抽「统计 + 打分」这一层，切词（tokenize）、过滤与输出结构留在各自模块。
纯标准库实现，供离线测试与两处调用方共用。
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Iterable, Mapping

# BM25 Okapi 的常用默认参数：k1 控制词频饱和速度，b 控制文档长度归一化强度
DEFAULT_K1 = 1.5
DEFAULT_B = 0.75


class BM25Scorer:
    """语料级统计（df / 文档数 / 平均长度）与单文档打分；不持有文档本身。

    用法：先用**全部文档的切词结果**构造一次（统计 df 与 avgdl），
    之后对每个文档传它的词频表和长度即可打分。
    """

    def __init__(self, tokenized_docs: Iterable[list[str]],
                 k1: float = DEFAULT_K1, b: float = DEFAULT_B):
        self.k1 = k1
        self.b = b
        # df：每个词出现在多少个文档里（同一文档内重复出现只算一次）
        self.df: Counter = Counter()
        lengths: list[int] = []
        for tokens in tokenized_docs:
            lengths.append(len(tokens))
            self.df.update(set(tokens))
        self.n = len(lengths)
        self.avgdl = sum(lengths) / self.n if self.n else 0.0

    def idf(self, term: str) -> float:
        """平滑 IDF：词越稀有分值越高；用 +1 保证非负，避免常见的词得负分"""
        df = self.df.get(term, 0)
        return math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))

    def score(self, term_freq: Mapping[str, int], doc_length: int,
              query_terms: Iterable[str]) -> float:
        """单个文档对查询词列表的 BM25 得分。

        :param term_freq: 该文档的词 -> 出现次数
        :param doc_length: 该文档的总词数
        :param query_terms: 查询词项（调用方负责去重，重复词会线性放大权重）
        """
        # 长度归一化项：文档比平均长度长则惩罚，短则加权
        norm = self.k1 * (1.0 - self.b + self.b * doc_length / (self.avgdl or 1.0))
        total = 0.0
        for term in query_terms:
            tf = term_freq.get(term, 0)
            if not tf:
                continue
            # 词频饱和：tf 再大，得分也趋近于 idf * (k1 + 1)
            total += self.idf(term) * tf * (self.k1 + 1.0) / (tf + norm)
        return total
