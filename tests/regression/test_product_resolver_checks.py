"""app.agent.capabilities.product_kb.application.product_resolver 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.agent.capabilities.product_kb.application.product_resolver as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_product_resolver() -> list:
    """离线自测：别名/型号/部件/变体/未知产品；不依赖 Milvus。"""
    hak = ProductEntry(
        "Brother HAK 180 烫金机", "hak180使用说明书",
        aliases=("HAK 180", "HAK180", "烫金机"), models=("hak180",),
        variants=("全幅", "半幅"), category="烫金机")
    z35 = ProductEntry(
        "联想 Z35 打印机", "z35使用说明书",
        aliases=("联想 Z35", "Z35"), models=("z35",), category="打印机")
    meter = ProductEntry(
        "万用表RS-12", "万用表使用说明",
        aliases=("万用表", "RS-12", "RS12"), models=("rs12",), category="万用表")
    hl = ProductEntry(
        "Brother HL-3040CN 网络打印机", "hl3040网络说明书",
        aliases=("HL-3040CN", "HL-3070CW", "3040CN", "3070CW"),
        models=("hl3040cn", "hl3070cw"),
        model_names=("HL-3040CN", "HL-3070CW"),
        manual_id="hl3040网络说明书", category="打印机")
    resolver = ProductResolver(
        [hak, z35, meter, hl],
        parts={"烫金膜盒": {"product": "Brother HAK 180 烫金机", "variants": ["全幅", "半幅"]}},
    )
    problems = []

    def expect(query: str, status: str, name: str = "", needs_variant: bool = False,
               context: str = "", target: str = ""):
        got = resolver.resolve(query, context=context)
        if got.get("status") != status:
            problems.append(f"{query!r} 期望 {status}，实得 {got.get('status')} ({got})")
            return
        if name and got.get("item_names") != [name]:
            problems.append(f"{query!r} 期望产品 {name}，实得 {got.get('item_names')}")
        if target and got.get("target_model") != target:
            problems.append(f"{query!r} 期望型号 {target}，实得 {got.get('target_model')}")
        if needs_variant and not got.get("needs_variant"):
            problems.append(f"{query!r} 应标记 needs_variant")

    expect("HAK180 怎么安装", "confirmed", hak.item_name)
    expect("联想 Z35 卡纸了", "confirmed", z35.item_name)
    expect("万用表怎么测电压", "confirmed", meter.item_name)
    expect("HL-3040CN 怎么设置操作面板", "confirmed", hl.item_name, target="HL-3040CN")
    expect("HL-3070CW 怎么设置操作面板", "confirmed", hl.item_name, target="HL-3070CW")
    expect("烫金膜盒怎么安装", "confirmed", hak.item_name, needs_variant=True)
    expect("全幅烫金膜盒怎么安装", "confirmed", hak.item_name)
    expect("全幅", "confirmed", hak.item_name, context="烫金膜盒怎么安装")
    for answer in ("是全幅的", "我要半幅", "我用的全幅"):
        got = resolver.resolve(answer, context="烫金膜盒怎么安装")
        if got.get("status") != "confirmed" or got.get("needs_variant"):
            problems.append(f"规格回答没有被识别为已确认：{answer!r} -> {got!r}")
        if not got.get("variant"):
            problems.append(f"规格回答没有提取 variant：{answer!r} -> {got!r}")
    expect("打印质量不清晰怎么办", "none")
    expect("小米15怎么开机", "none")
    expect("vivo手机怎么一键截屏", "none")
    return problems


PURE_CHECKS = [
    ("_check_product_resolver", _check_product_resolver),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_product_resolver_pure(name, fn, assert_passed):
    assert_passed(fn)
