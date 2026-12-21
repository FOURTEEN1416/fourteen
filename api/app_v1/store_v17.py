"""v17 持久层：朋友圈 / 模块动作（契约 §9）。

1.2.0 真实云端 500 的根因
-------------------------
种子主键是 `seed_<character_id>_<idx>`，**全局唯一**。第二个用户给同一个角色
播种时必然 `UNIQUE constraint failed: app_moments.id`，而 `GET /moments` 在
请求里直接播种，于是整个朋友圈 500。

本版改动
--------
1. 主键改成 `seed_<user_id>_<character_id>_<idx>`，并加
   `UNIQUE(user_id, character_id, seed_index) WHERE seed_index > 0` 兜底；
2. 播种一律 `INSERT OR IGNORE`，第二次调用插入 0 条；老库里遗留的旧 id
   就地迁移成新 id（幂等，不丢数据）；
3. 从「只读的她的日常」扩成可用的朋友圈：用户发文字/无脸配图、点赞、评论、
   分页；`author_kind` 区分 `character` 与 `user`。

所有查询强制 `user_id` 过滤（同一台机器上多人共库也不串号）。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

from api.app_v1 import _db, store

logger = logging.getLogger("api.app_v1.store_v17")

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_moments (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  author_kind TEXT NOT NULL DEFAULT 'character',
  text TEXT NOT NULL,
  image_key TEXT,
  place TEXT NOT NULL DEFAULT '',
  mood TEXT NOT NULL DEFAULT '',
  ts INTEGER NOT NULL,
  likes INTEGER NOT NULL DEFAULT 0,
  seed_index INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_moment_likes (
  user_id INTEGER NOT NULL,
  moment_id TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, moment_id)
);
CREATE TABLE IF NOT EXISTS app_moment_comments (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  moment_id TEXT NOT NULL,
  author_kind TEXT NOT NULL DEFAULT 'user',
  author_name TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  reply_to TEXT NOT NULL DEFAULT '',
  ts INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_moment_comments
  ON app_moment_comments(user_id, moment_id, ts);
CREATE TABLE IF NOT EXISTS module_actions (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  module_id TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
"""

# 种子朋友圈：她的日常，像人写的，不用模板腔。image_key 只允许三值或 null。
# likes 为稳定初始值（0–5），不随时间漂移。
_SEED_MOMENTS: tuple[dict[str, Any], ...] = (
    {
        "text": "今天买到很甜的番茄，回来的路上一直在想晚饭怎么炒",
        "image_key": "life-tomato",
        "place": "菜市场",
        "mood": "满足",
        "likes": 4,
    },
    {
        "text": "桌角那盆小绿萝又冒了片新叶子，蹲下来看了好一会儿",
        "image_key": "life-desk",
        "place": "书桌",
        "mood": "松快",
        "likes": 2,
    },
    {
        "text": "傍晚的云压得很低，我站在窗前看了半集天",
        "image_key": "life-dusk",
        "place": "阳台",
        "mood": "安静",
        "likes": 3,
    },
    {
        "text": "泡了杯不太烫的茶，翻了半本旧小说，字居然都看得进去",
        "image_key": "life-desk",
        "place": "书桌",
        "mood": "平常",
        "likes": 1,
    },
    {
        "text": "楼下阿姨家的猫又溜上来，蹭了蹭我的裤腿，赖着不走",
        "image_key": None,
        "place": "楼下",
        "mood": "喜欢",
        "likes": 5,
    },
    {
        "text": "收拾桌子时翻出去年买的本子，还没用完，纸都有点发黄了",
        "image_key": "life-desk",
        "place": "书桌",
        "mood": "念旧",
        "likes": 0,
    },
)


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
            _migrate_columns(conn)
            conn.commit()
        _DB_INIT.add(key)


def _migrate_columns(conn: sqlite3.Connection) -> None:
    """给 1.2.0 的老库补列 + 修种子主键（幂等）。"""
    cols = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(app_moments)").fetchall()
    }
    if "seed_index" not in cols:
        conn.execute(
            "ALTER TABLE app_moments ADD COLUMN seed_index INTEGER NOT NULL DEFAULT 0"
        )
    if "author_kind" not in cols:
        conn.execute(
            "ALTER TABLE app_moments ADD COLUMN author_kind TEXT NOT NULL DEFAULT 'character'"
        )
    # 老 id：seed_<character_id>_<idx> → seed_<user_id>_<character_id>_<idx>
    rows = conn.execute(
        "SELECT id, user_id, character_id FROM app_moments WHERE id LIKE 'seed\\_%' ESCAPE '\\'"
    ).fetchall()
    for row in rows:
        old_id = str(row[0])
        tail = old_id.rsplit("_", 1)[-1]
        if not tail.isdigit():
            continue
        user_id = int(row[1] or 0)
        character_id = str(row[2] or "")
        new_id = f"seed_{user_id}_{character_id}_{tail}"
        if new_id == old_id:
            continue
        try:
            conn.execute(
                "UPDATE app_moments SET id=?, seed_index=? WHERE id=?",
                (new_id, int(tail), old_id),
            )
        except sqlite3.IntegrityError:
            # 新 id 已存在（重复播种过）→ 删掉这条历史残留，保留已有那条
            conn.execute("DELETE FROM app_moments WHERE id=?", (old_id,))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_app_moments_seed "
        "ON app_moments(user_id, character_id, seed_index) WHERE seed_index > 0"
    )


@contextmanager
def _connect() -> Any:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


async def ensure_tables(engine: Any) -> None:
    """幂等建表；`engine` 保留冻结签名，当前实现走本地 sqlite 文件。"""
    try:
        _ensure()
    except Exception:  # noqa: BLE001 —— 建表失败只记录，不阻断启动
        logger.warning("ensure_tables 失败", exc_info=True)


def _moment_row(row: sqlite3.Row, liked: bool, comment_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "character_id": str(row["character_id"]),
        "author_kind": str(row["author_kind"] or "character"),
        "text": str(row["text"]),
        "image_key": row["image_key"],
        "ts": int(row["ts"]),
        "likes": int(row["likes"]),
        "liked": liked,
        "place": str(row["place"] or ""),
        "mood": str(row["mood"] or ""),
        "comment_count": int(comment_count),
        # 微信朋友圈口径：评论随动态一次下发（单条 SQL 批量查，不产生 N+1），
        # 点赞名单由路由层按可见角色/账号昵称补齐。
        "comments": [],
        "likers": [],
    }


# ── 动态流 ────────────────────────────────────────────


async def list_moments(
    session: Any,
    user_id: int,
    character_id: str = "",
    limit: int = 20,
    before_ts: int = 0,
) -> list[dict[str, Any]]:
    """按时间倒序列出朋友圈。

    * 给了 `character_id` → 这个角色的动态 + 用户自己发的（同一屏里像真朋友圈）；
    * 没给 → 该账号看得到的全部动态（跨角色聚合）。
    `before_ts` 只取更早的动态（游标分页）。
    """
    limit = max(1, min(int(limit or 20), 50))
    before_ts = max(0, int(before_ts or 0))
    # 单条 SQL 带回「我是否点过赞」与「评论数」，避免每行再查两次（N+1）。
    sql = (
        "SELECT m.id, m.character_id, m.author_kind, m.text, m.image_key, m.place, m.mood, "
        "m.ts, m.likes, "
        "EXISTS(SELECT 1 FROM app_moment_likes l WHERE l.user_id=? AND l.moment_id=m.id) "
        "AS liked, "
        "(SELECT COUNT(*) FROM app_moment_comments c WHERE c.user_id=? AND c.moment_id=m.id) "
        "AS comment_count "
        "FROM app_moments m WHERE m.user_id=? "
    )
    params: list[Any] = [user_id, user_id, user_id]
    if character_id:
        sql += "AND (m.character_id=? OR m.author_kind='user') "
        params.append(character_id)
    if before_ts:
        sql += "AND m.ts < ? "
        params.append(before_ts)
    sql += "ORDER BY m.ts DESC, m.id DESC LIMIT ?"
    params.append(limit)

    with _connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        ids = [str(r["id"]) for r in rows]
        comments_by: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
        if ids:
            marks = ",".join("?" * len(ids))
            crows = conn.execute(
                "SELECT * FROM app_moment_comments "
                f"WHERE user_id=? AND moment_id IN ({marks}) ORDER BY ts ASC, id ASC",
                (user_id, *ids),
            ).fetchall()
            for cr in crows:
                comments_by.setdefault(str(cr["moment_id"]), []).append(_comment_row(cr))
    out: list[dict[str, Any]] = []
    for row in rows:
        item = _moment_row(row, bool(row["liked"]), int(row["comment_count"] or 0))
        item["comments"] = comments_by.get(item["id"], [])
        out.append(item)
    return out


async def create_moment(
    session: Any,
    user_id: int,
    character_id: str,
    text: str,
    image_key: str | None = None,
    place: str = "",
    mood: str = "",
) -> dict[str, Any]:
    """发一条动态（作者的 `user`）。落库即可见，不做异步。"""
    body = str(text or "").strip()
    if not body:
        raise ValueError("empty text")
    moment_id = f"u_{user_id}_{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_moments(id,user_id,character_id,author_kind,text,image_key,"
            "place,mood,ts,likes,seed_index,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                moment_id,
                user_id,
                character_id,
                "user",
                body[:1000],
                image_key or None,
                place or "",
                mood or "",
                now,
                0,
                0,
                now,
            ),
        )
        row = conn.execute(
            "SELECT id, character_id, author_kind, text, image_key, place, mood, ts, likes "
            "FROM app_moments WHERE user_id=? AND id=?",
            (user_id, moment_id),
        ).fetchone()
    return _moment_row(row, False, 0)


async def get_moment(session: Any, user_id: int, moment_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, character_id, author_kind, text, image_key, place, mood, ts, likes "
            "FROM app_moments WHERE user_id=? AND id=?",
            (user_id, moment_id),
        ).fetchone()
    if row is None:
        return None
    return _moment_row(row, False)


async def delete_moment(session: Any, user_id: int, moment_id: str) -> bool:
    """只能删自己发的（种子的她的日常不可删）。"""
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_moments WHERE user_id=? AND id=? AND author_kind='user'",
            (user_id, moment_id),
        )
        if cur.rowcount:
            conn.execute(
                "DELETE FROM app_moment_comments WHERE user_id=? AND moment_id=?",
                (user_id, moment_id),
            )
    return cur.rowcount > 0


# ── 点赞 ──────────────────────────────────────────────


async def like_moment(
    session: Any,
    user_id: int,
    moment_id: str,
    on: bool,
) -> dict[str, Any] | None:
    """点赞/取消点赞；动态不属于该用户时返回 None。

    点赞数以点赞表计数为准并回写 `app_moments.likes`，保证重复调用结果稳定。
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, likes FROM app_moments WHERE user_id=? AND id=?",
            (user_id, moment_id),
        ).fetchone()
        if row is None:
            return None
        now = int(time.time())
        liked_before = conn.execute(
            "SELECT 1 FROM app_moment_likes WHERE user_id=? AND moment_id=?",
            (user_id, moment_id),
        ).fetchone() is not None
        if on:
            conn.execute(
                "INSERT OR IGNORE INTO app_moment_likes(user_id, moment_id, created_at) "
                "VALUES(?,?,?)",
                (user_id, moment_id, now),
            )
        else:
            conn.execute(
                "DELETE FROM app_moment_likes WHERE user_id=? AND moment_id=?",
                (user_id, moment_id),
            )
        next_likes = int(row["likes"])
        if on and not liked_before:
            next_likes += 1
        elif not on and liked_before:
            next_likes = max(0, next_likes - 1)
        conn.execute(
            "UPDATE app_moments SET likes=? WHERE id=?",
            (next_likes, moment_id),
        )
        return {"moment_id": str(moment_id), "likes": next_likes, "liked": bool(on)}


# ── 评论 ──────────────────────────────────────────────


def _comment_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "moment_id": str(row["moment_id"]),
        "author_kind": str(row["author_kind"] or "user"),
        "author_name": str(row["author_name"] or ""),
        "text": str(row["text"]),
        "reply_to": str(row["reply_to"] or ""),
        "ts": int(row["ts"]),
    }


async def list_comments(
    session: Any, user_id: int, moment_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit or 50), 100))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_moment_comments WHERE user_id=? AND moment_id=? "
            "ORDER BY ts ASC, id ASC LIMIT ?",
            (user_id, moment_id, limit),
        ).fetchall()
    return [_comment_row(r) for r in rows]


async def add_comment(
    session: Any,
    user_id: int,
    moment_id: str,
    text: str,
    *,
    author_kind: str = "user",
    author_name: str = "",
    reply_to: str = "",
) -> dict[str, Any] | None:
    body = str(text or "").strip()
    if not body:
        return None
    with _connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM app_moments WHERE user_id=? AND id=?",
            (user_id, moment_id),
        ).fetchone()
        if exists is None:
            return None
        comment_id = f"c_{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        conn.execute(
            "INSERT INTO app_moment_comments(id,user_id,moment_id,author_kind,author_name,"
            "text,reply_to,ts,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                comment_id,
                user_id,
                moment_id,
                author_kind,
                author_name,
                body[:300],
                reply_to or "",
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_moment_comments WHERE user_id=? AND id=?",
            (user_id, comment_id),
        ).fetchone()
    return _comment_row(row)


# ── 种子 ──────────────────────────────────────────────


# 已播种过的 (user_id, character_id)：旧实现每次拉动态都重跑 6 条
# INSERT OR IGNORE，命中已有行时仍各做一次写尝试。这里先查存在性，
# 已播种的键直接跳过，避免每请求重复写探测。
_SEEDED_MOMENTS: set[tuple[int, str]] = set()


async def seed_moments(session: Any, user_id: int, character_id: str) -> int:
    """幂等种子：每个 (user_id, character_id) 补足 6 条日常动态。

    返回本次实际插入条数。用 `INSERT OR IGNORE` + 唯一索引兜底，
    所以两个用户请求同一个角色不会互相冲突（1.2.0 的 500 就死在这里）。
    """
    key = (user_id, character_id)
    if key in _SEEDED_MOMENTS:
        return 0
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM app_moments WHERE user_id=? AND character_id=? AND seed_index>0 LIMIT 1",
            (user_id, character_id),
        ).fetchone()
        if row is not None:
            _SEEDED_MOMENTS.add(key)
            return 0
    now = int(time.time())
    inserted = 0
    with _connect() as conn:
        for idx, seed in enumerate(_SEED_MOMENTS):
            seed_index = idx + 1
            moment_id = f"seed_{user_id}_{character_id}_{seed_index}"
            cur = conn.execute(
                "INSERT OR IGNORE INTO app_moments(id,user_id,character_id,author_kind,text,"
                "image_key,place,mood,ts,likes,seed_index,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    moment_id,
                    user_id,
                    character_id,
                    "character",
                    seed["text"],
                    seed["image_key"],
                    seed["place"],
                    seed["mood"],
                    now - idx * 86400,
                    int(seed["likes"]),
                    seed_index,
                    now,
                ),
            )
            inserted += max(0, cur.rowcount)
    _SEEDED_MOMENTS.add(key)
    return inserted


# ── 模块动作审计 ──────────────────────────────────────


async def record_module_action(
    session: Any,
    user_id: int,
    action_id: str,
    character_id: str,
    module_id: str,
    status: str,
    detail: str = "",
) -> None:
    """落一条能力模块动作审计记录（幂等：同 action_id 覆盖写）。"""
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO module_actions(id, user_id, character_id, module_id, "
            "status, detail, created_at) VALUES(?,?,?,?,?,?,?)",
            (
                action_id,
                user_id,
                character_id,
                module_id,
                status,
                detail or "",
                int(time.time()),
            ),
        )


async def list_module_actions(session: Any, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit or 50), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, character_id, module_id, status, detail, created_at "
            "FROM module_actions WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]
