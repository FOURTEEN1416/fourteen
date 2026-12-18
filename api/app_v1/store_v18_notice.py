"""1.8.0 公告 / 通知中心 / 免打扰偏好的本地持久化。

沿用 `store.py` 的 sqlite3 直连风格（WAL、单文件），与业务主库解耦。
所有读写强制 `user_id` 过滤；通知条目只存系统通知与主动消息事件的快照，
公告本身不复制——列表直接投影 `announcements` 真实表（见 routes_notice_v18）。

环境变量 `AGF_APP_V18_DB` 可覆盖库路径（测试隔离用）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from utils.project_paths import project_path

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

DEFAULT_PREFS: dict[str, Any] = {
    "dnd_enabled": False,
    "dnd_start": "22:00",
    "dnd_end": "08:00",
    "badge_enabled": True,
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_notice_read(
  user_id INTEGER NOT NULL,
  notice_id INTEGER NOT NULL,
  read_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, notice_id)
);
CREATE TABLE IF NOT EXISTS app_v18_notification(
  user_id INTEGER NOT NULL,
  notification_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  ref_id TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  read_at INTEGER,
  PRIMARY KEY (user_id, notification_id)
);
CREATE TABLE IF NOT EXISTS app_v18_prefs(
  user_id INTEGER NOT NULL PRIMARY KEY,
  payload TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
"""


def db_path() -> Path:
    override = os.environ.get("AGF_APP_V18_DB", "").strip()
    if override:
        p = Path(override)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    d = project_path("data", "app_v1")
    d.mkdir(parents=True, exist_ok=True)
    return d / "app_v18.sqlite3"


def _ensure() -> None:
    key = str(db_path().resolve())
    if key in _DB_INIT:
        return
    with _DB_LOCK:
        if key in _DB_INIT:
            return
        with sqlite3.connect(db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    conn = sqlite3.connect(db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


# ── 公告已读回执 ────────────────────────────────────────


def mark_notice_read(user_id: int, notice_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO app_v18_notice_read(user_id,notice_id,read_at) "
            "VALUES(?,?,?)",
            (user_id, notice_id, int(time.time())),
        )


def notice_read_map(user_id: int, notice_ids: list[int]) -> dict[int, bool]:
    if not notice_ids:
        return {}
    with connect() as conn:
        rows = conn.execute(
            "SELECT notice_id FROM app_v18_notice_read WHERE user_id=? AND notice_id IN "
            f"({','.join('?' for _ in notice_ids)})",
            (user_id, *notice_ids),
        ).fetchall()
    return {int(r["notice_id"]): True for r in rows}


# ── 通知中心快照 ────────────────────────────────────────


def upsert_notification(
    user_id: int,
    notification_id: str,
    kind: str,
    title: str,
    body: str,
    ref_id: str = "",
    created_at: int | None = None,
) -> None:
    """落一条通知快照；已存在则不覆盖已读水位与首次时间。"""
    ts = int(created_at or time.time())
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO app_v18_notification(user_id,notification_id,kind,title,"
            "body,ref_id,created_at,read_at) VALUES(?,?,?,?,?,?,?,NULL)",
            (user_id, notification_id, kind, title, body, ref_id, ts),
        )
        conn.execute(
            "UPDATE app_v18_notification SET title=?,body=?,ref_id=? "
            "WHERE user_id=? AND notification_id=?",
            (title, body, ref_id, user_id, notification_id),
        )


def list_notifications(
    user_id: int, cursor: int = 0, limit: int = 20
) -> tuple[list[dict[str, Any]], int | None]:
    """按 created_at 倒序分页；cursor 为上一页末条的 created_at（epoch 秒）。"""
    limit = max(1, min(limit, 50))
    with connect() as conn:
        if cursor > 0:
            rows = conn.execute(
                "SELECT * FROM app_v18_notification WHERE user_id=? AND created_at<? "
                "ORDER BY created_at DESC, notification_id DESC LIMIT ?",
                (user_id, cursor, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM app_v18_notification WHERE user_id=? "
                "ORDER BY created_at DESC, notification_id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
    items: list[dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "id": r["notification_id"],
                "kind": r["kind"],
                "title": r["title"],
                "body": r["body"],
                "ref_id": r["ref_id"],
                "created_at": int(r["created_at"]),
                "read": r["read_at"] is not None,
            }
        )
    fetched = len(items)
    next_cursor: int | None = None
    if fetched >= limit and items:
        next_cursor = int(items[-1]["created_at"])
    return items, next_cursor


def unread_counts(user_id: int) -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT kind, COUNT(*) AS n FROM app_v18_notification "
            "WHERE user_id=? AND read_at IS NULL GROUP BY kind",
            (user_id,),
        ).fetchall()
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[str(r["kind"])] = int(r["n"])
    return {"total": sum(by_kind.values()), "by_kind": by_kind}


def mark_notifications_read(user_id: int, notification_ids: list[str]) -> int:
    if not notification_ids:
        return 0
    now = int(time.time())
    with connect() as conn:
        cur = conn.execute(
            "UPDATE app_v18_notification SET read_at=? WHERE user_id=? AND notification_id IN "
            f"({','.join('?' for _ in notification_ids)}) AND read_at IS NULL",
            (now, user_id, *notification_ids),
        )
    return int(cur.rowcount)


# ── 通知偏好（跨端同步）─────────────────────────────────


def get_prefs(user_id: int) -> dict[str, Any]:
    data = dict(DEFAULT_PREFS)
    with connect() as conn:
        row = conn.execute(
            "SELECT payload FROM app_v18_prefs WHERE user_id=?", (user_id,)
        ).fetchone()
    if row:
        with suppress(TypeError, ValueError):
            data.update(json.loads(row["payload"]))
    return data


def put_prefs(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    merged = get_prefs(user_id)
    for key, value in payload.items():
        if value is not None and key in DEFAULT_PREFS:
            merged[key] = value
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_prefs(user_id,payload,updated_at) VALUES(?,?,?)",
            (user_id, json.dumps(merged, ensure_ascii=False), int(time.time())),
        )
    return merged
