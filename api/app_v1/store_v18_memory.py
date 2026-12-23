"""v18 记忆持久层：收藏表 + 角色关联表（契约 §记忆增强）。

背景：`user_facts` 事实表只有 `user_key`，**没有角色列**；情景回忆的
`character_id` 存在向量库 metadata 里。App 端需要「按角色筛选 / 收藏 / 转发」，
因此用两张 BFF 本地表承载投影关系，不改动上游记忆库结构。

* `app_v18_memory_favorite` —— 收藏（事实 / 情景通用，按 memory_id 主键）；
* `app_v18_memory_scope` —— 记忆 ↔ 角色关联；事实未出现在任何关联行时，
  只在「全部」列表出现，不假装它属于某个角色。

所有读写强制 `user_id` 过滤，跨用户不串号。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from api.app_v1 import _db, store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

# 记忆↔角色关联投影：按 user 短 TTL 只读缓存；bind/unbind/purge 本进程即时失效，
# 其他 worker 在 TTL（3s）内收敛到新值。
_SCOPE_TTL_SEC = 3.0
_SCOPE_CACHE: dict[int, tuple[float, dict[str, list[str]]]] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_memory_favorite (
  user_id INTEGER NOT NULL,
  memory_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, memory_id)
);
CREATE TABLE IF NOT EXISTS app_v18_memory_scope (
  user_id INTEGER NOT NULL,
  memory_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT '',
  character_id TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, memory_id, character_id)
);
CREATE INDEX IF NOT EXISTS idx_app_v18_memory_scope_char
  ON app_v18_memory_scope(user_id, character_id);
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
    with _db.pooled(store.db_path()) as conn:
        yield conn


# ── 收藏 ──────────────────────────────────────────────


def add_favorite(user_id: int, memory_id: str, kind: str) -> None:
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_memory_favorite"
            "(user_id,memory_id,kind,created_at) VALUES(?,?,?,?)",
            (user_id, memory_id, kind, now),
        )


def remove_favorite(user_id: int, memory_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_memory_favorite WHERE user_id=? AND memory_id=?",
            (user_id, memory_id),
        )
        return cur.rowcount > 0


def favorite_ids(user_id: int) -> set[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT memory_id FROM app_v18_memory_favorite WHERE user_id=?",
            (user_id,),
        ).fetchall()
    return {str(r["memory_id"]) for r in rows}


def is_favorite(user_id: int, memory_id: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM app_v18_memory_favorite WHERE user_id=? AND memory_id=?",
            (user_id, memory_id),
        ).fetchone()
    return row is not None


# ── 角色关联 ───────────────────────────────────────────


def bind_scope(user_id: int, memory_id: str, kind: str, character_id: str) -> None:
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_memory_scope"
            "(user_id,memory_id,kind,character_id,created_at) VALUES(?,?,?,?,?)",
            (user_id, memory_id, kind, character_id, now),
        )
    _SCOPE_CACHE.pop(user_id, None)


def unbind_scope(user_id: int, memory_id: str, character_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_memory_scope "
            "WHERE user_id=? AND memory_id=? AND character_id=?",
            (user_id, memory_id, character_id),
        )
    _SCOPE_CACHE.pop(user_id, None)
    return cur.rowcount > 0


def scope_memory_ids(user_id: int, character_id: str) -> set[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT memory_id FROM app_v18_memory_scope "
            "WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchall()
    return {str(r["memory_id"]) for r in rows}


def scope_map(user_id: int) -> dict[str, list[str]]:
    """当前用户「记忆 id → 已关联角色 id 列表」（按 user_id 隔离；未关联不出现在 map）。"""
    cached = _SCOPE_CACHE.get(user_id)
    if cached is not None and time.monotonic() - cached[0] < _SCOPE_TTL_SEC:
        return {k: list(v) for k, v in cached[1].items()}
    with _connect() as conn:
        rows = conn.execute(
            "SELECT memory_id, character_id FROM app_v18_memory_scope "
            "WHERE user_id=? ORDER BY character_id",
            (user_id,),
        ).fetchall()
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(str(r["memory_id"]), []).append(str(r["character_id"]))
    _SCOPE_CACHE[user_id] = (time.monotonic(), out)
    return {k: list(v) for k, v in out.items()}


def unbind_scope_character(user_id: int, character_id: str) -> int:
    """清空某角色的全部关联行（记忆本体的删除由路由层完成）。返回删除行数。"""
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_memory_scope WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        )
    _SCOPE_CACHE.pop(user_id, None)
    return int(cur.rowcount or 0)


def purge_user(user_id: int) -> None:
    """账号注销时清账。"""
    with _connect() as conn:
        conn.execute("DELETE FROM app_v18_memory_favorite WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM app_v18_memory_scope WHERE user_id=?", (user_id,))
    _SCOPE_CACHE.pop(user_id, None)
