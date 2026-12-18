"""v18 多端同步持久层：会话偏好 / 头像覆盖（P1-11）。

与 `store.py` / `store_v17.py` 同风格：sqlite3 直连、单文件 WAL、所有查询强制
`user_id` 过滤。表结构与 1.8.0 审计 P1-11 对齐：

- `app_v18_thread_prefs`：置顶 / 免打扰 / 草稿，按 `(user_id, thread_id)` 主键；
- `app_v18_avatar_override`：角色头像本地覆盖上服务端，按 `(user_id, character_id)` 主键。

合并口径为 LWW（Last-Write-Wins）：以行内 `updated_at` 为准，时间戳不更新的写
视为陈旧写，服务端值原样保留并回读。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_thread_prefs(
  user_id INTEGER NOT NULL,
  thread_id TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  muted INTEGER NOT NULL DEFAULT 0,
  draft TEXT NOT NULL DEFAULT '',
  alert INTEGER NOT NULL DEFAULT 1,
  background TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, thread_id)
);
CREATE TABLE IF NOT EXISTS app_v18_avatar_override(
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  media_id TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, character_id)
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
            # 老库补列（1.8.0 新增「提醒」「聊天背景」）：幂等
            cols = {row[1] for row in conn.execute("PRAGMA table_info(app_v18_thread_prefs)")}
            if "alert" not in cols:
                conn.execute(
                    "ALTER TABLE app_v18_thread_prefs ADD COLUMN alert INTEGER NOT NULL DEFAULT 1"
                )
            if "background" not in cols:
                conn.execute(
                    "ALTER TABLE app_v18_thread_prefs ADD COLUMN background TEXT NOT NULL DEFAULT ''"
                )
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def _connect() -> Any:
    _ensure()
    conn = sqlite3.connect(store.db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _thread_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "thread_id": str(row["thread_id"]),
        "pinned": bool(row["pinned"]),
        "muted": bool(row["muted"]),
        "draft": str(row["draft"]),
        "alert": bool(row["alert"]),
        "background": str(row["background"]),
        "updated_at": int(row["updated_at"]),
    }


def list_thread_prefs(user_id: int) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [_thread_dict(r) for r in rows]


def get_thread_pref(user_id: int, thread_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        ).fetchone()
    return _thread_dict(row) if row else None


def upsert_thread_pref(
    user_id: int,
    thread_id: str,
    *,
    pinned: bool | None,
    muted: bool | None,
    draft: str | None,
    alert: bool | None = None,
    background: str | None = None,
    updated_at: int | None,
) -> dict[str, Any]:
    """LWW 合并写入；未传字段保留原值，陈旧写（ts ≤ 服务端 ts）原样保留。"""
    ts = int(updated_at or time.time())
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        ).fetchone()
        if row is not None and ts <= int(row["updated_at"]):
            return _thread_dict(row)

        old_pinned = None if row is None else bool(row["pinned"])
        old_muted = None if row is None else bool(row["muted"])
        old_draft = None if row is None else str(row["draft"])
        old_alert = None if row is None else bool(row["alert"])
        old_background = None if row is None else str(row["background"])
        final_pinned = bool(old_pinned) if pinned is None else bool(pinned)
        final_muted = bool(old_muted) if muted is None else bool(muted)
        final_draft = str(old_draft or "") if draft is None else str(draft)
        final_alert = True if (old_alert is None and alert is None) else (
            bool(old_alert) if alert is None else bool(alert)
        )
        final_background = (
            (old_background or "") if background is None else str(background)
        )

        conn.execute(
            "INSERT INTO app_v18_thread_prefs"
            "(user_id,thread_id,pinned,muted,draft,alert,background,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,thread_id) DO UPDATE SET "
            "pinned=excluded.pinned,muted=excluded.muted,draft=excluded.draft,"
            "alert=excluded.alert,background=excluded.background,"
            "updated_at=excluded.updated_at",
            (
                user_id,
                thread_id,
                int(final_pinned),
                int(final_muted),
                final_draft,
                int(final_alert),
                final_background,
                ts,
            ),
        )
        saved = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        ).fetchone()
    return _thread_dict(saved)


def delete_thread_pref(user_id: int, thread_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        )
    return cur.rowcount > 0


def _avatar_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "character_id": str(row["character_id"]),
        "media_id": str(row["media_id"]),
        "updated_at": int(row["updated_at"]),
    }


def list_avatars(user_id: int) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_avatar_override WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [_avatar_dict(r) for r in rows]


def put_avatar(
    user_id: int,
    character_id: str,
    media_id: str,
    updated_at: int | None,
) -> dict[str, Any]:
    """LWW 写入头像覆盖；media_id 为空串表示清除该覆盖。"""
    ts = int(updated_at or time.time())
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_avatar_override WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
        if row is not None and ts <= int(row["updated_at"]):
            return _avatar_dict(row)

        conn.execute(
            "INSERT INTO app_v18_avatar_override(user_id,character_id,media_id,updated_at) "
            "VALUES(?,?,?,?) ON CONFLICT(user_id,character_id) DO UPDATE SET "
            "media_id=excluded.media_id,updated_at=excluded.updated_at",
            (user_id, character_id, media_id, ts),
        )
        saved = conn.execute(
            "SELECT * FROM app_v18_avatar_override WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
    return _avatar_dict(saved)
