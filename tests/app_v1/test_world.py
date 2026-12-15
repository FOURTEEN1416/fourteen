"""世界域契约测试（05-world.md §8 验收）。

覆盖：先事件后状态、settle 幂等、user_id 隔离、投影无副作用、
离线 24h 有事件、因果可追因、关系双向、日报字段。
每个用例由 conftest.isolated_stores 落到独立 tmp sqlite，不碰 data/ 真实库。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from world import ledger, service  # noqa: E402

# 固定基准时刻：2026-12-13 16:26（北京时间），离线测算不依赖墙钟
NOW = 1797150360


def _user_event(user_id: int, cid: str, *, action: str, cause: str, effect: str,
                loc: str = "home", salience: float = 0.5,
                actors: list[str] | None = None, ts: int = NOW) -> object:
    return service.append_event(
        user_id,
        actors=actors or [f"character:{cid}"],
        witnesses=[f"user:{user_id}"],
        loc=loc,
        action=action,
        cause=cause,
        effect=effect,
        salience=salience,
        source="user" if action == "回复" else "world",
        character_id=cid,
        ts=ts,
    )


def test_append_event_projects_state() -> None:
    """先事件后状态：事件落库后，状态投影反映地点/行动/事由/心情。"""
    uid = 101
    baseline = service.state_of(uid, "shisi").mood
    event = _user_event(
        uid, "shisi", action="改稿", cause="第三稿被打回", effect="心情 -6",
        loc="home",
    )
    state = service.state_of(uid, "shisi")
    assert state.loc == "home"
    assert state.act == "改稿"
    assert state.reason_event_id == event.id
    # 相对基线：负向事件把心情压下去；默认基线偏暖，不要求单次轻度事件转负。
    assert state.mood < baseline

    view = service.now_view(uid, "shisi", now=NOW)
    assert view["cause"]["event_id"] == event.id
    assert view["action"]["text"] == "改稿"


def test_settle_is_idempotent() -> None:
    """settle 幂等：同一时刻重复结算不产生重复事件。"""
    uid = 102
    cid = "shisi"
    _user_event(uid, cid, action="休息", cause="昨夜", effect="休息 +5", ts=NOW - 86400)

    first = service.settle(uid, cid, now=NOW)
    assert len(first) >= 1
    count_after_first = ledger.count_events(uid)

    second = service.settle(uid, cid, now=NOW)
    assert second == []
    assert ledger.count_events(uid) == count_after_first


def test_user_id_isolation() -> None:
    """跨用户隔离：A 的事件不出现在 B 的账本回放里。"""
    _user_event(111, "shisi", action="A 的事", cause="事由甲", effect="心情 +2")
    assert service.recent_events(222, "shisi") == []

    mine = service.recent_events(111, "shisi")
    assert len(mine) == 1
    assert mine[0].user_id == 111


def test_projection_has_no_side_effect() -> None:
    """投影只读：调用 now/life/relations/daily 前后事件行数不变。"""
    uid = 113
    cid = "shisi"
    _user_event(uid, cid, action="看书", cause="午后", effect="心情 +1")
    before = ledger.count_events(uid)

    service.now_view(uid, cid, now=NOW)
    service.life_view(uid, cid)
    service.relation_web(uid, cid)
    service.daily(uid, cid)

    assert ledger.count_events(uid) == before


def test_offline_24h_produces_events() -> None:
    """离线 24h 再开：日报里能看到离线期间落下的事件。"""
    uid = 114
    cid = "shisi"
    _user_event(uid, cid, action="休息", cause="昨晚", effect="休息 +4", ts=NOW - 86400)

    settled = service.settle(uid, cid, now=NOW)
    assert len(settled) >= 1

    report = service.daily(uid, cid, day=ledger.local_day(NOW))
    assert report["day"] == ledger.local_day(NOW)
    assert len(report["mood_curve"]) >= 1
    assert report["key_event_id"] is not None


def test_causal_traceable() -> None:
    """因果可追因：此刻视图的事由事件可经 get_event 取回原文。"""
    uid = 115
    cid = "shisi"
    event = _user_event(
        uid, cid, action="发呆", cause="编辑又退稿", effect="心情 -6 · 话题『改稿』",
    )
    view = service.now_view(uid, cid, now=NOW)
    assert view["cause"]["event_id"] == event.id

    fetched = service.get_event(uid, event.id)
    assert fetched is not None
    assert fetched.cause == "编辑又退稿"
    assert fetched.effect == "心情 -6 · 话题『改稿』"

    # 跨用户取不到同一条事件
    assert service.get_event(999, event.id) is None


def test_relation_edges_bidirectional() -> None:
    """关系双向：共同事件后 A→B 与 B→A 两条边都可读。"""
    uid = 116
    service.append_event(
        uid,
        actors=["character:shisi", "character:linjian"],
        witnesses=[f"user:{uid}"],
        loc="shop",
        action="一起吃了拉面",
        cause="午饭约在一起",
        effect="close +6",
        salience=0.6,
        character_id="shisi",
        ts=NOW,
    )

    web = service.relation_web(uid, "shisi")
    pairs = {(edge["from"], edge["to"]) for edge in web["edges"]}
    assert ("shisi", "linjian") in pairs
    assert ("linjian", "shisi") in pairs

    edge = next(e for e in web["edges"] if e["from"] == "shisi" and e["to"] == "linjian")
    assert edge["shared"] >= 1
    assert edge["last_event_id"]


def test_daily_report_fields() -> None:
    """日报字段齐全：头条 / 地点停留 / 共同人物 / 心情曲线 / 关键事件。"""
    uid = 117
    cid = "shisi"
    service.append_event(
        uid,
        actors=["character:shisi", "character:linjian"],
        witnesses=[f"user:{uid}"],
        loc="cafe",
        action="聊了一下午",
        cause="周末见面",
        effect="心情 +8",
        salience=0.7,
        character_id=cid,
        ts=NOW,
    )

    report = service.daily(uid, cid, day=ledger.local_day(NOW))
    assert report["headline"]
    assert report["places"]
    assert report["places"][0]["minutes"] > 0
    assert any(p["character_id"] == "linjian" for p in report["people"])
    assert report["mood_curve"]
    assert report["key_event_id"]


def test_prompt_block_is_bounded_string() -> None:
    """给 LLM 的世界上下文：纯字符串，不超过 400 字。"""
    uid = 118
    cid = "shisi"
    _user_event(uid, cid, action="改稿", cause="截稿日临近", effect="心情 +2")

    block = service.prompt_block(uid, cid)
    assert isinstance(block, str)
    assert len(block) <= 400
    assert "世界" in block
