"""群聊持久化（sqlite3 / WAL）。

契约：docs/app/contracts/04-group-runtime.md §4；03-realtime.md §3。
- 路径每次取环境变量 AGF_GROUP_DB，缺省 data/group_runtime/rooms.sqlite3。
- 所有 SQL 带 user_id，跨用户不串。
- 表：room / event / participant。
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from group_runtime.models import GroupEvent, Participant, RoomState

_DEFAULT_DB = Path("data") / "group_runtime" / "rooms.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS room (
    room_id        TEXT NOT NULL,
    user_id        INTEGER NOT NULL,
    name           TEXT NOT NULL,
    members        TEXT NOT NULL,
    created_at     INTEGER NOT NULL,
    last_event_id  TEXT,
    last_event_ts  INTEGER NOT NULL DEFAULT 0,
    rounds_total   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, room_id)
);
CREATE TABLE IF NOT EXISTS event (
    id          TEXT NOT NULL,
    user_id     INTEGER NOT NULL,
    room_id     TEXT NOT NULL,
    ts          INTEGER NOT NULL,
    sender_id   TEXT NOT NULL,
    text        TEXT NOT NULL,
    mentions    TEXT NOT NULL DEFAULT '[]',
    reply_to    TEXT,
    visibility  TEXT NOT NULL DEFAULT 'group',
    impulse     REAL,
    recalled_at INTEGER,
    PRIMARY KEY (user_id, id)
);
CREATE TABLE IF NOT EXISTS participant (
    room_id         TEXT NOT NULL,
    user_id         INTEGER NOT NULL,
    character_id    TEXT NOT NULL,
    relations       TEXT NOT NULL DEFAULT '{}',
    last_spoke_at   INTEGER NOT NULL DEFAULT 0,
    cooldown_until  INTEGER NOT NULL DEFAULT 0,
    later_intent    TEXT,
    spoke_count     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, room_id, character_id)
);
"""


def _db_path() -> Path:
    env = os.environ.get("AGF_GROUP_DB", "").strip()
    return Path(env) if env else _DEFAULT_DB


class GroupStore:
    """sqlite3 存储；每次操作开短连接，WAL。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path else _db_path()

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
        self._migrate(conn)
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """老库补列：撤回墓碑（recalled_at）。幂等，重复调用无副作用。"""
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(event)")}
        if "recalled_at" not in cols:
            conn.execute("ALTER TABLE event ADD COLUMN recalled_at INTEGER")
            conn.commit()

    # ── room ──────────────────────────────────────────────────────

    def upsert_room(self, state: RoomState) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO room (room_id, user_id, name, members, created_at,
                                  last_event_id, last_event_ts, rounds_total)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, room_id) DO UPDATE SET
                    name=excluded.name,
                    members=excluded.members,
                    last_event_id=excluded.last_event_id,
                    last_event_ts=excluded.last_event_ts,
                    rounds_total=excluded.rounds_total
                """,
                (
                    state.room_id,
                    state.user_id,
                    state.name,
                    json.dumps(state.members, ensure_ascii=False),
                    state.created_at,
                    state.last_event_id,
                    state.last_event_ts,
                    state.rounds_total,
                ),
            )

    def get_room(self, user_id: int, room_id: str) -> RoomState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM room WHERE user_id=? AND room_id=?",
                (user_id, room_id),
            ).fetchone()
        if row is None:
            return None
        return RoomState(
            room_id=row["room_id"],
            user_id=int(row["user_id"]),
            name=row["name"],
            members=json.loads(row["members"] or "[]"),
            created_at=int(row["created_at"]),
            last_event_id=row["last_event_id"],
            last_event_ts=int(row["last_event_ts"] or 0),
            rounds_total=int(row["rounds_total"] or 0),
        )

    def list_rooms(self, user_id: int) -> list[RoomState]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM room WHERE user_id=? ORDER BY last_event_ts DESC",
                (user_id,),
            ).fetchall()
        return [
            RoomState(
                room_id=r["room_id"],
                user_id=int(r["user_id"]),
                name=r["name"],
                members=json.loads(r["members"] or "[]"),
                created_at=int(r["created_at"]),
                last_event_id=r["last_event_id"],
                last_event_ts=int(r["last_event_ts"] or 0),
                rounds_total=int(r["rounds_total"] or 0),
            )
            for r in rows
        ]

    # ── event ─────────────────────────────────────────────────────

    def append_event(self, user_id: int, evt: GroupEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO event (id, user_id, room_id, ts, sender_id, text,
                                   mentions, reply_to, visibility, impulse, recalled_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evt.id,
                    user_id,
                    evt.room_id,
                    evt.ts,
                    evt.sender_id,
                    evt.text,
                    json.dumps(list(evt.mentions), ensure_ascii=False),
                    evt.reply_to,
                    evt.visibility,
                    evt.impulse,
                    evt.recalled_at,
                ),
            )

    def load_events(
        self,
        user_id: int,
        room_id: str,
        before_id: str = "",
        limit: int = 50,
    ) -> list[GroupEvent]:
        limit = max(1, int(limit))
        with self._connect() as conn:
            if before_id:
                anchor = conn.execute(
                    "SELECT rowid FROM event WHERE user_id=? AND id=?",
                    (user_id, before_id),
                ).fetchone()
                if anchor is None:
                    return []
                rows = conn.execute(
                    """
                    SELECT * FROM event
                    WHERE user_id=? AND room_id=? AND rowid < ?
                    ORDER BY rowid DESC LIMIT ?
                    """,
                    (user_id, room_id, anchor["rowid"], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM event
                    WHERE user_id=? AND room_id=?
                    ORDER BY rowid DESC LIMIT ?
                    """,
                    (user_id, room_id, limit),
                ).fetchall()
        events = [GroupEvent.from_row(r) for r in reversed(rows)]
        return events

    def recall_event(self, user_id: int, room_id: str, event_id: str, ts: int) -> bool:
        """撤回：清正文、留墓碑（recalled_at），不物理删除。

        只允许撤回该用户自己发的那条（sender_id = user:<uid>），其余返回 False。
        返回是否真的改到了行，调用方据此给 404 / 200。
        """
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE event
                   SET text = '', recalled_at = ?
                 WHERE user_id = ? AND room_id = ? AND id = ?
                   AND sender_id = ? AND recalled_at IS NULL
                """,
                (int(ts), user_id, room_id, event_id, f"user:{user_id}"),
            )
            conn.commit()
            return cur.rowcount > 0

    def get_event(self, user_id: int, room_id: str, event_id: str) -> GroupEvent | None:
        """按 id 取单条事件（引用回复要还原被引用的老消息，可能已在窗口外）。"""
        if not event_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM event WHERE user_id=? AND room_id=? AND id=?",
                (user_id, room_id, event_id),
            ).fetchone()
        return GroupEvent.from_row(row) if row is not None else None

    # ── participant ───────────────────────────────────────────────

    def upsert_participant(
        self,
        user_id: int,
        room_id: str,
        p: Participant,
        relations: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO participant (room_id, user_id, character_id, relations,
                                          last_spoke_at, cooldown_until, later_intent,
                                          spoke_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, room_id, character_id) DO UPDATE SET
                    relations=excluded.relations,
                    last_spoke_at=excluded.last_spoke_at,
                    cooldown_until=excluded.cooldown_until,
                    later_intent=excluded.later_intent,
                    spoke_count=excluded.spoke_count
                """,
                (
                    room_id,
                    user_id,
                    p.character_id,
                    json.dumps(relations or p.relations, ensure_ascii=False),
                    p.last_spoke_at,
                    p.cooldown_until,
                    p.later_intent,
                    p.spoke_count,
                ),
            )

    def load_participants(self, user_id: int, room_id: str) -> list[Participant]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM participant WHERE user_id=? AND room_id=?",
                (user_id, room_id),
            ).fetchall()
        return [
            Participant(
                character_id=r["character_id"],
                private_scope=f"character:{user_id}:{r['character_id']}",
                relations=json.loads(r["relations"] or "{}"),
                last_spoke_at=int(r["last_spoke_at"] or 0),
                cooldown_until=int(r["cooldown_until"] or 0),
                later_intent=r["later_intent"],
                spoke_count=int(r["spoke_count"] or 0),
            )
            for r in rows
        ]
