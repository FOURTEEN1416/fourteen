"""线程稳定性：App 的「一个会话对应一个 session」映射 + 消息元数据。

为什么需要这一层
----------------
上游编排器按 `session_id` 读写历史。App 1.2.0 每次发消息都传空 session，
`ensure_session` 就每次新建一个随机 session，于是第二轮读不到第一轮——
真实云端实测「蓝莓七号」在两轮之间丢失，就是这条链路断的。

本模块把 `(user_id, kind, target)` 钉到一个**长期复用**的 session 上：

    app_thread(user_id, kind, target) -> session_id

* 建表沿用 `store.py` 的同一个 sqlite 文件（测试经 `AGF_APP_V1_DB` 隔离）；
* `get_or_create` 是幂等的，并发下靠 `INSERT OR IGNORE` + 回读兜底；
* `reset` 产生新 session，用于「清空这段记忆」，老 session 不被复用但历史仍在，
  避免误删上游 `chat_history`。

另外两张表承载「字段存在但链路没通」的两件事：

* `app_message_meta` —— 引用回复的快照与撤回墓碑。上游 `chat_history` 表结构
  不归 App BFF 管，所以撤回不物理删除、只在 App 侧留墓碑，历史原文仍可追溯。
* `app_user_profile` —— 账号级自我介绍（见 `profile.py`，表在这里统一建）。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from api.app_v1 import _db, store

_LOCK = threading.Lock()
_INIT: set[str] = set()

# 会话绑定在 reset/purge 之前对 (user, kind, target) 稳定不变：进程内短 TTL 只读缓存，
# 避免线程加载 / 发消息重复 SELECT app_thread；本进程 reset/purge 即时失效，
# 其他 worker 在 TTL（20s）内收敛到新值。
_SESSION_TTL_SEC = 20.0
_SESSION_CACHE: dict[tuple[int, str, str], tuple[float, str]] = {}
# 角色风格配置：外观页改动后才变；读路径 write-through 缓存，put_style 本进程即时刷新，
# 其他 worker 在 TTL（20s）内收敛。
_STYLE_TTL_SEC = 20.0
_STYLE_CACHE: dict[tuple[int, str], tuple[float, dict[str, Any] | None]] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_thread(
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  target TEXT NOT NULL,
  session_id TEXT NOT NULL,
  gen INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, kind, target)
);
CREATE TABLE IF NOT EXISTS app_message_meta(
  user_id INTEGER NOT NULL,
  message_id TEXT NOT NULL,
  client_msg_id TEXT NOT NULL DEFAULT '',
  thread_id TEXT NOT NULL DEFAULT '',
  reply_to TEXT NOT NULL DEFAULT '',
  reply_text TEXT NOT NULL DEFAULT '',
  reply_sender TEXT NOT NULL DEFAULT '',
  recalled_at INTEGER NOT NULL DEFAULT 0,
  recalled_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_app_message_meta_client
  ON app_message_meta(user_id, client_msg_id);
CREATE TABLE IF NOT EXISTS app_media(
  media_id TEXT NOT NULL PRIMARY KEY,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  mime TEXT NOT NULL,
  data BLOB NOT NULL,
  size INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_user_profile(
  user_id INTEGER NOT NULL PRIMARY KEY,
  self_intro TEXT NOT NULL DEFAULT '',
  nickname TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  occupation TEXT NOT NULL DEFAULT '',
  rhythm TEXT NOT NULL DEFAULT '',
  preferences TEXT NOT NULL DEFAULT '',
  boundaries TEXT NOT NULL DEFAULT '',
  important_people TEXT NOT NULL DEFAULT '',
  recent TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_style_profile(
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, character_id)
);
"""


# app_message_meta 新增列（多模态消息）；旧库用 PRAGMA table_info 做向后兼容 ALTER。
_META_COLUMNS: dict[str, str] = {
    "message_type": "TEXT NOT NULL DEFAULT 'text'",
    "media_id": "TEXT NOT NULL DEFAULT ''",
    "media_mime": "TEXT NOT NULL DEFAULT ''",
    "media_duration_ms": "INTEGER NOT NULL DEFAULT 0",
    "sticker_id": "TEXT NOT NULL DEFAULT ''",
    "voice_text": "TEXT NOT NULL DEFAULT ''",
    "voice_media_id": "TEXT NOT NULL DEFAULT ''",
    "voice_mime": "TEXT NOT NULL DEFAULT ''",
    "voice_duration_ms": "INTEGER NOT NULL DEFAULT 0",
    "voice_segments": "TEXT NOT NULL DEFAULT ''",
    "media_filename": "TEXT NOT NULL DEFAULT ''",
}


def _ensure() -> None:
    key = str(store.db_path().resolve())
    if key in _INIT:
        return
    with _LOCK:
        if key in _INIT:
            return
        with sqlite3.connect(store.db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            existing = {
                row[1] for row in conn.execute("PRAGMA table_info(app_message_meta)")
            }
            for column, ddl in _META_COLUMNS.items():
                if column not in existing:
                    conn.execute(
                        f"ALTER TABLE app_message_meta ADD COLUMN {column} {ddl}"
                    )
            media_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(app_media)")
            }
            if "filename" not in media_cols:
                conn.execute(
                    "ALTER TABLE app_media ADD COLUMN filename TEXT NOT NULL DEFAULT ''"
                )
            conn.commit()
        _INIT.add(key)


@contextmanager
def _connect() -> Any:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


def thread_id(kind: str, target: str) -> str:
    """线程标识：单聊 `chat:<cid>`，多人 `group:<room_id>`。"""
    return f"chat:{target}" if kind == "direct" else f"group:{target}"


# ── session 映射 ──────────────────────────────────────


def get_session(user_id: int, kind: str, target: str) -> str:
    """只读：已绑定的 session（没有则空串）。"""
    key = (user_id, kind, target)
    cached = _SESSION_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < _SESSION_TTL_SEC:
        return cached[1]
    with _connect() as conn:
        row = conn.execute(
            "SELECT session_id FROM app_thread WHERE user_id=? AND kind=? AND target=?",
            (user_id, kind, target),
        ).fetchone()
    value = str(row["session_id"]) if row else ""
    _SESSION_CACHE[key] = (time.monotonic(), value)
    return value


def thread_id_for_session(user_id: int, session_id: str) -> str:
    """按已绑定的 session_id 反查 thread_id（单条索引查询，不整表列举会话）。"""
    sid = str(session_id or "").strip()
    if not sid:
        return ""
    with _connect() as conn:
        row = conn.execute(
            "SELECT kind, target FROM app_thread WHERE user_id=? AND session_id=?",
            (user_id, sid),
        ).fetchone()
    if not row:
        return ""
    return thread_id(row["kind"], row["target"])


def get_or_create(user_id: int, kind: str, target: str) -> str:
    """幂等取 session：有就复用，没有才新建并落库。

    这是 P0-1 的核心修法：同一 (user, kind, target) 永远拿到同一个 session_id，
    所以第二轮一定能读到第一轮的历史。
    """
    existing = get_session(user_id, kind, target)
    if existing:
        _SESSION_CACHE[(user_id, kind, target)] = (time.monotonic(), existing)
        return existing

    from api.app_v1 import deps

    session_id = deps.new_session(user_id, channel="app")
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO app_thread(user_id,kind,target,session_id,gen,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, kind, target, session_id, 1, now, now),
        )
    # 并发下可能被别人先插入，回读一次以库为准（保证所有请求见到同一个值）
    resolved = get_session(user_id, kind, target) or session_id
    _SESSION_CACHE[(user_id, kind, target)] = (time.monotonic(), resolved)
    return resolved


def reset(user_id: int, kind: str, target: str) -> str:
    """换一个全新 session（「清空这段记忆」用）；老历史的归属不变。"""
    from api.app_v1 import deps

    session_id = deps.new_session(user_id, channel="app")
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_thread(user_id,kind,target,session_id,gen,created_at,updated_at) "
            "VALUES(?,?,?,?,1,?,?) "
            "ON CONFLICT(user_id,kind,target) DO UPDATE SET "
            "session_id=excluded.session_id, gen=app_thread.gen+1, updated_at=excluded.updated_at",
            (user_id, kind, target, session_id, now, now),
        )
    _SESSION_CACHE.pop((user_id, kind, target), None)
    return session_id


def purge(user_id: int, kind: str, target: str) -> dict[str, int]:
    """删除角色时清账：解绑该线程的 session 与消息元数据（不动物业上游历史）。"""
    tid = thread_id(kind, target)
    receipt: dict[str, int] = {}
    with _connect() as conn:
        receipt["threads"] = int(
            conn.execute(
                "DELETE FROM app_thread WHERE user_id=? AND kind=? AND target=?",
                (user_id, kind, target),
            ).rowcount or 0
        )
        receipt["meta"] = int(
            conn.execute(
                "DELETE FROM app_message_meta WHERE user_id=? AND thread_id=?",
                (user_id, tid),
            ).rowcount or 0
        )
    _SESSION_CACHE.pop((user_id, kind, target), None)
    return receipt


def owns(user_id: int, session_id: str) -> bool:
    """校验 session 属于该用户（防越权复用别人的会话）。"""
    from utils.session_key import owner_of

    sid = str(session_id or "").strip()
    if not sid:
        return False
    owner = owner_of(sid)
    return owner is not None and int(owner) == int(user_id)


def list_sessions(user_id: int) -> list[dict[str, Any]]:
    """bootstrap 用：这个账号所有已绑定的线程与 session。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT kind,target,session_id,gen,updated_at FROM app_thread "
            "WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        kind = str(row["kind"])
        target = str(row["target"])
        out.append(
            {
                "thread_id": thread_id(kind, target),
                "kind": kind,
                "target": target,
                "character_id": target if kind == "direct" else None,
                "room_id": target if kind != "direct" else None,
                "session_id": str(row["session_id"]),
                "gen": int(row["gen"]),
            }
        )
    return out


def touch(user_id: int, kind: str, target: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE app_thread SET updated_at=? WHERE user_id=? AND kind=? AND target=?",
            (int(time.time()), user_id, kind, target),
        )


# ── 消息元数据（引用 / 撤回墓碑）────────────────────────


def put_meta(
    user_id: int,
    message_id: str,
    *,
    client_msg_id: str = "",
    thread: str = "",
    reply_to: str = "",
    reply_text: str = "",
    reply_sender: str = "",
    message_type: str = "text",
    media_id: str = "",
    media_mime: str = "",
    media_duration_ms: int = 0,
    sticker_id: str = "",
    voice_text: str = "",
    voice_media_id: str = "",
    voice_mime: str = "",
    voice_duration_ms: int = 0,
    voice_segments: str = "",
    media_filename: str = "",
) -> None:
    if not message_id:
        return
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_message_meta(user_id,message_id,client_msg_id,thread_id,"
            "reply_to,reply_text,reply_sender,recalled_at,recalled_by,created_at,"
            "message_type,media_id,media_mime,media_duration_ms,sticker_id,"
            "voice_text,voice_media_id,voice_mime,voice_duration_ms,voice_segments,"
            "media_filename) "
            "VALUES(?,?,?,?,?,?,?,0,'',?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,message_id) DO UPDATE SET "
            "client_msg_id=excluded.client_msg_id, thread_id=excluded.thread_id, "
            "reply_to=excluded.reply_to, reply_text=excluded.reply_text, "
            "reply_sender=excluded.reply_sender, "
            "message_type=excluded.message_type, media_id=excluded.media_id, "
            "media_mime=excluded.media_mime, media_duration_ms=excluded.media_duration_ms, "
            "sticker_id=excluded.sticker_id, voice_text=excluded.voice_text, "
            "voice_media_id=excluded.voice_media_id, voice_mime=excluded.voice_mime, "
            "voice_duration_ms=excluded.voice_duration_ms, "
            "voice_segments=excluded.voice_segments, media_filename=excluded.media_filename",
            (
                user_id,
                message_id,
                client_msg_id or "",
                thread or "",
                reply_to or "",
                reply_text or "",
                reply_sender or "",
                int(time.time()),
                message_type or "text",
                media_id or "",
                media_mime or "",
                int(media_duration_ms or 0),
                sticker_id or "",
                voice_text or "",
                voice_media_id or "",
                voice_mime or "",
                int(voice_duration_ms or 0),
                voice_segments or "",
                media_filename or "",
            ),
        )


def meta_of(user_id: int, message_ids: list[str]) -> dict[str, dict[str, Any]]:
    """批量取元数据，避免逐条查询（历史分页一次 30 条）。"""
    ids = [str(m) for m in message_ids if str(m)]
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM app_message_meta WHERE user_id=? AND message_id IN ({placeholders})",
            (user_id, *ids),
        ).fetchall()
    return {str(r["message_id"]): dict(r) for r in rows}


def by_client_id(user_id: int, client_msg_id: str) -> dict[str, Any] | None:
    if not client_msg_id:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_message_meta WHERE user_id=? AND client_msg_id=? "
            "ORDER BY created_at DESC LIMIT 1",
            (user_id, client_msg_id),
        ).fetchone()
    return dict(row) if row else None


def recall(user_id: int, message_id: str, by: str = "user") -> bool:
    """打墓碑；不物理删上游历史。已撤回的重复调用返回 True（幂等）。"""
    with _connect() as conn:
        row = conn.execute(
            "SELECT recalled_at FROM app_message_meta WHERE user_id=? AND message_id=?",
            (user_id, message_id),
        ).fetchone()
        if row is None:
            # 没有 meta 也给一条墓碑记录，保证前端能看到状态
            conn.execute(
                "INSERT INTO app_message_meta(user_id,message_id,recalled_at,recalled_by,"
                "created_at) VALUES(?,?,?,?,?)",
                (user_id, message_id, int(time.time()), by, int(time.time())),
            )
            return True
        if int(row["recalled_at"] or 0):
            return True
        conn.execute(
            "UPDATE app_message_meta SET recalled_at=?, recalled_by=? "
            "WHERE user_id=? AND message_id=?",
            (int(time.time()), by, user_id, message_id),
        )
    return True


# ── 媒体附件（app_media）─────────────────────────────────


def save_media(
    user_id: int,
    kind: str,
    mime: str,
    data: bytes,
    duration_ms: int = 0,
    filename: str = "",
) -> dict[str, Any]:
    """落库一条媒体，返回上传响应（契约 §2）。"""
    import uuid

    media_id = f"md_{uuid.uuid4().hex[:12]}"
    now = int(time.time())
    safe_name = str(filename or "").strip()[:255]
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_media(media_id,user_id,kind,mime,data,size,duration_ms,"
            "filename,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (media_id, user_id, kind, mime, data, len(data), int(duration_ms or 0),
             safe_name, now),
        )
    return {
        "media_id": media_id,
        "kind": kind,
        "mime": mime,
        "size": len(data),
        "duration_ms": int(duration_ms or 0),
        "filename": safe_name,
    }


def get_media(user_id: int, media_id: str) -> dict[str, Any] | None:
    """按归属取媒体；不存在 / 非本人返回 None（不泄露是否存在）。"""
    if not media_id:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT media_id,user_id,kind,mime,data,size,duration_ms,filename,created_at "
            "FROM app_media WHERE media_id=?",
            (str(media_id),),
        ).fetchone()
    if row is None or int(row["user_id"]) != int(user_id):
        return None
    return dict(row)


# ── 风格配置（角色级）──────────────────────────────────


def get_style(user_id: int, character_id: str) -> dict[str, Any] | None:
    import json

    key = (user_id, character_id)
    cached = _STYLE_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < _STYLE_TTL_SEC:
        return dict(cached[1]) if cached[1] is not None else None
    with _connect() as conn:
        row = conn.execute(
            "SELECT payload FROM app_style_profile WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
    if not row:
        _STYLE_CACHE[key] = (time.monotonic(), None)
        return None
    try:
        parsed: dict[str, Any] | None = json.loads(row["payload"])
    except (TypeError, ValueError):
        parsed = None
    _STYLE_CACHE[key] = (time.monotonic(), parsed)
    return dict(parsed) if parsed is not None else None


def put_style(user_id: int, character_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    import json

    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_style_profile(user_id,character_id,payload,updated_at)"
            " VALUES(?,?,?,?)",
            (user_id, character_id, json.dumps(payload, ensure_ascii=False), int(time.time())),
        )
    _STYLE_CACHE[(user_id, character_id)] = (time.monotonic(), dict(payload))
    return payload
