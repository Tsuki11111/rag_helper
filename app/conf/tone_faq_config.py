"""客服话术库配置。"""
import os

from dotenv import load_dotenv

from app.conf.env import read_float, read_int

load_dotenv()


def _int(name: str, default: int) -> int:
    return read_int(name, default)


def _num(name: str, default: float) -> float:
    return read_float(name, default)


class ToneFaqConfig:
    def __init__(self):
        self.collection_name = os.getenv("TONE_FAQ_COLLECTION", "kb_tone_faq")
        self.default_top_k = _int("TONE_FAQ_DEFAULT_TOP_K", 3)
        self.max_top_k = max(self.default_top_k, _int("TONE_FAQ_MAX_TOP_K", 5))
        self.min_score = _num("TONE_FAQ_MIN_SCORE", 0.30)


tone_faq_config = ToneFaqConfig()
