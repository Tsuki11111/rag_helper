"""环境变量解析：app/conf 下各配置模块共用的一份实现。

历史上每个 conf 文件各抄一份 `_int/_num/_bool`，同名函数语义还不一样
（有的夹 >=1，有的原样返回）。这里把两种边界显式化：
- `read_int(name, default)`：原样返回，与 service/storage/policy 的旧行为一致；
- `read_int(name, default, minimum=1)`：夹到下限，调用方自己决定要不要。
"""
import os


def read_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def read_int(name: str, default: int, minimum: int | None = None) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, value) if minimum is not None else value


def read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")
