"""模块动作审计（能力层 H5）。

表 ``module_actions``（契约 §3.3 / 持久层 §9）：

    id TEXT PK, user_id INT, character_id TEXT, module_id TEXT,
    status TEXT, detail TEXT, created_at INT

幂等建表；复用 ``api/app_v1/store.py`` 的 sqlite3 直连与库路径（测试经
``AGF_APP_V1_DB`` 落到独立文件）。若后续 ``store_v17.py`` 提供了同表读写，
可把本模块实现替换为对它的调用，路由侧无需改动。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from typing import Any

from api.app_v1 import store

VALID_STATUSES: frozenset[str] = frozenset({"ok", "failed", "cancelled", "denied"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS module_actions(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL DEFAULT '',
  module_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
"""

_LOCK = threading.Lock()
_INITIALIZED: set[str] = set()


def _ensure() -> None:
    key = str(store.db_path().resolve())
    if key in _INITIALIZED:
        return
    with _LOCK:
        if key in _INITIALIZED:
            return
        with store.connect() as conn:
            conn.executescript(_SCHEMA)
        _INITIALIZED.add(key)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": int(row["user_id"]),
        "character_id": row["character_id"],
        "module_id": row["module_id"],
        "status": row["status"],
        "detail": row["detail"],
        "created_at": int(row["created_at"]),
    }


def record_action(
    *,
    action_id: str,
    user_id: int,
    status: str,
    character_id: str = "",
    module_id: str = "",
    detail: str = "",
) -> dict[str, Any]:
    """写入一条动作回执；同 action_id 重复上报按覆盖处理（幂等）。"""
    if not action_id or not action_id.strip():
        raise ValueError("action_id 不能为空")
    if status not in VALID_STATUSES:
        raise ValueError(f"status 必须是 {sorted(VALID_STATUSES)} 之一")

    _ensure()
    now = int(time.time())
    with store.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO module_actions"
            "(id, user_id, character_id, module_id, status, detail, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                action_id.strip(),
                int(user_id),
                character_id or "",
                module_id or "",
                status,
                detail or "",
                now,
            ),
        )
    result = get_action(action_id.strip(), int(user_id))
    assert result is not None  # 刚写入必可取回
    return result


def get_action(action_id: str, user_id: int) -> dict[str, Any] | None:
    """按动作 id + 用户取一条审计记录；不存在返回 None。"""
    _ensure()
    with store.connect() as conn:
        row = conn.execute(
            "SELECT id, user_id, character_id, module_id, status, detail, created_at "
            "FROM module_actions WHERE id=? AND user_id=?",
            (action_id, int(user_id)),
        ).fetchone()
    return _row_to_dict(row) if row else None


def list_actions(user_id: int) -> list[dict[str, Any]]:
    """列出某用户的全部动作回执，按时间倒序。"""
    _ensure()
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id, user_id, character_id, module_id, status, detail, created_at "
            "FROM module_actions WHERE user_id=? ORDER BY created_at DESC",
            (int(user_id),),
        ).fetchall()
    return [_row_to_dict(row) for row in rows]
