"""v18 持久层：聊天记录管理（隐藏 / 收藏 / 审计）+ 线程内与全局搜索读取。

数据归属
--------
* `chat_history` 是内核结构化记忆的同源表（`data/sqlite.db`），经编排器
  `structured_memory` 连接读写；本文件**不另建消息表**。
* 隐藏、收藏、审计落在 App BFF 自己的 sqlite（与 `store.py` 同一文件，
  `AGF_APP_V1_DB` 隔离），表名统一 `app_v18_` 前缀。
* 所有查询强制 `user_id` 过滤；线程归属按 `session_id` 的 owner 复核，
  跨用户行一律不读、不删。

纪律：清空线程只删 `chat_history` 本人行与本线程隐藏行，**不动**
`user_facts` / 情景记忆 / 长期记忆。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from api.app_v1 import _db, store, store_v17
from utils.local_time import parse_storage_ts
from utils.session_key import owner_of

logger = logging.getLogger("api.app_v1.store_v18")

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

# 隐藏消息集合：线程级短 TTL 只读缓存；hide_message / clear_thread 本进程即时失效，
# 其他 worker 在 TTL（3s）内收敛到新值。
_HIDDEN_TTL_SEC = 3.0
_HIDDEN_CACHE: dict[tuple[int, str], tuple[float, set[str]]] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_message_hidden (
  user_id INTEGER NOT NULL,
  message_id TEXT NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, message_id)
);
CREATE TABLE IF NOT EXISTS app_v18_message_favorite (
  user_id INTEGER NOT NULL,
  message_id TEXT NOT NULL,
  character_id TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  ts INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, message_id)
);
CREATE TABLE IF NOT EXISTS app_v18_chat_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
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
def _connect() -> Any:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


# ── 内核结构化记忆连接 ──────────────────────────────────


def _structured_memory() -> Any:
    """从编排器取结构化记忆句柄（与 routes_chat._structured_memory 同口径）。"""
    from api.app_v1 import deps

    orch = deps.orchestrator()
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _ts_epoch(value: Any) -> int:
    parsed = parse_storage_ts(value)
    if parsed is None:
        return 0
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _snippet(text: str, query: str, width: int = 40, max_len: int = 80) -> str:
    """围绕命中词截取片段；无命中返回文本前段。空白归一。"""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    if not query:
        return text[:max_len]
    idx = text.lower().find(query.lower())
    if idx < 0:
        return text[:max_len]
    start = max(0, idx - width)
    end = min(len(text), idx + len(query) + width)
    snippet = text[start:end]
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet[:max_len]


# ── 消息解析（历史行 / client_msg_id / 回复 id 归一）─────


def _fetch_row(user_id: int, cid: str, row_id: int) -> dict[str, Any] | None:
    sm = _structured_memory()
    if sm is None:
        return None
    with sm.get_connection() as conn:
        row = conn.execute(
            "SELECT id, role, content, session_id, character_id, created_at "
            "FROM chat_history WHERE id=? AND character_id=?",
            (row_id, cid),
        ).fetchone()
    if row is None:
        return None
    if owner_of(str(row["session_id"] or "")) != user_id:
        return None
    return dict(row)


def resolve_message(user_id: int, cid: str, mid: str) -> dict[str, Any] | None:
    """把 App 侧消息 id 解析成归属本人的历史行；不属于本线程 / 已撤回 → None。"""
    from api.app_v1 import threads

    target = str(mid or "").strip()
    if not target:
        return None
    row_id = ""
    meta = threads.by_client_id(user_id, target)
    if meta is not None:
        meta_thread = str(meta.get("thread_id") or "")
        if meta_thread and meta_thread != f"chat:{cid}":
            return None
        if int(meta.get("recalled_at") or 0):
            return None
        row_id = str(meta.get("message_id") or "")
    elif target.isdigit():
        row_id = target
    if not row_id.isdigit():
        return None
    return _fetch_row(user_id, cid, int(row_id))


# ── 线程内搜索 ──────────────────────────────────────────


def search_thread(
    user_id: int,
    cid: str,
    query: str,
    limit: int,
    cursor: str = "",
) -> dict[str, Any]:
    """单聊线程内中文子串匹配；游标按历史行 id 倒序分页。"""
    sm = _structured_memory()
    if sm is None:
        return {"items": [], "next_cursor": None}
    sql = (
        "SELECT id, role, content, created_at, session_id, character_id "
        "FROM chat_history WHERE character_id=? AND session_id LIKE ? AND content LIKE ?"
    )
    params: list[Any] = [cid, f"{int(user_id)}:%", f"%{query}%"]
    if cursor:
        sql += " AND id < ?"
        params.append(int(cursor))
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with sm.get_connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        if owner_of(str(row["session_id"] or "")) != user_id:
            continue
        items.append(
            {
                "message_id": str(row["id"]),
                "role": str(row["role"] or ""),
                "snippet": _snippet(str(row["content"] or ""), query),
                "ts": _ts_epoch(row["created_at"]),
            }
        )
    next_cursor = str(rows[-1]["id"]) if len(rows) == limit else None
    return {"items": items, "next_cursor": next_cursor}


# ── 线程导出 / 清空 ─────────────────────────────────────


def list_thread_for_export(user_id: int, cid: str) -> list[dict[str, Any]]:
    """按时间正序取本线程本人全部历史行（导出用）。"""
    sm = _structured_memory()
    if sm is None:
        return []
    with sm.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, role, content, created_at, session_id, character_id "
            "FROM chat_history WHERE character_id=? AND session_id LIKE ? "
            "ORDER BY id ASC",
            (cid, f"{int(user_id)}:%"),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        if owner_of(str(row["session_id"] or "")) != user_id:
            continue
        out.append(
            {
                "message_id": str(row["id"]),
                "role": str(row["role"] or ""),
                "text": str(row["content"] or ""),
                "ts": _ts_epoch(row["created_at"]),
            }
        )
    return out


def clear_thread(user_id: int, cid: str) -> int:
    """删除该用户该线程的 `chat_history` 行与本线程隐藏行；返回删除条数。

    只按归属本人的行删；`user_facts` / 情景记忆 / 长期记忆一律不碰。
    """
    sm = _structured_memory()
    owned: list[int] = []
    if sm is not None:
        with sm.get_connection(write=True) as conn:
            rows = conn.execute(
                "SELECT id, session_id FROM chat_history WHERE character_id=? AND session_id LIKE ?",
                (cid, f"{int(user_id)}:%"),
            ).fetchall()
            owned = [int(r["id"]) for r in rows if owner_of(str(r["session_id"] or "")) == user_id]
            if owned:
                marks = ",".join("?" * len(owned))
                conn.execute(f"DELETE FROM chat_history WHERE id IN ({marks})", owned)
    with _connect() as conn:
        conn.execute(
            "DELETE FROM app_v18_message_hidden WHERE user_id=? AND thread_id=?",
            (user_id, f"chat:{cid}"),
        )
    _HIDDEN_CACHE.pop((user_id, f"chat:{cid}"), None)
    return len(owned)


# ── 转发 ────────────────────────────────────────────────


def _forward_content(source: dict[str, Any], source_label: str) -> str:
    return f"[转发自 {source_label}]\n{str(source.get('content') or '')}"


def forward_to_direct(
    user_id: int,
    target_cid: str,
    source: dict[str, Any],
    source_label: str,
) -> dict[str, Any]:
    """把原消息快照写进目标单聊线程；不触发 LLM 回复。"""
    from api.app_v1 import deps

    session_id = deps.ensure_session(user_id, "", target_cid)
    sm = _structured_memory()
    if sm is None:
        raise ValueError("memory unavailable")
    turn_id = uuid.uuid4().hex
    role = str(source.get("role") or "user")
    if role not in ("user", "assistant"):
        role = "user"
    with sm.get_connection(write=True) as conn:
        cur = conn.execute(
            "INSERT INTO chat_history(role, content, session_id, character_id, turn_id, channel) VALUES(?,?,?,?,?,?)",
            (
                role,
                _forward_content(source, source_label),
                session_id,
                target_cid,
                turn_id,
                "app",
            ),
        )
        row_id = int(cur.lastrowid or 0)
    return {"message_id": str(row_id), "session_id": session_id}


def forward_to_group(
    user_id: int,
    room_id: str,
    source: dict[str, Any],
    source_label: str,
) -> dict[str, Any] | None:
    """把原消息快照追加进目标群 transcript；房间不存在返回 None（路由 404）。"""
    from group_runtime import service as group_service
    from group_runtime.models import GroupEvent, new_event_id, now_ts

    store_ = group_service.get_store()
    room = store_.get_room(user_id, room_id)
    if room is None:
        return None
    evt = GroupEvent(
        id=new_event_id(),
        room_id=room_id,
        ts=now_ts(),
        sender_id=f"user:{user_id}",
        text=_forward_content(source, source_label),
        reply_to=str(source.get("id") or ""),
    )
    store_.append_event(user_id, evt)
    return {"message_id": evt.id, "session_id": room_id}


# ── 隐藏（用户侧删除）─────────────────────────────────────


def hide_message(user_id: int, message_id: str, thread_id: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_message_hidden(user_id, message_id, thread_id, created_at) VALUES(?,?,?,?)",
            (user_id, str(message_id), thread_id, int(time.time())),
        )
    _HIDDEN_CACHE.pop((user_id, thread_id), None)


def hidden_message_ids(user_id: int, session_id: str = "") -> set[str]:
    """该用户被隐藏的消息行 id；传 `session_id` 时只返回其绑定线程内的。

    挂载点：`routes_chat.get_thread` 在组装 bubbles 前按本集合过滤历史行
    （见交付报告 §5）。
    """
    from api.app_v1 import threads

    thread_id = ""
    sid = str(session_id or "").strip()
    if sid:
        thread_id = threads.thread_id_for_session(user_id, sid)
    ck = (user_id, thread_id)
    cached = _HIDDEN_CACHE.get(ck)
    if cached is not None and time.monotonic() - cached[0] < _HIDDEN_TTL_SEC:
        return set(cached[1])
    with _connect() as conn:
        if thread_id:
            rows = conn.execute(
                "SELECT message_id FROM app_v18_message_hidden WHERE user_id=? AND thread_id=?",
                (user_id, thread_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT message_id FROM app_v18_message_hidden WHERE user_id=?",
                (user_id,),
            ).fetchall()
    out = {str(r["message_id"]) for r in rows}
    _HIDDEN_CACHE[ck] = (time.monotonic(), out)
    return set(out)


# ── 收藏 ─────────────────────────────────────────────────


def add_favorite(
    user_id: int,
    message_id: str,
    character_id: str,
    text: str,
    role: str,
    ts: int,
) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_message_favorite"
            "(user_id, message_id, character_id, text, role, ts, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                user_id,
                str(message_id),
                character_id,
                str(text or "")[:10000],
                str(role or ""),
                int(ts or 0),
                int(time.time()),
            ),
        )


def remove_favorite(user_id: int, message_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_message_favorite WHERE user_id=? AND message_id=?",
            (user_id, str(message_id)),
        )
    return cur.rowcount > 0


def get_favorite(user_id: int, message_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_message_favorite WHERE user_id=? AND message_id=?",
            (user_id, str(message_id)),
        ).fetchone()
    return dict(row) if row else None


def list_favorites(
    user_id: int,
    limit: int,
    cursor: str = "",
) -> dict[str, Any]:
    """收藏列表按收藏时间倒序；游标为上一页末条的 created_at 时间戳。"""
    sql = "SELECT message_id, character_id, text, role, ts, created_at FROM app_v18_message_favorite WHERE user_id=?"
    params: list[Any] = [user_id]
    if cursor:
        sql += " AND created_at < ?"
        params.append(int(cursor))
    sql += " ORDER BY created_at DESC, message_id DESC LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    items = [
        {
            "message_id": str(r["message_id"]),
            "character_id": str(r["character_id"] or ""),
            "role": str(r["role"] or ""),
            "text": str(r["text"] or ""),
            "ts": int(r["ts"] or 0),
            "favorited_at": int(r["created_at"] or 0),
        }
        for r in rows
    ]
    next_cursor = str(rows[-1]["created_at"]) if len(rows) == limit else None
    return {"items": items, "next_cursor": next_cursor}


# ── 审计 ─────────────────────────────────────────────────


def record_audit(
    user_id: int,
    thread_id: str,
    action: str,
    detail: str = "",
) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_chat_audit(user_id, thread_id, action, detail, created_at) VALUES(?,?,?,?,?)",
            (user_id, thread_id, action, str(detail or ""), int(time.time())),
        )


# ── 全局搜索数据源 ────────────────────────────────────────


def search_all_messages(user_id: int, query: str, limit: int) -> list[dict[str, Any]]:
    """跨本人全部会话搜正文；每条带跳转会话的 path。"""
    sm = _structured_memory()
    if sm is None:
        return []
    with sm.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, role, content, created_at, session_id, character_id "
            "FROM chat_history WHERE session_id LIKE ? AND content LIKE ? "
            "ORDER BY id DESC LIMIT ?",
            (f"{int(user_id)}:%", f"%{query}%", limit),
        ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        if owner_of(str(row["session_id"] or "")) != user_id:
            continue
        cid = str(row["character_id"] or "")
        role = str(row["role"] or "")
        items.append(
            {
                "id": str(row["id"]),
                "title": "我" if role == "user" else cid,
                "snippet": _snippet(str(row["content"] or ""), query),
                "path": f"/chat/{cid}",
            }
        )
    return items


def search_moments(user_id: int, query: str, limit: int) -> list[dict[str, Any]]:
    """搜本人朋友圈动态文本（app_moments，同 App BFF sqlite）。"""
    with store_v17._connect() as conn:  # noqa: SLF001 —— 同一 sqlite 文件的既有连接
        rows = conn.execute(
            "SELECT id, character_id, text, ts FROM app_moments "
            "WHERE user_id=? AND text LIKE ? ORDER BY ts DESC LIMIT ?",
            (user_id, f"%{query}%", limit),
        ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "title": _snippet(str(r["text"] or ""), query, width=16, max_len=24),
            "snippet": _snippet(str(r["text"] or ""), query),
            "path": f"/moments/{r['character_id']}",
        }
        for r in rows
    ]


def _format_md_ts(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
