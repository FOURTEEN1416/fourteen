"""v18 持久层：通话记录（表 ``app_v18_call_log``）。

数据归属
--------
* 通话进行态仍记在 `store.py` 的 `app_call`；本表是打完之后的历史记录，
  两者按 ``call_id`` 关联，删除记录不影响聊天与记忆。
* 与 `store.py` 同一 sqlite 文件（`AGF_APP_V1_DB` 隔离），表名统一 `app_v18_` 前缀。
* 所有查询强制 `user_id` 过滤；时间戳以毫秒 epoch 存储，时长按真实起止时间戳计算。
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_call_log(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  room_id TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL,
  direction TEXT NOT NULL,
  started_at INTEGER NOT NULL,
  ended_at INTEGER,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  result TEXT NOT NULL,
  session_id TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
"""


def _ensure() -> None:
    key = str(store.db_path().resolve())
    if key in _DB_INIT:
        return
    with _DB_LOCK:
        if key in _DB_INIT:
            return
        with sqlite3.connect(store.db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    conn = sqlite3.connect(store.db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _new_id() -> str:
    return f"calllog_{uuid.uuid4().hex[:12]}"


def start_log(
    user_id: int,
    *,
    character_id: str,
    kind: str,
    direction: str,
    session_id: str,
    room_id: str = "",
) -> str:
    """通话开始落一条记录；``result`` 先占位 ``completed``，结束时按真实结果收尾。"""
    log_id = _new_id()
    started_ms = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_call_log(id,user_id,character_id,room_id,kind,direction,"
            "started_at,ended_at,duration_ms,result,session_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                log_id,
                user_id,
                character_id,
                room_id,
                kind,
                direction,
                started_ms,
                None,
                0,
                "completed",
                session_id,
                int(time.time()),
            ),
        )
    return log_id


def finish_log(
    user_id: int,
    log_id: str,
    *,
    ended_ms: int,
    duration_ms: int,
    result: str = "completed",
) -> bool:
    """收尾记录：写结束时间、时长与结果；已收尾的记录不重复覆盖。"""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE app_v18_call_log SET ended_at=?, duration_ms=?, result=? "
            "WHERE user_id=? AND id=? AND ended_at IS NULL",
            (int(ended_ms), max(0, int(duration_ms)), result, user_id, log_id),
        )
    return cur.rowcount > 0


def get_log(user_id: int, log_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_call_log WHERE user_id=? AND id=?",
            (user_id, log_id),
        ).fetchone()
    return dict(row) if row else None


def list_logs(
    user_id: int, limit: int = 20, cursor: str = ""
) -> tuple[list[dict[str, Any]], str | None]:
    """按 started_at 倒序 keyset 分页；cursor 为上一页末条的 ``started_at:id``。"""
    limit = max(1, min(100, int(limit)))
    where = "WHERE user_id=?"
    params: list[Any] = [user_id]
    if cursor:
        ts_raw, _, id_raw = cursor.partition(":")
        if ts_raw and id_raw:
            where += " AND (started_at < ? OR (started_at = ? AND id < ?))"
            params.extend((int(ts_raw), int(ts_raw), id_raw))
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM app_v18_call_log {where} "
            "ORDER BY started_at DESC, id DESC LIMIT ?",
            (*params, limit + 1),
        ).fetchall()
    out = [dict(r) for r in rows]
    next_cursor: str | None = None
    if len(out) > limit:
        last = out[limit - 1]
        next_cursor = f"{int(last['started_at'])}:{last['id']}"
        out = out[:limit]
    return out, next_cursor


def delete_log(user_id: int, log_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_call_log WHERE user_id=? AND id=?",
            (user_id, log_id),
        )
    return cur.rowcount > 0
