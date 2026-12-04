"""依赖不可用时的熔断窗口。

四个客户端（Mongo 检查点 / 运行记录 / 用量账本、Redis 任务状态）都需要同一件事：
连接失败后的一段时间内**直接走降级**，不再每次调用都撞一遍连接超时。
之前每个模块各自维护 `_unavailable_until` 时间戳，判断/置位/复位三处重复，
这里收成一个小对象，各模块只持有实例。
"""
from __future__ import annotations

import time


class UnavailableWindow:
    """记录「熔断到什么时候」；窗口期内调用方应快速失败，不重试连接。

    - `is_open()`：当前是否在熔断期（True 表示依赖不可用）
    - `trip()`：记录一次连接失败，从现在起熔断 `seconds` 秒
    - `reset()`：提前结束熔断（依赖恢复或测试用）
    """

    def __init__(self, seconds: float):
        self.seconds = seconds
        self._until = 0.0

    def is_open(self) -> bool:
        return time.time() < self._until

    def trip(self) -> None:
        self._until = time.time() + self.seconds

    def reset(self) -> None:
        self._until = 0.0
