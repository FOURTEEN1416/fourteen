"""关系图：角色间有向边（用户与角色的亲密度主值归 shisi，不在此表）。

- A→B 与 B→A 独立；投影时两个方向都要能读出。
- 一起吃饭/被安慰 close +6；争执/被放鸽子 tension +8；共同事件 shared +1。
- 7 天无互动：close -3，tension -4（自然衰减，不写事件）。
"""

from __future__ import annotations

import json
import sqlite3

from world.models import RelationEdge, WorldEvent

_CHAR_PREFIX = "character:"

_COMFORT_WORDS = ("安慰", "陪着", "谢谢", "喜欢", "一起吃饭", "拥抱", "关心", "约")
_CONFLICT_WORDS = ("骂", "吵", "放鸽子", "冷落", "争执", "冷落", "不理")

_SEVEN_DAYS = 7 * 86400


def _character_ids(event: WorldEvent) -> list[str]:
    """事件里出现的角色 id（去掉前缀，去重保序）。"""
    seen: list[str] = []
    for speaker in tuple(event.actors) + tuple(event.witnesses):
        if speaker.startswith(_CHAR_PREFIX):
            cid = speaker[len(_CHAR_PREFIX):]
            if cid and cid not in seen:
                seen.append(cid)
    return seen


def _row_to_edge(row: sqlite3.Row) -> RelationEdge:
    edge = RelationEdge(
        from_id=str(row["from_id"]),
        to_id=str(row["to_id"]),
        close=float(row["close"]),
        tension=float(row["tension"]),
        shared=int(row["shared"]),
        last_event_id=(row["last_event_id"] or None),
        last_ts=int(row["last_ts"]),
    )
    try:
        samples = json.loads(row["samples"] or "[]")
        if isinstance(samples, list):
            edge.samples = samples[-5:]
    except (TypeError, ValueError):
        edge.samples = []
    return edge


def load_edges(user_id: int) -> list[RelationEdge]:
    """该用户账本下全部有向边。"""
    from world.store import connection

    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM world_relation WHERE user_id=? ORDER BY from_id, to_id",
            (int(user_id),),
        ).fetchall()
    return [_row_to_edge(row) for row in rows]


def _upsert_edge(
    conn: sqlite3.Connection,
    user_id: int,
    edge: RelationEdge,
) -> None:
    conn.execute(
        "INSERT INTO world_relation "
        "(user_id, from_id, to_id, close, tension, shared, last_event_id, last_ts, samples) "
        "VALUES (:user_id, :from_id, :to_id, :close, :tension, :shared, :last_event_id, "
        ":last_ts, :samples) "
        "ON CONFLICT(user_id, from_id, to_id) DO UPDATE SET "
        "close=excluded.close, tension=excluded.tension, shared=excluded.shared, "
        "last_event_id=excluded.last_event_id, last_ts=excluded.last_ts, "
        "samples=excluded.samples",
        {
            "user_id": int(user_id),
            "from_id": edge.from_id,
            "to_id": edge.to_id,
            "close": round(edge.close, 2),
            "tension": round(edge.tension, 2),
            "shared": int(edge.shared),
            "last_event_id": edge.last_event_id,
            "last_ts": int(edge.last_ts),
            "samples": json.dumps(edge.samples, ensure_ascii=False),
        },
    )


def apply_event(conn: sqlite3.Connection, user_id: int, event: WorldEvent) -> None:
    """共同事件 → 更新角色间双向边。单人事件不落边。"""
    parties = _character_ids(event)
    if len(parties) < 2:
        return

    text = f"{event.action} {event.effect}"
    comfort = any(word in text for word in _COMFORT_WORDS)
    conflict = any(word in text for word in _CONFLICT_WORDS)

    for _idx, from_id in enumerate(parties):
        for to_id in parties:
            if from_id == to_id:
                continue
            existing = conn.execute(
                "SELECT * FROM world_relation WHERE user_id=? AND from_id=? AND to_id=?",
                (int(user_id), from_id, to_id),
            ).fetchone()
            edge = _row_to_edge(existing) if existing else RelationEdge(
                from_id=from_id, to_id=to_id,
            )
            edge.shared += 1
            if comfort:
                edge.close = min(100.0, edge.close + 6.0)
            if conflict:
                edge.tension = min(100.0, edge.tension + 8.0)
            edge.last_event_id = event.id
            edge.last_ts = event.ts
            edge.samples.append({"ts": event.ts, "text": event.action, "event_id": event.id})
            edge.samples = edge.samples[-5:]
            _upsert_edge(conn, user_id, edge)


def apply_decay(conn: sqlite3.Connection, user_id: int, now: int) -> None:
    """7 天无互动的边做自然衰减（不写事件）。"""
    rows = conn.execute(
        "SELECT * FROM world_relation WHERE user_id=?",
        (int(user_id),),
    ).fetchall()
    for row in rows:
        edge = _row_to_edge(row)
        if now - edge.last_ts > _SEVEN_DAYS:
            edge.close = max(0.0, edge.close - 3.0)
            edge.tension = max(0.0, edge.tension - 4.0)
            _upsert_edge(conn, user_id, edge)
