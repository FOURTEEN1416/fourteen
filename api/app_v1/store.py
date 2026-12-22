"""App BFF 的本地持久化（冻结）。

为什么不进 SQLAlchemy ORM：这些是设备/幂等/偏好这类「窗口侧」数据，
与业务库解耦，删掉 App 也不该污染主库。沿用 `utils/topic_state.py` 的
sqlite3 直连风格，单文件 WAL，所有查询强制 `user_id` 过滤。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from api.app_v1 import _db
from utils.project_paths import project_path

_DB_LOCK = threading.Lock()
# 建表守卫按「库路径」记，而不是进程级布尔：测试/多租户会切 AGF_APP_V1_DB，
# 用布尔会让新库跳过建表，直接报 no such table。
_DB_INIT: set[str] = set()


def db_path() -> Path:
    import os

    override = os.environ.get("AGF_APP_V1_DB", "").strip()
    if override:
        p = Path(override)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    d = project_path("data", "app_v1")
    d.mkdir(parents=True, exist_ok=True)
    return d / "app_v1.sqlite3"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_device(
  user_id INTEGER NOT NULL,
  device_id TEXT NOT NULL,
  platform TEXT NOT NULL,
  push_token TEXT NOT NULL DEFAULT '',
  app_version TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  PRIMARY KEY (user_id, device_id)
);
CREATE TABLE IF NOT EXISTS app_idempotency(
  user_id INTEGER NOT NULL,
  scope TEXT NOT NULL,
  client_msg_id TEXT NOT NULL,
  result TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, scope, client_msg_id)
);
CREATE TABLE IF NOT EXISTS app_settings(
  user_id INTEGER NOT NULL PRIMARY KEY,
  payload TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_unread(
  user_id INTEGER NOT NULL,
  thread_id TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, thread_id)
);
CREATE TABLE IF NOT EXISTS app_group_meta(
  user_id INTEGER NOT NULL,
  room_id TEXT NOT NULL,
  name TEXT NOT NULL,
  members TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, room_id)
);
CREATE TABLE IF NOT EXISTS app_call(
  user_id INTEGER NOT NULL,
  call_id TEXT NOT NULL,
  character_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  session_id TEXT NOT NULL,
  started_at INTEGER NOT NULL,
  ended_at INTEGER,
  turn_index INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, call_id)
);
CREATE TABLE IF NOT EXISTS app_prefs_local(
  user_id INTEGER NOT NULL PRIMARY KEY,
  last_login TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_device_prefs(
  user_id INTEGER NOT NULL,
  device_id TEXT NOT NULL,
  battery INTEGER NOT NULL DEFAULT 1,
  location INTEGER NOT NULL DEFAULT 1,
  usage INTEGER NOT NULL DEFAULT 1,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, device_id)
);
CREATE TABLE IF NOT EXISTS app_device_context(
  user_id INTEGER NOT NULL,
  device_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT '',
  battery_json TEXT NOT NULL DEFAULT 'null',
  location_json TEXT NOT NULL DEFAULT 'null',
  usage_json TEXT NOT NULL DEFAULT 'null',
  screen_on INTEGER,
  network TEXT NOT NULL DEFAULT '',
  collected_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, device_id)
);
"""


def _ensure() -> None:
    key = str(db_path().resolve())
    if key in _DB_INIT:
        return
    with _DB_LOCK:
        if key in _DB_INIT:
            return
        with sqlite3.connect(db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    _ensure()
    with _db.pooled(db_path()) as conn:
        yield conn


# ── 设备 ──────────────────────────────────────────────


def upsert_device(user_id: int, payload: dict[str, Any]) -> int:
    now = int(time.time())
    with connect() as conn:
        conn.execute(
            "INSERT INTO app_device(user_id,device_id,platform,push_token,app_version,model,"
            "first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,device_id) DO UPDATE SET platform=excluded.platform,"
            "push_token=excluded.push_token,app_version=excluded.app_version,"
            "model=excluded.model,last_seen=excluded.last_seen",
            (
                user_id,
                payload["device_id"],
                payload["platform"],
                payload.get("push_token", ""),
                payload.get("app_version", ""),
                payload.get("model", ""),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM app_device WHERE user_id=?", (user_id,)
        ).fetchone()
    return int(row["n"] if row else 1)


def delete_device(user_id: int, device_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_device WHERE user_id=? AND device_id=?", (user_id, device_id)
        )
    return cur.rowcount > 0


def list_devices(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT device_id,platform,push_token,app_version,model,first_seen,last_seen "
            "FROM app_device WHERE user_id=? ORDER BY last_seen DESC", (user_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def touch_device(user_id: int, device_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE app_device SET last_seen=? WHERE user_id=? AND device_id=?",
            (int(time.time()), user_id, device_id),
        )


# ── 幂等 ──────────────────────────────────────────────


def idem_get(user_id: int, scope: str, client_msg_id: str, ttl: int = 86400) -> dict | None:
    if not client_msg_id:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT result,created_at FROM app_idempotency "
            "WHERE user_id=? AND scope=? AND client_msg_id=?",
            (user_id, scope, client_msg_id),
        ).fetchone()
    if not row:
        return None
    if int(row["created_at"]) + ttl < int(time.time()):
        return None
    try:
        return json.loads(row["result"])
    except (TypeError, ValueError):
        return None


def idem_put(user_id: int, scope: str, client_msg_id: str, result: dict) -> None:
    if not client_msg_id:
        return
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_idempotency(user_id,scope,client_msg_id,result,created_at)"
            " VALUES(?,?,?,?,?)",
            (user_id, scope, client_msg_id, json.dumps(result, ensure_ascii=False), int(time.time())),
        )


# ── 偏好 ──────────────────────────────────────────────

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "daylight",
    "font_scale": 1.0,
    "reduce_motion": False,
    "notifications_enabled": True,
    "language": "zh",
    "roleplay_mode": "unguarded",
}


def get_settings(user_id: int) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT payload FROM app_settings WHERE user_id=?", (user_id,)
        ).fetchone()
    data = dict(DEFAULT_SETTINGS)
    if row:
        with suppress(TypeError, ValueError):
            data.update(json.loads(row["payload"]))
    return data


def put_settings(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    merged = get_settings(user_id)
    merged.update({k: v for k, v in payload.items() if v is not None})
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings(user_id,payload,updated_at) VALUES(?,?,?)",
            (user_id, json.dumps(merged, ensure_ascii=False), int(time.time())),
        )
    return merged


def roleplay_mode_str(user_id: int) -> str:
    """用户角色扮演模式分支，归一到 ``guard`` / ``unguarded``。

    旧字段 ``on`` / ``off`` 迁移：on→unguarded，off→guard；未知值落回完整真人沉浸。
    """
    from utils.tavern_mode import normalize_mode

    try:
        return normalize_mode(get_settings(user_id).get("roleplay_mode", "unguarded"))
    except Exception:  # noqa: BLE001
        return "unguarded"


def roleplay_mode(user_id: int) -> bool:
    """兼容旧调用：True = 完整真人沉浸分支，False = 守护分支。"""
    return roleplay_mode_str(user_id) == "unguarded"


# ── 插件 / 能力开关（按 user_id 隔离，落在 app_settings.payload.plugins）─


def _plugins_payload(user_id: int) -> dict[str, Any]:
    data = get_settings(user_id)
    plugins = data.get("plugins")
    return plugins if isinstance(plugins, dict) else {}


def get_plugins(user_id: int) -> dict[str, dict[str, Any]]:
    """当前用户的全部插件条目（副本）；缺失的开关不在此补默认值。"""
    return {k: dict(v) for k, v in _plugins_payload(user_id).items() if isinstance(v, dict)}


def get_plugin_entry(user_id: int, plugin_id: str) -> dict[str, Any]:
    entry = _plugins_payload(user_id).get(plugin_id)
    return dict(entry) if isinstance(entry, dict) else {}


def set_plugin(
    user_id: int,
    plugin_id: str,
    *,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """合并写入单条插件开关；``enabled``/``config`` 不传则保留原值。返回新条目。"""
    data = get_settings(user_id)
    plugins = data.get("plugins")
    if not isinstance(plugins, dict):
        plugins = {}
    entry = dict(plugins.get(plugin_id) or {})
    if enabled is not None:
        entry["enabled"] = bool(enabled)
    if config is not None:
        merged = dict(entry.get("config") or {})
        if isinstance(config, dict):
            merged.update({k: v for k, v in config.items() if v is not None})
        entry["config"] = merged
    plugins[plugin_id] = entry
    data["plugins"] = plugins
    put_settings(user_id, data)
    return entry


def is_plugin_enabled(user_id: int, plugin_id: str, default: bool = True) -> bool:
    """读单条开关；未显式设置时回落到 ``default``。任何异常都按开启处理。"""
    try:
        entry = get_plugin_entry(user_id, plugin_id)
        if "enabled" not in entry:
            return default
        return bool(entry["enabled"])
    except Exception:  # noqa: BLE001
        return default


def plugin_config(user_id: int, plugin_id: str) -> dict[str, Any]:
    entry = get_plugin_entry(user_id, plugin_id)
    cfg = entry.get("config")
    return dict(cfg) if isinstance(cfg, dict) else {}


def settings_updated_at(user_id: int) -> int:
    """app_settings 行的最后写入时间；无记录返回 0。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT updated_at FROM app_settings WHERE user_id=?", (user_id,)
        ).fetchone()
    return int(row["updated_at"]) if row else 0


# ── 未读 ──────────────────────────────────────────────


def add_unread(user_id: int, thread_id: str, delta: int = 1) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO app_unread(user_id,thread_id,count,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,thread_id) DO UPDATE SET count=app_unread.count+excluded.count,"
            "updated_at=excluded.updated_at",
            (user_id, thread_id, max(0, delta), int(time.time())),
        )


def clear_unread(user_id: int, thread_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM app_unread WHERE user_id=? AND thread_id=?", (user_id, thread_id)
        )


def unread_map(user_id: int) -> dict[str, int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT thread_id,count FROM app_unread WHERE user_id=?", (user_id,)
        ).fetchall()
    return {str(r["thread_id"]): int(r["count"]) for r in rows}


# ── 群元数据（App 侧索引；权威在 group_runtime）──────────


def put_group(user_id: int, room_id: str, name: str, members: list[str]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_group_meta(user_id,room_id,name,members,created_at)"
            " VALUES(?,?,?,?,?)",
            (user_id, room_id, name, json.dumps(members, ensure_ascii=False), int(time.time())),
        )


def list_groups(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT room_id,name,members,created_at FROM app_group_meta "
            "WHERE user_id=? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    out = []
    for r in rows:
        try:
            members = json.loads(r["members"])
        except (TypeError, ValueError):
            members = []
        out.append(
            {
                "room_id": r["room_id"],
                "name": r["name"],
                "member_ids": members,
                "member_count": len(members),
                "created_at": int(r["created_at"]),
            }
        )
    return out


# ── 通话 ──────────────────────────────────────────────


def put_call(user_id: int, call_id: str, character_id: str, mode: str, session_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_call(user_id,call_id,character_id,mode,session_id,"
            "started_at,turn_index) VALUES(?,?,?,?,?,?,0)",
            (user_id, call_id, character_id, mode, session_id, int(time.time())),
        )


def get_call(user_id: int, call_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_call WHERE user_id=? AND call_id=?", (user_id, call_id)
        ).fetchone()
    return dict(row) if row else None


def bump_call_turn(user_id: int, call_id: str) -> int:
    with connect() as conn:
        conn.execute(
            "UPDATE app_call SET turn_index=turn_index+1 WHERE user_id=? AND call_id=?",
            (user_id, call_id),
        )
        row = conn.execute(
            "SELECT turn_index FROM app_call WHERE user_id=? AND call_id=?", (user_id, call_id)
        ).fetchone()
    return int(row["turn_index"]) if row else 0


def end_call(user_id: int, call_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE app_call SET ended_at=? WHERE user_id=? AND call_id=? AND ended_at IS NULL",
            (int(time.time()), user_id, call_id),
        )
    return cur.rowcount > 0


# ── 登录记忆 ──────────────────────────────────────────


def remember_login(user_id: int, login: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_prefs_local(user_id,last_login,updated_at) VALUES(?,?,?)",
            (user_id, login, int(time.time())),
        )


def purge_user(user_id: int) -> None:
    """账号注销时清空窗口侧数据（与 api/lifecycle 的自我删除对齐）。"""
    with connect() as conn:
        for table in (
            "app_device",
            "app_idempotency",
            "app_settings",
            "app_unread",
            "app_group_meta",
            "app_call",
            "app_prefs_local",
        ):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
