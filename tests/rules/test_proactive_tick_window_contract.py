"""主动 tick 只在配置窗口内运行。"""

from proactive.scheduler import ProactiveScheduler


def test_window_blocks_night_ticks():
    window = (9, 22)

    assert ProactiveScheduler._in_proactive_tick_window(window, hour=8) is False
    assert ProactiveScheduler._in_proactive_tick_window(window, hour=9) is True
    assert ProactiveScheduler._in_proactive_tick_window(window, hour=21) is True
    assert ProactiveScheduler._in_proactive_tick_window(window, hour=22) is False


def test_window_supports_cross_midnight():
    window = (22, 6)

    assert ProactiveScheduler._in_proactive_tick_window(window, hour=23) is True
    assert ProactiveScheduler._in_proactive_tick_window(window, hour=5) is True
    assert ProactiveScheduler._in_proactive_tick_window(window, hour=12) is False
