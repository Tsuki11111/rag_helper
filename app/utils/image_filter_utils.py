"""
图片价值过滤：识别「操作步骤序号 / 装饰性图标」这类无意义图片

来由（2026-10-20 用户反馈）：HAK 180 说明书里有很多蓝色圆形数字徽标（1/2/3…），
视觉模型把它们描述成「蓝色圆形图标内含白色数字“3”，表示操作步骤序号」。
这些图没有信息量，却会进入切片、图片目录，甚至被答案引用成图卡。

判定策略是**宁漏勿错**，只拦同时满足三类的描述：

1. 徽标形态：蓝色圆形 / 蓝色背景 / 圆形图标 / 圆形标识；
2. 数字特征：数字 / 编号；
3. 步骤语义：步骤 / 序号 / 章节 / 「第 N 页(步/章)」。

单独的电源图标、操作面板示意图、部件分解图不会命中 —— 它们没有
「圆形 + 数字 + 步骤」三件套。命中后的处理：

- 导入侧（`node_md_img`）：不上传 MinIO，并从 Markdown 中删除引用；
- 查询侧（`node_answer_output._build_context`）：剥离同类图片链接，
  旧切片无需重导即可生效。
"""
import os
import re
import struct

_WS_RE = re.compile(r"\s+")

# 最长边不超过该值、且文件体积不超过 MAX_DECORATION_BYTES 的图片，
# 视为装饰图 / 步骤徽标 / 小图标。
# HAK 180 实测：步骤徽标 46~62px / 1.3~1.7KB，小图标 87~93px / 1.5~1.7KB，
# 真实插图 273~1453px / 10~170KB。双条件是为了避免误删「小但信息量大」的图
# （例如 100×100 但体积 20KB 的线框图）。
MIN_FIGURE_MAX_SIDE = 120
MAX_DECORATION_BYTES = 8 * 1024


def image_dimensions(path: str) -> tuple | None:
    """
    读取图片像素尺寸（不依赖 Pillow）

    支持 JPEG / PNG / GIF / BMP；WebP 等未支持格式返回 None（保守放行）。
    图片尺寸是**确定性**信号，比让视觉模型描述后再用正则猜要可靠。
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None

    # PNG：签名 8 + 长度 4 + "IHDR" 4，随后是 width/height 各 4 字节
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)

    # GIF：Logical Screen Descriptor 的 width/height（小端）
    if len(data) >= 10 and data[:3] == b"GIF":
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h)

    # BMP：BITMAPINFOHEADER 的 width/height（小端，可能为负）
    if len(data) >= 26 and data[:2] == b"BM":
        w, h = struct.unpack("<ii", data[18:26])
        return abs(int(w)), abs(int(h))

    # JPEG：扫描 SOF 标记；长度/精度之后是 height(2) + width(2)
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return int(w), int(h)
            if marker in (0xD8, 0xD9):
                i += 2
                continue
            if i + 4 > len(data):
                break
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seg_len

    return None


def is_tiny_image(path: str, max_side: int = MIN_FIGURE_MAX_SIDE,
                  max_bytes: int = MAX_DECORATION_BYTES) -> bool:
    """
    小尺寸**且**小体积的图片视为装饰图

    只判尺寸会误删「小但信息量大」的线框图；加文件体积是第二道保险。
    尺寸或体积读不出来时保守放行（宁可多留，不可误删）。
    """
    dims = image_dimensions(path)
    if not dims or max(dims) > max_side:
        return False
    try:
        return os.path.getsize(path) <= max_bytes
    except OSError:
        return False


def is_meaningless_step_marker(caption: str) -> bool:
    """
    判断图片描述是否只是「步骤序号 / 装饰性数字徽标」（纯函数，离线可测）

    :param caption: 视觉模型生成的图片描述（Markdown alt 文本）
    :return: True = 无意义，不应进入知识库图片通道
    """
    text = _WS_RE.sub("", caption or "")
    if not text:
        return False

    if not any(m in text for m in ("蓝色圆形", "蓝色背景", "圆形图标", "圆形标识")):
        return False
    if not any(m in text for m in ("数字", "编号")):
        return False
    if any(m in text for m in ("步骤", "序号", "章节")):
        return True
    # 「第 7 页」「第 3 步」「第 2 章」这类
    return "第" in text and any(unit in text for unit in ("页", "步", "章"))
