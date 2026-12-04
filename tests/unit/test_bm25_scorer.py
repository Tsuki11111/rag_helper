"""BM25 打分核心：idf 稀有度、词频饱和与长度归一化。"""
from app.core.bm25 import BM25Scorer


def test_idf_prefers_rare_terms():
    # 10 篇文档：common 出现在 8 篇，rare 只出现在 1 篇，never 一次都没出现
    docs = [["common", f"w{i}"] for i in range(8)] + [["w8"], ["w9"]]
    docs[0].append("rare")
    scorer = BM25Scorer(docs)

    assert scorer.idf("rare") > scorer.idf("common") > 0
    assert scorer.idf("never") == max(
        scorer.idf("never"), scorer.idf("rare"), scorer.idf("common"))


def test_longer_document_scores_lower():
    # 同样命中一个 a，长文档因长度归一化被扣分
    scorer = BM25Scorer([["a"], ["a", "b", "c", "d", "e"]])
    assert scorer.score({"a": 1}, 1, ["a"]) > scorer.score({"a": 1}, 5, ["a"])


def test_term_frequency_saturates():
    # 词频越高分越高，但增长会饱和，不是线性放大
    scorer = BM25Scorer([["a", "a", "a", "a", "a"], ["x"]])
    once = scorer.score({"a": 1}, 5, ["a"])
    five = scorer.score({"a": 5}, 5, ["a"])
    assert five > once
    assert five < 5 * once
