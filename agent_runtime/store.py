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
CREATE TABLE IF NOT EXISTS agent_pending(
  id TEXT NOT NULL PRIMARY KEY,
  user_id INTEGER NOT NULL,
  session_id TEXT NOT NULL DEFAULT '',
  character_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK(status IN (
    'awaiting_confirm','awaiting_client','done','denied','expired','cancelled')),
  kind TEXT NOT NULL DEFAULT 'server',
  tool TEXT NOT NULL,
  args_json TEXT NOT NULL DEFAULT '{}',
  messages_json TEXT NOT NULL DEFAULT '[]',
  context_json TEXT NOT NULL DEFAULT '{}',
  round INTEGER NOT NULL DEFAULT 0,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
"""

# 确认 / 客户端回执挂起的有效期（秒）；过期自动 expired，不再执行。
PENDING_TTL_SECONDS = 120

# 可被续写（认领）的状态：只有处于等待态的记录允许被 resolve / 回执接手。
CLAIMABLE_STATUSES = ("awaiting_confirm", "awaiting_client")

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


# ── 确认 / 客户端回执挂起（跨 worker 持久化）──────────────────


def new_pending_id() -> str:
    """随机不可猜的挂起 id（URL-safe 明文，不暴露自增序号）。"""
    import secrets

    return secrets.token_urlsafe(16)


def _row_to_pending(row: sqlite3.Row) -> dict[str, Any]:
    try:
        messages = json.loads(row["messages_json"]) if row["messages_json"] else []
    except (TypeError, ValueError):
        messages = []
    try:
        context = json.loads(row["context_json"]) if row["context_json"] else {}
    except (TypeError, ValueError):
        context = {}
    try:
        args = json.loads(row["args_json"]) if row["args_json"] else {}
    except (TypeError, ValueError):
        args = {}
    return {
        "id": row["id"],
        "user_id": int(row["user_id"]),
        "session_id": row["session_id"],
        "character_id": row["character_id"],
        "status": row["status"],
        "kind": row["kind"],
        "tool": row["tool"],
        "args": args,
        "messages": messages,
        "context": context,
        "round": int(row["round"]),
        "expires_at": int(row["expires_at"]),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_pending(
    *,
    user_id: int,
    session_id: str,
    character_id: str,
    status: str,
    kind: str,
    tool: str,
    args: dict[str, Any],
    messages: list[dict[str, Any]],
    context: dict[str, Any],
    round: int = 0,
    ttl: int = PENDING_TTL_SECONDS,
) -> dict[str, Any]:
    now = int(time.time())
    pending_id = new_pending_id()
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_pending(id,user_id,session_id,character_id,status,kind,"
            "tool,args_json,messages_json,context_json,round,expires_at,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pending_id, user_id, session_id, character_id, status, kind, tool,
                json.dumps(args, ensure_ascii=False),
                json.dumps(messages, ensure_ascii=False),
                json.dumps(context, ensure_ascii=False),
                round, now + ttl, now, now,
            ),
        )
    record = get_pending(pending_id, user_id)
    assert record is not None  # created above
    return record


def get_pending(pending_id: str, user_id: int) -> dict[str, Any] | None:
    """按 owner 读取挂起；已过期且仍在等待态的记录就地标记 expired。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_pending WHERE id=? AND user_id=?",
            (pending_id, user_id),
        ).fetchone()
        if row is None:
            return None
        record = _row_to_pending(row)
    if record["status"] in ("awaiting_confirm", "awaiting_client") and record["expires_at"] < int(time.time()):
        update_pending(pending_id, user_id, status="expired")
        record["status"] = "expired"
    return record


def update_pending(
    pending_id: str,
    user_id: int,
    *,
    status: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    context: dict[str, Any] | None = None,
    tool: str | None = None,
    args: dict[str, Any] | None = None,
    round: int | None = None,
    expires_at: int | None = None,
) -> dict[str, Any]:
    fields: list[str] = []
    values: list[Any] = []
    now = int(time.time())
    if status is not None:
        fields.append("status=?")
        values.append(status)
    if messages is not None:
        fields.append("messages_json=?")
        values.append(json.dumps(messages, ensure_ascii=False))
    if context is not None:
        fields.append("context_json=?")
        values.append(json.dumps(context, ensure_ascii=False))
    if tool is not None:
        fields.append("tool=?")
        values.append(tool)
    if args is not None:
        fields.append("args_json=?")
        values.append(json.dumps(args, ensure_ascii=False))
    if round is not None:
        fields.append("round=?")
        values.append(round)
    if expires_at is not None:
        fields.append("expires_at=?")
        values.append(expires_at)
    fields.append("updated_at=?")
    values.append(now)
    values.extend([pending_id, user_id])
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE agent_pending SET {', '.join(fields)} WHERE id=? AND user_id=?",
            values,
        )
        if cur.rowcount == 0:
            raise LookupError("pending_not_found")
    record = get_pending(pending_id, user_id)
    assert record is not None
    return record


def claim_pending(
    pending_id: str,
    user_id: int,
    *,
    to_status: str = "done",
) -> dict[str, Any] | None:
    """原子认领一条等待态挂起：CAS 抢占，竞争失败返回 ``None``。

    并发重复 resolve 时只有一条能把状态从 ``awaiting_confirm`` /
    ``awaiting_client`` 改掉，后续续写只在认领成功的记录上发生，避免副作用二次执行。
    """
    now = int(time.time())
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_pending SET status=?, updated_at=? "
            "WHERE id=? AND user_id=? AND status IN (?,?)",
            (to_status, now, pending_id, user_id, *CLAIMABLE_STATUSES),
        )
        if cur.rowcount == 0:
            return None
    record = get_pending(pending_id, user_id)
    assert record is not None
    return record


def list_active_confirms(
    user_id: int,
    session_id: str | None = None,
) -> list[dict[str, Any]]:
    """当前仍等待确认 / 客户端回执的挂起（换设备 / 刷新后可拉取恢复）。"""
    rows = list_pending(user_id)
    active = [r for r in rows if r["status"] in CLAIMABLE_STATUSES]
    if session_id:
        active = [r for r in active if r["session_id"] == session_id]
    return active


def list_pending(user_id: int, status: str | None = None) -> list[dict[str, Any]]:
    with connect() as conn:
        if status is None:
            rows = conn.execute(
                "SELECT * FROM agent_pending WHERE user_id=? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_pending WHERE user_id=? AND status=? "
                "ORDER BY updated_at DESC",
                (user_id, status),
            ).fetchall()
    return [_row_to_pending(r) for r in rows]
