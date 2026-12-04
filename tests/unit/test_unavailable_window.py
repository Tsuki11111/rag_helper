"""依赖熔断窗口：初始关闭、失败后置位、到期自动关闭、手动复位。"""
import app.core.unavailable_window as window_module
from app.core.unavailable_window import UnavailableWindow


def test_starts_closed():
    assert not UnavailableWindow(60).is_open()


def test_trip_opens_until_expiry(monkeypatch):
    # 用可控时钟验证「到期后自动关闭」，不真的 sleep
    now = [1000.0]
    monkeypatch.setattr(window_module.time, "time", lambda: now[0])

    window = UnavailableWindow(60)
    window.trip()
    assert window.is_open()

    now[0] = 1059.9
    assert window.is_open()

    now[0] = 1060.0
    assert not window.is_open()


def test_reset_closes_early():
    window = UnavailableWindow(60)
    window.trip()
    window.reset()
    assert not window.is_open()
