"""v18 多端同步持久层：会话偏好 / 头像覆盖（P1-11 / wave9 一致性加固）。

与 `store.py` / `store_v17.py` 同风格：sqlite3 直连、单文件 WAL、所有查询强制
`user_id` 过滤。表结构：

- `app_v18_thread_prefs`：置顶 / 免打扰 / 草稿 / 提醒 / 背景，按 `(user_id, thread_id)` 主键；
- `app_v18_avatar_override`：角色头像本地覆盖上服务端，按 `(user_id, character_id)` 主键。

一致性口径（wave9）
-------------------
* **服务端权威版本 `version`**：每行单调递增整数，客户端本地编辑前读到的版本记为
  `base_version` 随上行带回；服务端发现 `base_version < 当前 version` 即判定为陈旧写，
  回执 `stale=True`，避免两端时钟差 / 同毫秒连续修改导致旧值覆盖新值。
* **软删除墓碑（tombstone）**：删除偏好不物理删行，而是置 `deleted_at` 并把 `version`
  加一；增量拉取（`since_version`）会把墓碑一并返回，供各端清理本地缓存，防止另一端
  全量拉取把旧行「复活」。全量拉取默认只返回未删除行。
* **增量拉取**：`since_version` 之后版本变化的行（含墓碑）一次取回，避免每次全量拉
  全部行；无参调用保持全量向后兼容。
* **字段级合并**：未传字段保留服务端原值，免打扰 / 置顶 / 背景 / 草稿互不整行覆盖。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from api.app_v1 import _db, store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_thread_prefs(
  user_id INTEGER NOT NULL,
  thread_id TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  muted INTEGER NOT NULL DEFAULT 0,
  draft TEXT NOT NULL DEFAULT '',
  alert INTEGER NOT NULL DEFAULT 1,
  background TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  deleted_at INTEGER,
  PRIMARY KEY (user_id, thread_id)
);
CREATE TABLE IF NOT EXISTS app_v18_avatar_override(
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  media_id TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  deleted_at INTEGER,
  PRIMARY KEY (user_id, character_id)
);
"""

# 索引必须在 _add_missing_columns 之后创建：老库既有表原先无 version 列，
# 若与建表脚本同批 executescript 会在补列前因 no such column: version 失败。
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_thread_prefs_uv ON app_v18_thread_prefs(user_id, version);
CREATE INDEX IF NOT EXISTS idx_thread_prefs_uu ON app_v18_thread_prefs(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_avatar_uv ON app_v18_avatar_override(user_id, version);
"""

# 老库补列（幂等）：wave9 新增服务端版本号与墓碑时间戳。
_EXTRA_THREAD_COLS = {
    "version": "ALTER TABLE app_v18_thread_prefs ADD COLUMN version INTEGER NOT NULL DEFAULT 1",
    "deleted_at": "ALTER TABLE app_v18_thread_prefs ADD COLUMN deleted_at INTEGER",
}
_EXTRA_AVATAR_COLS = {
    "version": "ALTER TABLE app_v18_avatar_override ADD COLUMN version INTEGER NOT NULL DEFAULT 1",
    "deleted_at": "ALTER TABLE app_v18_avatar_override ADD COLUMN deleted_at INTEGER",
}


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
            _add_missing_columns(conn, "app_v18_thread_prefs", _EXTRA_THREAD_COLS)
            _add_missing_columns(conn, "app_v18_avatar_override", _EXTRA_AVATAR_COLS)
            conn.executescript(_INDEXES)
            conn.commit()
        _DB_INIT.add(key)


def _add_missing_columns(
    conn: sqlite3.Connection, table: str, cols: dict[str, str]
) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in cols.items():
        if name not in existing:
            conn.execute(ddl)


@contextmanager
def _connect() -> Any:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


def _row_deleted(row: sqlite3.Row) -> bool:
    keys = row.keys()
    if "deleted_at" not in keys:
        return False
    return row["deleted_at"] is not None


def _thread_dict(row: sqlite3.Row, *, stale: bool = False) -> dict[str, Any]:
    return {
        "thread_id": str(row["thread_id"]),
        "pinned": bool(row["pinned"]),
        "muted": bool(row["muted"]),
        "draft": str(row["draft"]),
        "alert": bool(row["alert"]),
        "background": str(row["background"]),
        "updated_at": int(row["updated_at"]),
        "version": int(row["version"]),
        "deleted": _row_deleted(row),
        "stale": stale,
    }


def list_thread_prefs(
    user_id: int, since_version: int | None = None
) -> list[dict[str, Any]]:
    """拉齐会话偏好。

    - `since_version` 为空：全量，只返回未删除行（墓碑不外泄给新安装端）；
    - `since_version` 非空：增量，返回版本号大于该值的行，**含墓碑**，供各端清缓存。
    """
    with _connect() as conn:
        if since_version is None:
            rows = conn.execute(
                "SELECT * FROM app_v18_thread_prefs "
                "WHERE user_id=? AND deleted_at IS NULL ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM app_v18_thread_prefs "
                "WHERE user_id=? AND version>? ORDER BY version ASC",
                (user_id, since_version),
            ).fetchall()
    return [_thread_dict(r) for r in rows]


def get_thread_pref(user_id: int, thread_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        ).fetchone()
    return _thread_dict(row) if row else None


def upsert_thread_pref(
    user_id: int,
    thread_id: str,
    *,
    pinned: bool | None,
    muted: bool | None,
    draft: str | None,
    alert: bool | None = None,
    background: str | None = None,
    updated_at: int | None,
    base_version: int | None = None,
) -> dict[str, Any]:
    """字段级合并写入；服务端 `version` 单调递增。

    - 未传字段保留原值；
    - 陈旧写（客户端 `base_version` 落后于服务端当前版本）回执 `stale=True`，
      字段仍按字段级合并落库（未传字段不被覆盖），由客户端决定是否回退本地编辑；
    - 时间戳 LWW：`updated_at` 不大于服务端现值时原样保留服务端行。
    """
    ts = int(updated_at or time.time())
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_thread_prefs WHERE user_id=? AND thread_id=?",
            (user_id, thread_id),
        ).fetchone()

        if row is not None and ts <= int(row["updated_at"]):
            stale = base_version is not None and int(base_version) < int(row["version"])
            return _thread_dict(row, stale=stale)

        if row is None:
            old_pinned = old_muted = None
            old_draft = old_alert = old_background = None
            old_version = 0
            old_deleted = True
        else:
            old_pinned = bool(row["pinned"])
            old_muted = bool(row["muted"])
            old_draft = str(row["draft"])
            old_alert = bool(row["alert"])
            old_background = str(row["background"])
            old_version = int(row["version"])
            old_deleted = _row_deleted(row)

        stale = (
            base_version is not None
            and not old_deleted
            and int(base_version) < old_version
        )

        final_pinned = bool(old_pinned) if pinned is None else bool(pinned)
        final_muted = bool(old_muted) if muted is None else bool(muted)
        final_draft = str(old_draft or "") if draft is None else str(draft)
        final_alert = True if (old_alert is None and alert is None) else (
            bool(old_alert) if alert is None else bool(alert)
        )
        final_background = (
            (old_background or "") if background is None else str(background)
        )
        new_version = old_version + 1

        conn.execute(
            "INSERT INTO app_v18_thread_prefs"
            "(user_id,thread_id,pinned,muted,draft,alert,background,updated_at,version,deleted_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,NULL) ON CONFLICT(user_id,thread_id) DO UPDATE SET "
            "pinned=excluded.pinned,muted=excluded.muted,draft=excluded.draft,"
            "alert=excluded.alert,background=excluded.background,"
            "updated_at=excluded.updated_at,version=excluded.version,deleted_at=NULL",
            (
                user_id,
                thread_id,
                int(final_pinned),
                int(final_muted),
                final_draft,
                int(final_alert),
                final_background,
                ts,
                new_version,
            ),
        )
        # 合并值在内存中已确定，不再回读 SELECT（省一次 SQL）。
        return {
            "thread_id": thread_id,
            "pinned": final_pinned,
            "muted": final_muted,
            "draft": final_draft,
            "alert": final_alert,
            "background": final_background,
            "updated_at": ts,
            "version": new_version,
            "deleted": False,
            "stale": stale,
        }


def delete_thread_pref(user_id: int, thread_id: str) -> bool:
    """软删除：置墓碑并版本加一，保留行供增量拉取下发给各端清缓存。"""
    now = int(time.time())
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE app_v18_thread_prefs SET deleted_at=?, version=version+1, updated_at=? "
            "WHERE user_id=? AND thread_id=?",
            (now, now, user_id, thread_id),
        )
    return cur.rowcount > 0


def _avatar_dict(row: sqlite3.Row, *, stale: bool = False) -> dict[str, Any]:
    return {
        "character_id": str(row["character_id"]),
        "media_id": str(row["media_id"]),
        "updated_at": int(row["updated_at"]),
        "version": int(row["version"]),
        "deleted": _row_deleted(row),
        "stale": stale,
    }


def list_avatars(
    user_id: int, since_version: int | None = None
) -> list[dict[str, Any]]:
    with _connect() as conn:
        if since_version is None:
            rows = conn.execute(
                "SELECT * FROM app_v18_avatar_override "
                "WHERE user_id=? AND deleted_at IS NULL ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM app_v18_avatar_override "
                "WHERE user_id=? AND version>? ORDER BY version ASC",
                (user_id, since_version),
            ).fetchall()
    return [_avatar_dict(r) for r in rows]


def put_avatar(
    user_id: int,
    character_id: str,
    media_id: str,
    updated_at: int | None,
    base_version: int | None = None,
) -> dict[str, Any]:
    """LWW 写入头像覆盖；media_id 为空串表示清除该覆盖。"""
    ts = int(updated_at or time.time())
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_avatar_override WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
        if row is not None and ts <= int(row["updated_at"]):
            stale = base_version is not None and int(base_version) < int(row["version"])
            return _avatar_dict(row, stale=stale)

        old_version = 0 if row is None else int(row["version"])
        stale = (
            base_version is not None
            and row is not None
            and int(base_version) < old_version
        )
        new_version = old_version + 1
        conn.execute(
            "INSERT INTO app_v18_avatar_override"
            "(user_id,character_id,media_id,updated_at,version,deleted_at) "
            "VALUES(?,?,?,?,?,NULL) ON CONFLICT(user_id,character_id) DO UPDATE SET "
            "media_id=excluded.media_id,updated_at=excluded.updated_at,"
            "version=excluded.version,deleted_at=NULL",
            (user_id, character_id, media_id, ts, new_version),
        )
        saved = conn.execute(
            "SELECT * FROM app_v18_avatar_override WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
    return _avatar_dict(saved, stale=stale)


def put_avatars_bulk(
    user_id: int,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """批量写入头像覆盖：一次取回现存行，`executemany` 落库，避免逐条 SELECT+INSERT+SELECT 的 N+1。"""
    if not items:
        return []
    now = int(time.time())
    with _connect() as conn:
        existing = {
            str(r["character_id"]): r
            for r in conn.execute(
                "SELECT * FROM app_v18_avatar_override WHERE user_id=?", (user_id,)
            ).fetchall()
        }
        rows: list[tuple[Any, ...]] = []
        requested: list[str] = []
        for item in items:
            cid = str(item["character_id"])
            requested.append(cid)
            media_id = str(item.get("media_id") or "")
            ts = int(item.get("updated_at") or now)
            row = existing.get(cid)
            # 陈旧时间戳写不覆盖现存行；仍参与末尾回读，保证返回顺序与入参一致。
            if row is not None and ts <= int(row["updated_at"]):
                continue
            old_version = 0 if row is None else int(row["version"])
            rows.append((user_id, cid, media_id, ts, old_version + 1))
        if rows:
            conn.executemany(
                "INSERT INTO app_v18_avatar_override"
                "(user_id,character_id,media_id,updated_at,version,deleted_at) "
                "VALUES(?,?,?,?,?,NULL) ON CONFLICT(user_id,character_id) DO UPDATE SET "
                "media_id=excluded.media_id,updated_at=excluded.updated_at,"
                "version=excluded.version,deleted_at=NULL",
                rows,
            )
        # 批量回读：一条 `WHERE character_id IN (...)` 替代逐条 SELECT，消除 N+1。
        in_clause = ",".join("?" for _ in requested)
        got_rows = conn.execute(
            f"SELECT * FROM app_v18_avatar_override "
            f"WHERE user_id=? AND character_id IN ({in_clause})",
            (user_id, *requested),
        ).fetchall()
        by_id = {str(r["character_id"]): r for r in got_rows}
        saved: list[dict[str, Any]] = []
        for cid in requested:
            got = by_id.get(cid)
            if got is not None:
                saved.append(_avatar_dict(got))
    return saved
