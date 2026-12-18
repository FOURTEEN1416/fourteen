"""v18 账号自服务持久层：账号侧事件留痕（P0-1）。

账号改密 / 撤回同意 / 注销受理 / 数据导出这类动作，权威状态在主库 users、
consent_records 与 `api.lifecycle` 的注销作业里；本模块只落一条 BFF 侧审计
事件，便于排查「账号在 App 内做过什么」。与 `store.py` 同风格：sqlite3
直连、强制 `user_id` 过滤。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_account_event(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_v18_account_event_user
  ON app_v18_account_event(user_id, created_at DESC);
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


def record_event(user_id: int, kind: str, detail: dict[str, Any] | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_account_event(user_id,kind,detail,created_at) "
            "VALUES(?,?,?,?)",
            (
                user_id,
                kind,
                json.dumps(detail or {}, ensure_ascii=False),
                int(time.time()),
            ),
        )


def list_events(user_id: int) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,kind,detail,created_at FROM app_v18_account_event "
            "WHERE user_id=? ORDER BY created_at DESC, id DESC",
            (user_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            detail = json.loads(row["detail"])
        except (TypeError, ValueError):
            detail = {}
        out.append(
            {
                "id": int(row["id"]),
                "kind": str(row["kind"]),
                "detail": detail,
                "created_at": int(row["created_at"]),
            }
        )
    return out
