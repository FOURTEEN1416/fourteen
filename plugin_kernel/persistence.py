"""插件启停覆盖层 + 审计日志持久化。

复用 ``api/app_v1.sqlite3``（既有连接池与库路径），只新增两张表，不动既有表：

- ``app_v1_plugin_state``：按 ``user_id + character_id + plugin_id`` 记录显式启停覆盖层；
- ``app_v1_plugin_audit``：启用 / 禁用 / 加载 / 卸载 / 错误审计，按用户维度隔离。

所有读写强制 ``user_id`` 过滤；未显式设置覆盖层时内核回落默认启用。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from api.app_v1 import _db, store

_LOCK = threading.Lock()
_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v1_plugin_state (
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL DEFAULT '',
  plugin_id TEXT NOT NULL,
  enabled INTEGER NOT NULL,
  config TEXT NOT NULL DEFAULT '{}',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, character_id, plugin_id)
);
CREATE TABLE IF NOT EXISTS app_v1_plugin_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL DEFAULT '',
  plugin_id TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  level TEXT NOT NULL DEFAULT 'info'
);
CREATE INDEX IF NOT EXISTS idx_app_v1_plugin_audit_user
  ON app_v1_plugin_audit(user_id, ts DESC);
"""


def _ensure() -> None:
    key = str(store.db_path().resolve())
    if key in _INIT:
        return
    with _LOCK:
        if key in _INIT:
            return
        with sqlite3.connect(store.db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _INIT.add(key)


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


def _row_to_state(row: sqlite3.Row) -> dict[str, Any]:
    try:
        config = json.loads(row["config"] or "{}")
    except json.JSONDecodeError:
        config = {}
    return {
        "user_id": int(row["user_id"]),
        "character_id": str(row["character_id"]),
        "plugin_id": str(row["plugin_id"]),
        "enabled": bool(row["enabled"]),
        "config": config,
        "updated_at": int(row["updated_at"]),
    }


def get_state(user_id: int, character_id: str, plugin_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v1_plugin_state WHERE user_id=? AND character_id=? AND plugin_id=?",
            (user_id, character_id, plugin_id),
        ).fetchone()
    return _row_to_state(row) if row else None


def set_state(
    user_id: int,
    character_id: str,
    plugin_id: str,
    enabled: bool,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = int(time.time())
    cfg = json.dumps(config or {}, ensure_ascii=False)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v1_plugin_state(user_id,character_id,plugin_id,enabled,config,updated_at)"
            " VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,character_id,plugin_id) DO UPDATE SET"
            " enabled=excluded.enabled, config=excluded.config, updated_at=excluded.updated_at",
            (user_id, character_id, plugin_id, int(enabled), cfg, now),
        )
    return get_state(user_id, character_id, plugin_id) or {}


def list_states(user_id: int) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v1_plugin_state WHERE user_id=? ORDER BY plugin_id",
            (user_id,),
        ).fetchall()
    return [_row_to_state(r) for r in rows]


def record_audit(
    user_id: int,
    character_id: str,
    plugin_id: str,
    action: str,
    detail: str = "",
    level: str = "info",
) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v1_plugin_audit(ts,user_id,character_id,plugin_id,action,detail,level)"
            " VALUES(?,?,?,?,?,?,?)",
            (int(time.time()), user_id, character_id, plugin_id, action, detail, level),
        )


def list_audit(user_id: int, limit: int = 100) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v1_plugin_audit WHERE user_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "ts": int(r["ts"]),
            "user_id": int(r["user_id"]),
            "character_id": str(r["character_id"]),
            "plugin_id": str(r["plugin_id"]),
            "action": str(r["action"]),
            "detail": str(r["detail"]),
            "level": str(r["level"]),
        }
        for r in rows
    ]
