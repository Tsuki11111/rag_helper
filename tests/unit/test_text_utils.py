"""文本公共工具：NFKC 大小写折叠与余弦相似度。"""
import pytest

from app.core.text_utils import cosine, nfkc_casefold


def test_nfkc_casefold_normalizes_width_and_case():
    # 全角字母/数字/空格折叠为半角，并转小写
    assert nfkc_casefold("ＨＡＫ　１８０") == "hak 180"
    # casefold 比 lower 更彻底：德语 ß 折叠为 ss
    assert nfkc_casefold("ẞ") == "ss"


def test_cosine_basics():
    # 相同方向 ≈ 1（浮点误差用 approx）；正交为 0
    assert cosine([1.0, 2.0], [1.0, 2.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_degenerate_inputs_return_zero():
    assert cosine([], []) == 0.0
    assert cosine([1.0, 2.0], [1.0]) == 0.0
    assert cosine([0.0, 0.0], [1.0, 2.0]) == 0.0
