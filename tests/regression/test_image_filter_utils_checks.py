"""app.utils.image_filter_utils 回归用例（从生产模块迁出，2026-12-05 D46）。

保留原 `_check_*` 的事故注释与「空列表 = 通过」契约；pytest 只负责收集与跳过。
"""
import pytest

import app.utils.image_filter_utils as _mod

globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})


def _check_step_marker_filter() -> list:
    """
    离线自测：步骤序号图的判定（纯逻辑，零依赖）

    正例取自 HAK 180 的真实视觉描述；负例是容易被误伤的有用图片。
    规则一旦放宽到「圆形 + 数字」就会误删操作面板按钮图，必须钉住。
    """
    problems = []

    positives = [
        "蓝色圆形图标内有白色数字“3”，表示操作步骤序号，指示当前为第三步操作。",
        "蓝色圆形图标内含白色数字“1”，为说明书中的章节或步骤编号标识。",
        "蓝色圆形背景中央显示白色数字“7”，为说明书第7页或章节标识图。",
        "图示为编号“1”的蓝色圆形标识，对应步骤中需去除的固定胶带。",
        "图中蓝色圆形内有白色数字“5”，表示操作步骤序号，对应取出烫金膜盒的第5步操作。",
        "蓝色圆形背景中白色数字“5”，可能为说明书中的章节或步骤编号标识。",
    ]
    negatives = [
        "",
        "HAK 180设备外观示意图，展示其主体结构、控制面板及前后纸张输出/输入托盘。",
        "电源开关图标，表示打开或关闭设备电源功能。",
        "图示说明设备面板上三个指示灯：①节省烫金膜（Foil Save）、②盖锁定（Cover Lock）、③错误（Error）。",
        "图示为设备启动按钮，上方标有数字“7”，下方标注“（Start）（启动）”。",
        # 圆形按钮 + 数字，但没有步骤/序号/章节语义 —— 可能是真正有用的控制按钮
        "蓝色圆形按钮，标注数字3，表示温度设置按钮。",
    ]

    for c in positives:
        if not is_meaningless_step_marker(c):
            problems.append(f"步骤序号图漏判：{c!r}")
    for c in negatives:
        if is_meaningless_step_marker(c):
            problems.append(f"有用图片被误判：{c!r}")

    # 尺寸判定：合成最小 PNG / JPEG 头，验证像素解析与小图判定
    import os
    import tempfile

    png = (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
           + struct.pack(">II", 46, 45))
    jpeg = (b"\xff\xd8\xff\xc0" + struct.pack(">H", 17) + b"\x08"
            + struct.pack(">HH", 45, 46)
            + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00")
    with tempfile.TemporaryDirectory() as d:
        tiny = os.path.join(d, "tiny.png")
        fig = os.path.join(d, "fig.png")
        with open(tiny, "wb") as f:
            f.write(png)
        with open(fig, "wb") as f:
            f.write(png[:16] + struct.pack(">II", 415, 520))
        if image_dimensions(tiny) != (46, 45):
            problems.append(f"PNG 尺寸解析不对：{image_dimensions(tiny)!r}")
        if not is_tiny_image(tiny):
            problems.append("46×45 的步骤徽标应判为小图")
        if is_tiny_image(fig):
            problems.append("415×520 的真实插图不应判为小图")
        jpg = os.path.join(d, "badge.jpg")
        with open(jpg, "wb") as f:
            f.write(jpeg)
        if image_dimensions(jpg) != (46, 45):
            problems.append(f"JPEG 尺寸解析不对：{image_dimensions(jpg)!r}")
        if not is_tiny_image(jpg):
            problems.append("46×45 的 JPEG 步骤徽标应判为小图")
        # 小尺寸但体积大：可能是线框图，不能只看尺寸
        heavy = os.path.join(d, "heavy.png")
        with open(heavy, "wb") as f:
            f.write(png[:16] + struct.pack(">II", 100, 100) + b"\0" * 9000)
        if is_tiny_image(heavy):
            problems.append("100×100 但 9KB 的图片不应判为装饰图")

    return problems


PURE_CHECKS = [
    ("_check_step_marker_filter", _check_step_marker_filter),
]

@pytest.mark.regression
@pytest.mark.parametrize("name,fn", PURE_CHECKS, ids=[n for n, _ in PURE_CHECKS])
def test_image_filter_utils_pure(name, fn, assert_passed):
    assert_passed(fn)
