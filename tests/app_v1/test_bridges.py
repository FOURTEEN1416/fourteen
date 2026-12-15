"""B4/B5 桥接模块契约测试。

覆盖：
- 记忆阈值边界（0.54 不写 / 0.56 写）、写入口抛错不抛主链异常、作用域携带 user_id 与 character_id；
- 话题候选只返回到期项、无候选 pick_one 返回 None、pick_one 选最早到期、跨用户不串。

话题库由用例夹具重定向到 tmp sqlite，不碰 data/ 真实库。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from world import memory_bridge, proactive_bridge  # noqa: E402

NOW = datetime(2026, 12, 13, 8, 26, 0, tzinfo=timezone.utc)
NOW_EPOCH = NOW.timestamp()


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _event(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "evt_test",
        "ts": int(NOW_EPOCH),
        "day": "2026-12-13",
        "action": "改稿",
        "cause": "第三稿被打回",
        "effect": "心情 -6",
        "loc": "home",
        "salience": 0.6,
        "visibility": "private",
        "source": "world",
    }
    base.update(overrides)
    return base


class _FakeEpisodic:
    """打桩情景记忆入口：记录调用参数，可按要求抛错。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def store_episode(
        self,
        messages: list[dict[str, Any]],
        summary: str = "",
        importance: float = 0.5,
        session_id: str = "",
        character_id: str = "",
    ) -> str:
        if self.fail:
            raise RuntimeError("backend down")
        self.calls.append({
            "messages": messages,
            "summary": summary,
            "importance": importance,
            "session_id": session_id,
            "character_id": character_id,
        })
        return "ep_fake"


class _FakeMemoryService:
    def __init__(self, episodic: _FakeEpisodic) -> None:
        self.episodic = episodic


@pytest.fixture
def fake_memory(monkeypatch: pytest.MonkeyPatch) -> _FakeEpisodic:
    episodic = _FakeEpisodic()
    service = _FakeMemoryService(episodic)
    monkeypatch.setattr(memory_bridge, "_resolve_memory_service", lambda: service)
    return episodic


@pytest.fixture
def isolated_topic_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """话题状态库重定向到 tmp sqlite，并建好表结构。"""
    from utils import topic_state

    db_path = tmp_path / "topic_state.sqlite3"
    monkeypatch.setattr(topic_state, "_DB_PATH", db_path, raising=True)
    conn = topic_state._connect(ensure_schema=True)
    yield conn
    conn.close()


def _seed_parked(
    conn: Any,
    *,
    session_key: str,
    cid: str,
    topic_id: str,
    title: str,
    summary: str,
    last_active_at: datetime,
    expires_at: datetime,
) -> None:
    conn.execute(
        "INSERT INTO topic_state (session_key, character_id, topic_id, title, summary, status, "
        "salience, mention_count, turn_count, anchors, idle_turns, recall_count, last_recalled_at, "
        "followup_count, last_followup_at, last_active_at, created_at, updated_at, expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            session_key, cid, topic_id, title, summary, "parked", 0.6, 1, 1, "[]", 0, 0, "",
            0, "", _ts(last_active_at), _ts(NOW), _ts(NOW), _ts(expires_at),
        ),
    )


# ---------- 记忆桥接 ----------


def test_salience_below_threshold_not_written(fake_memory: _FakeEpisodic) -> None:
    """0.54 低于阈值：不落盘，写入口零调用。"""
    ok = memory_bridge.write_event_memory(1, "shisi", _event(salience=0.54))
    assert ok is False
    assert fake_memory.calls == []


def test_salience_above_threshold_written(fake_memory: _FakeEpisodic) -> None:
    """0.56 达到阈值：写入情景记忆，作用域与角色归属齐全。"""
    ok = memory_bridge.write_event_memory(1, "shisi", _event(salience=0.56))
    assert ok is True
    assert len(fake_memory.calls) == 1
    call = fake_memory.calls[0]
    assert call["session_id"] == "character:1:shisi"
    assert call["character_id"] == "shisi"
    assert call["importance"] == pytest.approx(0.56)
    assert call["messages"][0]["content"]


def test_memory_write_failure_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    """写入口抛错：返回 False，异常不穿出主链。"""
    episodic = _FakeEpisodic(fail=True)
    service = _FakeMemoryService(episodic)
    monkeypatch.setattr(memory_bridge, "_resolve_memory_service", lambda: service)

    ok = memory_bridge.write_event_memory(1, "shisi", _event(salience=0.8))
    assert ok is False


def test_memory_scope_isolated_per_user_and_character(fake_memory: _FakeEpisodic) -> None:
    """作用域键携带 user_id 与 character_id，跨用户 / 跨角色不串。"""
    memory_bridge.write_event_memory(1, "shisi", _event(salience=0.7))
    memory_bridge.write_event_memory(2, "linjian", _event(salience=0.7))

    scopes = [call["session_id"] for call in fake_memory.calls]
    assert scopes == ["character:1:shisi", "character:2:linjian"]
    assert [call["character_id"] for call in fake_memory.calls] == ["shisi", "linjian"]


# ---------- 话题桥接 ----------


def test_due_topics_only_due(isolated_topic_db: Any) -> None:
    """只返回到期项：到期计划 + 冷却结束的 parked 入选；未来计划与过期 parked 排除。"""
    from utils import topic_state

    key_due = "character:1:shisi"
    key_future = "character:3:shisi"

    # 到期计划：两小时前规划，等待 0 分钟
    topic_state.save_next_plan(
        key_due, "shisi", topic="改稿", intent="聊聊第三稿",
        wait_minutes=0, planned_at=NOW - timedelta(hours=2),
    )
    # 未来计划：三小时后才到期
    topic_state.save_next_plan(
        key_future, "shisi", topic="周末安排", intent="周末去哪玩",
        wait_minutes=180, planned_at=NOW,
    )
    # 冷却结束、仍在有效期内的 parked
    _seed_parked(
        isolated_topic_db, session_key=key_due, cid="shisi", topic_id="tp_old",
        title="上次聊的电影", summary="那部科幻片的续集",
        last_active_at=NOW - timedelta(hours=12), expires_at=NOW + timedelta(hours=24),
    )
    # 已过期的 parked：不得召回
    _seed_parked(
        isolated_topic_db, session_key=key_due, cid="shisi", topic_id="tp_expired",
        title="过期话题", summary="已过期",
        last_active_at=NOW - timedelta(hours=30), expires_at=NOW - timedelta(hours=1),
    )

    candidates = proactive_bridge.due_topics(1, "shisi", now=NOW_EPOCH)
    topics = [item["topic"] for item in candidates]
    texts = [item["text"] for item in candidates]

    assert "改稿" in topics
    assert "上次聊的电影" in topics
    assert "周末安排" not in topics
    assert "过期话题" not in topics
    assert "聊聊第三稿" in texts
    for item in candidates:
        assert set(item) >= {"topic", "due_at", "text"}


def test_pick_one_none_when_no_candidates(isolated_topic_db: Any) -> None:
    """空库无候选：pick_one 返回 None。"""
    assert proactive_bridge.due_topics(1, "shisi", now=NOW_EPOCH) == []
    assert proactive_bridge.pick_one(1, "shisi", now=NOW_EPOCH) is None


def test_pick_one_picks_earliest_due(isolated_topic_db: Any) -> None:
    """pick_one 选到期时间最早的候选（最久未提及的 parked 优先）。"""
    key = "character:1:shisi"
    _seed_parked(
        isolated_topic_db, session_key=key, cid="shisi", topic_id="tp_a",
        title="最早话题", summary="十二小时前",
        last_active_at=NOW - timedelta(hours=12), expires_at=NOW + timedelta(hours=24),
    )
    _seed_parked(
        isolated_topic_db, session_key=key, cid="shisi", topic_id="tp_b",
        title="最近话题", summary="八小时前",
        last_active_at=NOW - timedelta(hours=8), expires_at=NOW + timedelta(hours=24),
    )

    picked = proactive_bridge.pick_one(1, "shisi", now=NOW_EPOCH)
    assert picked is not None
    assert picked["topic"] == "最早话题"


def test_cross_user_isolation(isolated_topic_db: Any) -> None:
    """跨用户不串：用户 1 的候选不出现在用户 2 的列表里。"""
    from utils import topic_state

    key_a = "character:1:shisi"
    topic_state.save_next_plan(
        key_a, "shisi", topic="改稿", intent="聊聊第三稿",
        wait_minutes=0, planned_at=NOW - timedelta(hours=2),
    )
    _seed_parked(
        isolated_topic_db, session_key=key_a, cid="shisi", topic_id="tp_a",
        title="A 的话题", summary="仅 A 可见",
        last_active_at=NOW - timedelta(hours=12), expires_at=NOW + timedelta(hours=24),
    )

    assert proactive_bridge.due_topics(2, "shisi", now=NOW_EPOCH) == []
    assert proactive_bridge.pick_one(2, "shisi", now=NOW_EPOCH) is None

    mine = proactive_bridge.due_topics(1, "shisi", now=NOW_EPOCH)
    assert len(mine) == 2
