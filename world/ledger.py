"""账本：事件只 append，读取全部带 WHERE user_id=?。

事件是世界的唯一事实来源；状态、关系、话题都是事件的投影。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from utils.local_time import now_local
from world import models
from world.models import WorldEvent, new_event_id
from world.store import connection

_BEIJING = timezone(timedelta(hours=8))


def epoch_now() -> int:
    """当前 epoch 秒（UTC 口径存库，day 按北京时间切分）。"""
    return int(now_local().timestamp())


def local_day(ts: int) -> str:
    """epoch 秒 → Asia/Shanghai 的 YYYY-MM-DD。"""
    return datetime.fromtimestamp(ts, tz=_BEIJING).strftime("%Y-%m-%d")


def _coerce_list(items: Iterable[Any] | None) -> tuple[str, ...]:
    if not items:
        return ()
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text:
            out.append(text)
    return tuple(out)


def _ensure_turn_id_column(conn: sqlite3.Connection) -> None:
    """老库补 turn_id 列（幂等）：新库由 store.py schema 直接建出。"""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(world_event)")}
    if "turn_id" not in cols:
        conn.execute("ALTER TABLE world_event ADD COLUMN turn_id TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_evt_turn "
            "ON world_event(user_id, character_id, turn_id)"
        )


def find_by_turn(
    user_id: int,
    character_id: str | None,
    turn_id: str,
) -> WorldEvent | None:
    """按 (user_id, character_id, turn_id) 取既有事件；未命中返回 None。"""
    if not str(turn_id or "").strip():
        return None
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM world_event WHERE user_id=? AND character_id IS ? AND turn_id=? "
            "ORDER BY ts DESC, id DESC LIMIT 1",
            (int(user_id), str(character_id) if character_id else None, str(turn_id)),
        ).fetchone()
    return WorldEvent.from_row(row) if row is not None else None


def append_event(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    actors: Iterable[Any] = (),
    witnesses: Iterable[Any] = (),
    loc: str,
    action: str,
    cause: str,
    effect: str,
    salience: float,
    visibility: str = "private",
    source: str = "world",
    character_id: str | None = None,
    room_id: str | None = None,
    turn_id: str | None = None,
    ts: int | None = None,
) -> WorldEvent:
    """写入一条事件（append-only）。

    校验：cause/effect 非空；visibility/source 命中枚举；salience 钳到 0..1。
    不在这里改状态——状态由 state.apply_event 投影。
    """
    if not str(cause or "").strip() or not str(effect or "").strip():
        raise ValueError("事件必须携带 cause 与 effect")
    if visibility not in models.VISIBILITIES:
        raise ValueError(f"未知 visibility: {visibility}")
    if source not in models.SOURCES:
        raise ValueError(f"未知 source: {source}")

    _ensure_turn_id_column(conn)
    ts = int(ts) if ts is not None else epoch_now()
    event = WorldEvent(
        id=new_event_id(),
        user_id=int(user_id),
        ts=ts,
        day=local_day(ts),
        actors=_coerce_list(actors),
        witnesses=_coerce_list(witnesses),
        loc=str(loc or "").strip() or "home",
        action=str(action or "").strip(),
        cause=str(cause).strip(),
        effect=str(effect).strip(),
        salience=max(0.0, min(1.0, float(salience))),
        visibility=visibility,
        source=source,
        character_id=(str(character_id) if character_id else None),
        room_id=(str(room_id) if room_id else None),
        turn_id=(str(turn_id) if turn_id else None),
    )
    conn.execute(
        "INSERT INTO world_event "
        "(id, user_id, ts, day, actors, witnesses, loc, action, cause, effect, "
        "salience, visibility, source, character_id, room_id, turn_id) "
        "VALUES (:id, :user_id, :ts, :day, :actors, :witnesses, :loc, :action, "
        ":cause, :effect, :salience, :visibility, :source, :character_id, :room_id, "
        ":turn_id)",
        event.to_row(),
    )
    return event


def recent_events(
    user_id: int,
    character_id: str | None = None,
    limit: int = 30,
    before_ts: int = 0,
) -> list[WorldEvent]:
    """按时间倒序取事件；character_id 为空则取该用户全部账本。"""
    sql = "SELECT * FROM world_event WHERE user_id=?"
    params: list[Any] = [int(user_id)]
    if character_id:
        sql += " AND character_id=?"
        params.append(str(character_id))
    if before_ts and before_ts > 0:
        sql += " AND ts < ?"
        params.append(int(before_ts))
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    params.append(max(1, min(100, int(limit))))
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [WorldEvent.from_row(row) for row in rows]


def get_event(user_id: int, event_id: str) -> WorldEvent | None:
    """按 id 取单条；跨用户取不到（WHERE user_id=?）。"""
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM world_event WHERE user_id=? AND id=?",
            (int(user_id), str(event_id)),
        ).fetchone()
    return WorldEvent.from_row(row) if row else None


def events_of_day(user_id: int, character_id: str, day: str) -> list[WorldEvent]:
    """某天某角色的事件，时间正序。"""
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM world_event WHERE user_id=? AND character_id=? AND day=? "
            "ORDER BY ts ASC, id ASC",
            (int(user_id), str(character_id), str(day)),
        ).fetchall()
    return [WorldEvent.from_row(row) for row in rows]


def latest_event(user_id: int, character_id: str | None = None) -> WorldEvent | None:
    """最近一条事件（结算时钟的起点）。"""
    with connection() as conn:
        if character_id:
            row = conn.execute(
                "SELECT * FROM world_event WHERE user_id=? AND character_id=? "
                "ORDER BY ts DESC, id DESC LIMIT 1",
                (int(user_id), str(character_id)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM world_event WHERE user_id=? "
                "ORDER BY ts DESC, id DESC LIMIT 1",
                (int(user_id),),
            ).fetchone()
    return WorldEvent.from_row(row) if row else None


def count_events(user_id: int) -> int:
    """投影无副作用校验用：调用前后行数应不变。"""
    with connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM world_event WHERE user_id=?",
            (int(user_id),),
        ).fetchone()
    return int(row["n"]) if row else 0


def distinct_pairs() -> list[tuple[int, str]]:
    """账本里出现过的全部 (user_id, character_id)；character_id 为空的群事件剔除。"""
    with connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT user_id, character_id FROM world_event "
            "WHERE character_id IS NOT NULL AND character_id != ''"
        ).fetchall()
    return [(int(r["user_id"]), str(r["character_id"])) for r in rows]
