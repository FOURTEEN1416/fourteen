"""世界域 SQLite 存储层：路径解析、连接、建表。

纪律：
- 只用同步 sqlite3（路由层包 to_thread，本层禁止 asyncio）。
- 路径每次调用重新解析：`AGF_WORLD_DB` 非空优先，否则落到仓库 data/world/。
- 事件表只 append，不 update；其余状态表按 (user_id, ...) 主键 upsert。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from utils.project_paths import project_path

# 线程本地连接池：旧实现每次操作都新建连接 + 重跑 schema DDL + 重复设 WAL/外键
# pragma。微基准（workspace/v190/_micro_conn.py）显示新建连接 + pragma 约 2ms，
# 复用连接查询约 0.1ms。schema 只在首条连接上跑一次。
_local = threading.local()
_schema_guard: set[str] = set()
_guard_lock = threading.Lock()


def _pool() -> dict[str, sqlite3.Connection]:
    pool = getattr(_local, "_pool", None)
    if pool is None:
        pool = {}
        _local._pool = pool
    return pool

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
  room_id TEXT,
  turn_id TEXT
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
    """取当前线程复用的连接；建表 / pragma 只在首条连接上跑一次。"""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    conn = _pool().get(key)
    if conn is None:
        conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None,
                              check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.row_factory = sqlite3.Row
        _pool()[key] = conn
    with _guard_lock:
        if key not in _schema_guard:
            conn.executescript(_SCHEMA)
            # 老库升级：先补列再建索引（1.9.1 引入 turn_id；直接建索引会让整个连接失败）。
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(world_event)")}
            if "turn_id" not in cols:
                conn.execute("ALTER TABLE world_event ADD COLUMN turn_id TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_evt_turn "
                "ON world_event(user_id, character_id, turn_id)"
            )
            _schema_guard.add(key)
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """连接上下文：复用线程本地连接，退出不关闭（autocommit，无显式提交）。"""
    conn = connect()
    try:
        yield conn
    except Exception:
        # autocommit 下回滚语义有限；失败后不关闭连接，交由 sqlite 下次语句重试
        raise
