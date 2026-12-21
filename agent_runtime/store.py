"""Agent 工作台持久化（独立 sqlite，user_id 严格隔离）。

库路径跟随 ``api.app_v1.store.db_path()``（测试经 ``AGF_APP_V1_DB`` 隔离）。
所有读写都带 ``user_id`` 过滤；跨用户读取在本层即被拒绝。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from api.app_v1 import _db
from api.app_v1.store import db_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_v2_tools_policy(
  user_id INTEGER NOT NULL,
  tool TEXT NOT NULL,
  policy TEXT NOT NULL CHECK(policy IN ('auto','ask','deny')),
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, tool)
);
CREATE TABLE IF NOT EXISTS agent_v2_tasks(
  id TEXT NOT NULL PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL DEFAULT '',
  goal TEXT NOT NULL,
  status TEXT NOT NULL,
  final_answer TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  state_json TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_v2_audit(
  id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  task_id TEXT NOT NULL,
  step_id TEXT NOT NULL,
  tool TEXT NOT NULL,
  args_preview TEXT NOT NULL DEFAULT '',
  decision TEXT NOT NULL,
  policy TEXT NOT NULL,
  status TEXT NOT NULL,
  duration_ms REAL NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_v2_mcp(
  user_id INTEGER NOT NULL,
  id TEXT NOT NULL,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  tools_json TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, id)
);
"""

_LOCK = threading.Lock()
_INIT: set[str] = set()

VALID_POLICIES = ("auto", "ask", "deny")
VALID_STATUSES = (
    "running",
    "awaiting_approval",
    "awaiting_client",
    "completed",
    "failed",
    "cancelled",
    "max_steps",
)


def _ensure() -> None:
    key = str(Path(db_path()).resolve())
    if key in _INIT:
        return
    with _LOCK:
        if key in _INIT:
            return
        with sqlite3.connect(db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _INIT.add(key)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    with _db.pooled(db_path()) as conn:
        yield conn


# ── 工具权限 ──────────────────────────────────────────────


def get_policy(user_id: int, tool: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT policy FROM agent_v2_tools_policy WHERE user_id=? AND tool=?",
            (user_id, tool),
        ).fetchone()
    return str(row["policy"]) if row else None


def put_policy(user_id: int, tool: str, policy: str) -> None:
    if policy not in VALID_POLICIES:
        raise ValueError(f"invalid policy: {policy}")
    now = int(time.time())
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_v2_tools_policy(user_id,tool,policy,updated_at) "
            "VALUES(?,?,?,?) ON CONFLICT(user_id,tool) DO UPDATE SET "
            "policy=excluded.policy, updated_at=excluded.updated_at",
            (user_id, tool, policy, now),
        )


def list_policies(user_id: int) -> dict[str, str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT tool,policy FROM agent_v2_tools_policy WHERE user_id=?",
            (user_id,),
        ).fetchall()
    return {str(r["tool"]): str(r["policy"]) for r in rows}


# ── 任务 ──────────────────────────────────────────────────


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    state: dict[str, Any] = {}
    try:
        state = json.loads(row["state_json"]) if row["state_json"] else {}
    except (TypeError, ValueError):
        state = {}
    return {
        "id": row["id"],
        "user_id": int(row["user_id"]),
        "character_id": row["character_id"],
        "goal": row["goal"],
        "status": row["status"],
        "final_answer": row["final_answer"],
        "error": row["error"],
        "state": state,
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_task(
    task_id: str,
    user_id: int,
    character_id: str,
    goal: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    now = int(time.time())
    state_json = json.dumps(state, ensure_ascii=False)
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_v2_tasks(id,user_id,character_id,goal,status,"
            "final_answer,error,state_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (task_id, user_id, character_id, goal, "running", "", "",
             state_json, now, now),
        )
    return get_task(task_id, user_id)  # type: ignore[return-value]


def get_task(task_id: str, user_id: int | None = None) -> dict[str, Any] | None:
    with connect() as conn:
        if user_id is None:
            row = conn.execute(
                "SELECT * FROM agent_v2_tasks WHERE id=?", (task_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM agent_v2_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
    return _row_to_task(row) if row else None


def save_task_state(
    task_id: str,
    user_id: int,
    *,
    status: str,
    state: dict[str, Any],
    final_answer: str = "",
    error: str = "",
) -> None:
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid task status: {status}")
    now = int(time.time())
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_v2_tasks SET status=?, state_json=?, final_answer=?, "
            "error=?, updated_at=? WHERE id=? AND user_id=?",
            (status, json.dumps(state, ensure_ascii=False), final_answer,
             error, now, task_id, user_id),
        )
        if cur.rowcount == 0:
            raise LookupError("task_not_found")


def list_tasks(user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_v2_tasks WHERE user_id=? "
            "ORDER BY updated_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [_row_to_task(r) for r in rows]


# ── 审计 ──────────────────────────────────────────────────


def add_audit(
    user_id: int,
    task_id: str,
    step_id: str,
    tool: str,
    args_preview: str,
    decision: str,
    policy: str,
    status: str,
    duration_ms: float,
) -> int:
    now = int(time.time())
    preview = str(args_preview or "")[:200]
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO agent_v2_audit(user_id,task_id,step_id,tool,args_preview,"
            "decision,policy,status,duration_ms,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (user_id, task_id, step_id, tool, preview, decision, policy,
             status, float(duration_ms), now),
        )
        return int(cur.lastrowid or 0)


def list_audit(user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_v2_audit WHERE user_id=? "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ── MCP 服务器配置 ─────────────────────────────────────────


def list_mcp(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_v2_mcp WHERE user_id=? ORDER BY created_at ASC",
            (user_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            tools = json.loads(r["tools_json"]) if r["tools_json"] else []
        except (TypeError, ValueError):
            tools = []
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "url": r["url"],
                "enabled": bool(r["enabled"]),
                "tools": tools,
                "created_at": int(r["created_at"]),
            }
        )
    return out


def get_mcp(user_id: int, mcp_id: str) -> dict[str, Any] | None:
    for row in list_mcp(user_id):
        if row["id"] == mcp_id:
            return row
    return None


def upsert_mcp(
    user_id: int,
    mcp_id: str,
    name: str,
    url: str,
    enabled: bool = True,
) -> dict[str, Any]:
    now = int(time.time())
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_v2_mcp(user_id,id,name,url,enabled,tools_json,"
            "created_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,id) DO "
            "UPDATE SET name=excluded.name, url=excluded.url, "
            "enabled=excluded.enabled",
            (user_id, mcp_id, name, url, 1 if enabled else 0, "[]", now),
        )
    return get_mcp(user_id, mcp_id)  # type: ignore[return-value]


def delete_mcp(user_id: int, mcp_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM agent_v2_mcp WHERE user_id=? AND id=?",
            (user_id, mcp_id),
        )
    return cur.rowcount > 0


def save_mcp_tools(user_id: int, mcp_id: str, tools: list[dict[str, Any]]) -> None:
    payload = json.dumps(tools, ensure_ascii=False)
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_v2_mcp SET tools_json=? WHERE user_id=? AND id=?",
            (payload, user_id, mcp_id),
        )
        if cur.rowcount == 0:
            raise LookupError("mcp_not_found")


def set_mcp_enabled(user_id: int, mcp_id: str, enabled: bool) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_v2_mcp SET enabled=? WHERE user_id=? AND id=?",
            (1 if enabled else 0, user_id, mcp_id),
        )
    return cur.rowcount > 0
