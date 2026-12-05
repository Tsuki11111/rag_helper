"""app.lm.lm_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.lm.lm_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


class _FakeTimeout(Exception):
    """名字里带 timeout —— error_policy 会归成 RETRYABLE（测试夹具，D46 迁出）。

    必须定义在模块级：loguru sink 开了 enqueue，函数内定义的类在个别路径下 pickle 不了。
    """


def _check_retry_wired() -> list:
    """
    离线自测：主 agent 的模型调用接上了「暂时性故障重试」

    由来（2026-10-14，qwen→DeepSeek 切换当天）：实测两次「连不上 api.deepseek.com」
    直接让整轮失败 —— 主 agent 的调用走 langgraph 的模型节点，外层没有节点级
    `retry_call` 包着（M4-T1 列过这个目标，当时未落地）。守两件事：

    1. 工厂开关：`retry_transient=True` 给出带重试的客户端、默认不给（RAG 节点在
       调用点已自己包了重试，叠一层会「重试套重试」）
    2. 行为：遇到可重试故障（超时/连接失败）真的重试一次 —— 父类 `_generate` 打桩、
       `time.sleep` 换掉，不碰网络、不真等

    :return: 问题描述列表，空表示通过
    """
    import app.core.retry as retry_module
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    problems = []
    # 显式给 dummy 密钥/端点：本用例不碰 .env、不联网（CI 干净环境也能跑）
    plain = get_llm_client("qwen-plus", retry_transient=False,
                           base_url="http://ci.invalid", api_key="ci-dummy")
    retrying = get_llm_client("qwen-plus", retry_transient=True,
                              base_url="http://ci.invalid", api_key="ci-dummy")
    if type(plain) is not ChatOpenAI or not isinstance(retrying, _RetryingChatOpenAI):
        problems.append(f"工厂开关不对：默认 {type(plain).__name__}、"
                        f"开重试 {type(retrying).__name__}")
        return problems

    calls = {"n": 0}
    real_generate = ChatOpenAI._generate
    real_sleep = retry_module.time.sleep

    def fake_generate(self, messages, stop=None, run_manager=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _FakeTimeout("connect timed out")
        return ChatResult(generations=[ChatGeneration(message=AIMessage("ok"))])

    try:
        ChatOpenAI._generate = fake_generate
        retry_module.time.sleep = lambda s: None
        result = retrying._generate([HumanMessage(content="自测")])
        if calls["n"] != 2:
            problems.append(f"可重试故障没有重试：只调了 {calls['n']} 次（应为 2）")
        if result.generations[0].message.content != "ok":
            problems.append("重试后拿到的结果不对")
    except Exception as e:
        problems.append(f"重试路径抛异常：{type(e).__name__}: {e}")
    finally:
        ChatOpenAI._generate = real_generate
        retry_module.time.sleep = real_sleep
    return problems


PURE_CHECKS = [
    ("_check_retry_wired", _check_retry_wired),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_lm_utils_pure(name, fn, assert_passed):
    assert_passed(fn)
