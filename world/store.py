"""世界域 SQLite 存储层：路径解析、连接、建表。

纪律：
- 只用同步 sqlite3（路由层包 to_thread，本层禁止 asyncio）。
- 路径每次调用重新解析：`AGF_WORLD_DB` 非空优先，否则落到仓库 data/world/。
- 事件表只 append，不 update；其余状态表按 (user_id, ...) 主键 upsert。
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from utils.project_paths import project_path

# ── 表结构（照 05-world.md §1）─────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS world_event(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  day TEXT NOT NULL,
  actors TEXT NOT NULL,
  witnesses TEXT NOT NULL,
  loc TEXT NOT NULL,
  action TEXT NOT NULL,
  cause TEXT NOT NULL,
  effect TEXT NOT NULL,
  salience REAL NOT NULL,
  visibility TEXT NOT NULL,
  source TEXT NOT NULL,
  character_id TEXT,
  room_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_evt_user_day ON world_event(user_id, day, ts DESC);

CREATE TABLE IF NOT EXISTS world_state(
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  loc TEXT NOT NULL,
  act TEXT NOT NULL,
  mood INTEGER NOT NULL,
  energy INTEGER NOT NULL,
  needs TEXT NOT NULL,
  traits TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  chapter_stage TEXT NOT NULL,
  updated_at INTEGER NOT NULL,
  reason_event_id TEXT,
  PRIMARY KEY (user_id, character_id)
);

CREATE TABLE IF NOT EXISTS world_relation(
  user_id INTEGER NOT NULL,
  from_id TEXT NOT NULL,
  to_id TEXT NOT NULL,
  close REAL NOT NULL,
  tension REAL NOT NULL,
  shared INTEGER NOT NULL,
  last_event_id TEXT,
  last_ts INTEGER NOT NULL,
  samples TEXT NOT NULL,
  PRIMARY KEY (user_id, from_id, to_id)
);

CREATE TABLE IF NOT EXISTS world_place(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS world_chapter(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  title TEXT NOT NULL,
  stage TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS world_offline(
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  day TEXT NOT NULL,
  slot TEXT NOT NULL,
  event_id TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, character_id, day, slot)
);
"""


def db_path() -> Path:
    """解析账本文件路径。环境变量优先，禁止在 import 期固化。"""
    env = os.environ.get("AGF_WORLD_DB", "").strip()
    if env:
        return Path(env)
    return project_path("data", "world") / "world.sqlite3"


def connect() -> sqlite3.Connection:
    """打开（必要时建表）连接，WAL 模式，Row 工厂。"""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """连接上下文：退出即关闭，不持有全局单例。"""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
