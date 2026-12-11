"""2026-12-11 主动线跨 worker 状态刷新 + tick 收敛窗口。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from proactive.ase_engine import ASEEngine
from proactive.ase_hub import ASEHub
from proactive.scheduler import ProactiveScheduler


class _FakeEngine:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.saved = 0
        self.streak = 4
        self.chat_calls = 0

    def set_user_key(self, key):
        self.user_key = key

    def on_chat(self, *args, **kwargs):
        self.chat_calls += 1
        self.streak = 0

    def save_state(self):
        self.saved += 1


def test_hub_on_chat_persists_cleared_streak_immediately(tmp_path):
    """用户开口后必须立刻落盘——不能等 10 分钟批量持久化。"""
    hub = ASEHub(lambda *, user_key, state_path: _FakeEngine(user_key=user_key, state_path=state_path))
    hub._state_dir = tmp_path
    hub.on_chat("2:wxid", "我回来了", "欢迎回来")
    eng = hub.get("2:wxid")
    assert eng.chat_calls == 1
    assert eng.streak == 0
    assert eng.saved == 1, "on_chat 后必须立即 save_state，否则 scheduler 读不到清零"


def test_refresh_adopts_gate_fields_from_newer_disk(tmp_path):
    """scheduler 旧内存 streak=4，磁盘已被聊天 worker 清零 → 回灌应采纳。"""
    eng = object.__new__(ASEEngine)
    eng._state_path = tmp_path / "u.json"
    eng._last_interaction_refresh = 0.0
    eng._last_user_interaction = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
    eng._last_chat_time = eng._last_user_interaction
    eng._last_user_message = ""
    eng.response_rate = 0.0
    eng._unanswered_streak = 4
    eng._replied_since_proactive = False
    eng._last_delivery_time = None
    eng._last_proactive_time = None
    eng._user_key = "2:wxid"

    eng._state_path.write_text(
        json.dumps(
            {
                "last_user_interaction": "2026-12-11T01:00:00+00:00",
                "last_chat_time": "2026-12-11T01:00:00+00:00",
                "unanswered_streak": 0,
                "replied_since_proactive": True,
                "last_delivery_time": "2026-12-11T01:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    assert eng.refresh_interaction_from_disk(force=True) is True
    assert eng._unanswered_streak == 0
    assert eng._replied_since_proactive is True
    assert eng._last_delivery_time is not None


def test_tick_window_parse_and_contains(monkeypatch):
    monkeypatch.setenv("PROACTIVE_TICK_WINDOW", "09:00-22:00")
    sched = object.__new__(ProactiveScheduler)
    assert sched._proactive_tick_window() == (9, 22)
    assert ProactiveScheduler._in_proactive_tick_window((9, 22), 8) is False
    assert ProactiveScheduler._in_proactive_tick_window((9, 22), 9) is True
    assert ProactiveScheduler._in_proactive_tick_window((9, 22), 21) is True
    assert ProactiveScheduler._in_proactive_tick_window((9, 22), 22) is False

    monkeypatch.setenv("PROACTIVE_TICK_WINDOW", "22-6")
    assert sched._proactive_tick_window() == (22, 6)
    assert ProactiveScheduler._in_proactive_tick_window((22, 6), 23) is True
    assert ProactiveScheduler._in_proactive_tick_window((22, 6), 5) is True
    assert ProactiveScheduler._in_proactive_tick_window((22, 6), 12) is False

    monkeypatch.delenv("PROACTIVE_TICK_WINDOW", raising=False)
    assert sched._proactive_tick_window() is None
