"""app.agent.capabilities.product_kb.domain.outcome 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.domain.outcome as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_outcome_mapping() -> list:
    """
    离线自测：状态 → 结局的映射（纯逻辑，不碰任何服务）

    六种结局各一例，另加两条优先序。这几档一旦判错，评测拿到的就是**错的标签**，
    而且不会有任何报错 —— 报表只会安静地把通过率算错。

    :return: 问题描述列表，空表示通过
    """
    problems = []
    cases = [
        ("认不出产品（带候选返回）",
         {"need_confirm": True, "clarify": {"options": []}, "answer": "", "reranked_docs": []},
         OUTCOME_WAITING_USER),
        ("用户暂停",
         {"cancelled": True, "answer": "", "reranked_docs": [{"source": "local"}]},
         OUTCOME_PAUSED),
        # 审核拒绝必须**先于**「没有参考内容」判：它的 answer 是预设的，
        # 参考切片也是空的，顺序反了就会被误记成 no_match
        ("审核拒绝",
         {"answer": CONTENT_REJECTED_ANSWER, "reranked_docs": []},
         OUTCOME_REJECTED),
        # 输入护栏拦下的同理：不先判就会混进 no_match，而「有人打注入」与「库里没有」是两件事
        ("输入护栏拦下",
         {"answer": INPUT_GUARD_ANSWER, "reranked_docs": []},
         OUTCOME_BLOCKED),
        ("一条参考都没有",
         {"answer": FALLBACK_ANSWER, "reranked_docs": []},
         OUTCOME_NO_MATCH),
        # 依赖不可用不能记成知识缺口：它没有真正检索过
        ("产品资料服务不可用",
         {"answer": SERVICE_UNAVAILABLE_ANSWER, "reranked_docs": []},
         OUTCOME_ERROR),
        ("生成降级成空答案",
         {"answer": "", "reranked_docs": [{"source": "local"}]},
         OUTCOME_ERROR),
        ("正常回答",
         {"answer": "这是一段答案", "reranked_docs": [{"source": "local"}]},
         OUTCOME_ANSWERED),
        # 模型没用预设 sentinel，而是自然语言拒答；有参考也不能记成 answered
        ("自然语言拒答",
         {"answer": "这个问题我没办法帮到您，我是买小购，只回答产品使用相关的问题。",
          "reranked_docs": [{"source": "local"}]},
         OUTCOME_REJECTED),
        ("自然语言拒答（提供信息）",
         {"answer": "这个我没办法提供信息。我是「买小购」客服，主要负责帮您查产品说明书。",
          "reranked_docs": [{"source": "local"}]},
         OUTCOME_REJECTED),
        # 只有联网结果也算「有参考、有答案」—— 判据是 reranked_docs 非空，
        # 不是本地切片非空，否则纯联网那一轮会被误判成 no_match
        ("纯联网作答",
         {"answer": "来自网络的答案", "reranked_docs": [{"source": "web"}]},
         OUTCOME_ANSWERED),
        ("候选返回压过暂停",
         {"need_confirm": True, "cancelled": True, "answer": "",
          "reranked_docs": []},
         OUTCOME_WAITING_USER),
    ]
    for name, state, expect in cases:
        got = judge_outcome(state)
        if got != expect:
            problems.append(f"{name}：期望 {expect}，实得 {got}")

    # 空状态不能把服务炸掉（自测 / 命令行误用时可能传进来）
    try:
        judge_outcome(None)
    except Exception as e:
        problems.append(f"judge_outcome(None) 抛异常：{type(e).__name__}: {e}")
    return problems


PURE_CHECKS = [
    ("_check_outcome_mapping", _check_outcome_mapping),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_outcome_pure(name, fn, assert_passed):
    assert_passed(fn)
