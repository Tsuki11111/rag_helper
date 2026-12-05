"""手工联调脚本：原 app/lm/reranker_utils.py 的 __main__ 自测块（2026-12-05 D46 迁出）。

不参与 pytest / CI；需要真实依赖时按需手动运行。
"""
import app.lm.reranker_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


"""
本地测试：验证重排接口连通性与打分合理性

前置：.env 已配置 OPENAI_API_KEY（或 RERANK_API_KEY）
"""
query = "烫金机怎么设置局部烫金区域"
docs = [
    "打开电源开关，接入220V电源",
    "遇到故障请联系售后",
    "佩戴防护手套后再操作",
    "本机支持局部烫金，范围可在操作面板设置为 50-170mm",
]

logger.info("=" * 70)
logger.info("[测试] 开始验证 DashScope 重排接口")
try:
    got = rerank(query, docs)
    for rank, item in enumerate(got, 1):
        logger.info(
            f"[测试] {rank}. idx={item['index']} score={item['score']:.4f} "
            f"{docs[item['index']][:34]!r}"
        )

    problems = []
    if len(got) != len(docs):
        problems.append(f"返回条数不符：{len(got)} != {len(docs)}")
    elif got[0]["index"] != 3:
        problems.append(
            f"排序不合理：Top1 应为 idx=3（局部烫金范围），实际 idx={got[0]['index']}"
        )
    if any(i["index"] < 0 or i["index"] >= len(docs) for i in got):
        problems.append("返回了越界的 index")

    for p in problems:
        logger.error(f"[测试] [FAIL] {p}")
    if not problems:
        logger.success("[测试] [PASS] 重排接口验证通过")
except Exception as e:
    logger.error(f"[测试] [FAIL] 调用失败：{e}", exc_info=True)
logger.info("=" * 70)
