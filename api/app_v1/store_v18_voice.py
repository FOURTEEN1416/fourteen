"""v18 持久层：App 侧角色音色绑定（按 user_id 隔离）。

背景
----
引擎侧角色绑定落在 `CharacterVoiceManager`（`data/character_voices.json`），
键位是 ``character_id``，且带亲和门禁；App 端需要「这个账号给这个角色选了哪个音色」
的用户级记录，跨账号不得串号。本表只存 App 选择，引擎兼容绑定仍由
`CharacterVoiceManager` 负责，二者口径在路由层汇合。

纪律：所有读写强制 `user_id` 过滤；表名 `app_v18_` 前缀；复用 `store.py` 的库路径。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_voice_binding (
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  voice_id TEXT NOT NULL,
  engine TEXT NOT NULL DEFAULT 'mimo-tts',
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
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    conn = sqlite3.connect(store.db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def put_binding(
    user_id: int, character_id: str, voice_id: str, engine: str = "mimo-tts"
) -> None:
    """写入/覆盖该用户对该角色的音色选择。"""
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_voice_binding"
            "(user_id,character_id,voice_id,engine,updated_at) VALUES(?,?,?,?,?)",
            (int(user_id), str(character_id), str(voice_id), str(engine), int(time.time())),
        )


def get_binding(user_id: int, character_id: str) -> str | None:
    """按 (user_id, character_id) 取音色；不存在或非本人返回 None。"""
    with _connect() as conn:
        row = conn.execute(
            "SELECT voice_id FROM app_v18_voice_binding "
            "WHERE user_id=? AND character_id=?",
            (int(user_id), str(character_id)),
        ).fetchone()
    return str(row["voice_id"]) if row and row["voice_id"] else None


def clear_binding(user_id: int, character_id: str) -> bool:
    """解绑；无记录返回 False。"""
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_voice_binding WHERE user_id=? AND character_id=?",
            (int(user_id), str(character_id)),
        )
    return cur.rowcount > 0


def list_bindings(user_id: int) -> dict[str, str]:
    """该用户全部角色音色选择（character_id → voice_id）。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT character_id,voice_id FROM app_v18_voice_binding WHERE user_id=?",
            (int(user_id),),
        ).fetchall()
    return {str(r["character_id"]): str(r["voice_id"]) for r in rows}


def purge_user(user_id: int) -> None:
    """账号注销时清空本版绑定（与 store.purge_user 对齐）。"""
    with _connect() as conn:
        conn.execute(
            "DELETE FROM app_v18_voice_binding WHERE user_id=?", (int(user_id),)
        )
