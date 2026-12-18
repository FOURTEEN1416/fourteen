"""v18 知识库持久层：URL 抓取任务表（契约 §知识增强）。

与 `store.py` 同一 sqlite 文件、同一 WAL 口径；所有读写强制 `user_id` 过滤，
跨用户不串号。任务状态机：

    pending → running → done | failed | canceled

`cancel_requested` 是取消标记：worker 在阶段之间读到标记即把终态置为 canceled。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_knowledge_task (
  task_id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  url TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  progress INTEGER NOT NULL DEFAULT 0,
  stage TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  source_id TEXT NOT NULL DEFAULT '',
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_v18_knowledge_task_user
  ON app_v18_knowledge_task(user_id, status, updated_at);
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


def create_task(user_id: int, character_id: str, url: str) -> str:
    import uuid

    task_id = f"kt_{uuid.uuid4().hex[:16]}"
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_knowledge_task(task_id,user_id,character_id,url,"
            "status,progress,stage,error,source_id,cancel_requested,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                task_id,
                user_id,
                character_id,
                url,
                "pending",
                0,
                "",
                "",
                "",
                0,
                now,
                now,
            ),
        )
    return task_id


def set_stage(task_id: str, user_id: int, stage: str, progress: int) -> None:
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_knowledge_task SET status='running', stage=?, progress=?, "
            "updated_at=? WHERE task_id=? AND user_id=?",
            (stage, max(0, min(100, progress)), now, task_id, user_id),
        )


def finish_task(
    task_id: str,
    user_id: int,
    status: str,
    *,
    source_id: str = "",
    error: str = "",
) -> None:
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_knowledge_task SET status=?, source_id=?, error=?, "
            "progress=CASE WHEN ?='done' THEN 100 ELSE progress END, updated_at=? "
            "WHERE task_id=? AND user_id=?",
            (status, source_id, error, status, now, task_id, user_id),
        )


def request_cancel(task_id: str, user_id: int) -> bool:
    now = int(time.time())
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE app_v18_knowledge_task SET cancel_requested=1, updated_at=? "
            "WHERE task_id=? AND user_id=? AND status IN ('pending','running')",
            (now, task_id, user_id),
        )
        return cur.rowcount > 0


def is_canceled(task_id: str, user_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT cancel_requested FROM app_v18_knowledge_task "
            "WHERE task_id=? AND user_id=?",
            (task_id, user_id),
        ).fetchone()
    return bool(row and row["cancel_requested"])


def get_task(task_id: str, user_id: int) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT task_id,user_id,character_id,url,status,progress,stage,error,"
            "source_id,cancel_requested,created_at,updated_at "
            "FROM app_v18_knowledge_task WHERE task_id=? AND user_id=?",
            (task_id, user_id),
        ).fetchone()
    if row is None:
        return None
    info = dict(row)
    # 已请求取消且 worker 尚未落到 canceled 终态：对外先按 canceled 报，避免界面卡住。
    if info["cancel_requested"] and info["status"] in ("pending", "running"):
        info["status"] = "canceled"
    info.pop("cancel_requested", None)
    return info


async def wait_terminal(
    task_id: str, user_id: int, *, timeout: float = 30.0
) -> dict[str, Any] | None:
    """同步兼容路径：轮询到终态（done/failed/canceled）或超时。

    用 asyncio.sleep 让出事件循环，后台抓取协程才能推进。
    """
    import asyncio

    deadline = time.time() + timeout
    while time.time() < deadline:
        info = get_task(task_id, user_id)
        if info is not None and info["status"] in ("done", "failed", "canceled"):
            return info
        await asyncio.sleep(0.02)
    return get_task(task_id, user_id)
