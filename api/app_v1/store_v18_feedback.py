"""1.8.0 反馈落库（`app_v18_feedback`）。

反馈是用户提交的文本与可选联系方式，按 `user_id` 隔离；不与业务主库混表。
环境变量 `AGF_APP_V18_DB` 覆盖库路径（与 `store_v18_notice` 同库）。
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Iterator
from typing import Any

from api.app_v1 import store_v18_notice  # 同库路径复用


def connect() -> Iterator[sqlite3.Connection]:
    return store_v18_notice.connect()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_feedback(
  user_id INTEGER NOT NULL,
  feedback_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  content TEXT NOT NULL,
  contact TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'received',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, feedback_id)
);
"""


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)


def add_feedback(
    user_id: int, kind: str, content: str, contact: str = ""
) -> dict[str, Any]:
    feedback_id = uuid.uuid4().hex[:16]
    now = int(time.time())
    with connect() as conn:
        _ensure_table(conn)
        conn.execute(
            "INSERT INTO app_v18_feedback(user_id,feedback_id,kind,content,contact,status,"
            "created_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, feedback_id, kind, content, contact, "received", now),
        )
    return {
        "feedback_id": feedback_id,
        "kind": kind,
        "content": content,
        "contact": contact,
        "status": "received",
        "created_at": now,
    }


def list_feedback(user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        _ensure_table(conn)
        rows = conn.execute(
            "SELECT feedback_id,kind,content,contact,status,created_at "
            "FROM app_v18_feedback WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, max(1, min(limit, 200))),
        ).fetchall()
    return [dict(r) for r in rows]
