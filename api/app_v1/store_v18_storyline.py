"""v18 持久层：剧情线树（章节 / 节点 / 走向）、世界书条目、关系自定义元数据。

背景与边界
----------
后端真实剧情线模型是角色卡上的 `storyline_config`（阶段 stages / 结局 ending，
见 `shisi/storyline/config.py`）；仓库此前**没有**章节-节点-走向树、世界书条目、
关系描述/标签的写入能力（world/ 域只有事件账本与状态投影，只读）。
本模块把 v1.8.0 剧情线编辑器与世界书/关系编辑所需的真实落库补齐：

- 全部走同步 sqlite3（与 `store.py` / `store_v17.py` 同风格），单文件 WAL；
- 每条记录强制 `user_id` + `character_id` 双过滤，跨用户/跨角色不串号；
- 表名一律 `app_v18_` 前缀；keys/tags 以 JSON 文本存库；
- 树以扁平三表存储（chapters / nodes / branches），装配时按 chapter_id /
  node_id 关联，与 App 侧 `StorylineDetail` 的扁平结构一致。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

from api.app_v1 import store

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_story_chapter (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  title TEXT NOT NULL,
  stage TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  ord INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  condition TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(user_id, character_id, id)
);
CREATE TABLE IF NOT EXISTS app_v18_story_node (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  tone TEXT NOT NULL DEFAULT '',
  ord INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  condition TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(user_id, character_id, id)
);
CREATE TABLE IF NOT EXISTS app_v18_story_branch (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  next_node_id TEXT NOT NULL DEFAULT '',
  label TEXT NOT NULL,
  condition TEXT NOT NULL DEFAULT '',
  ord INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(user_id, character_id, id)
);
CREATE TABLE IF NOT EXISTS app_v18_world_bible (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  title TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  keys TEXT NOT NULL DEFAULT '[]',
  enabled INTEGER NOT NULL DEFAULT 1,
  priority INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(user_id, character_id, id)
);
CREATE TABLE IF NOT EXISTS app_v18_relation_meta (
  user_id INTEGER NOT NULL,
  character_id TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '[]',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, character_id)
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
    conn = sqlite3.connect(store.db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> int:
    return int(time.time())


def _json_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value if str(x).strip()]
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _slug(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# ── 章节 ──────────────────────────────────────────────────────────────


def _chapter_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "character_id": str(row["character_id"]),
        "title": str(row["title"]),
        "stage": str(row["stage"] or ""),
        "summary": str(row["summary"] or ""),
        "order": int(row["ord"]),
        "enabled": bool(row["enabled"]),
        "condition": str(row["condition"] or ""),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_chapter(
    user_id: int,
    character_id: str,
    *,
    title: str,
    stage: str = "",
    summary: str = "",
    order: int = 0,
    enabled: bool = True,
    condition: str = "",
) -> dict[str, Any]:
    now = _now()
    chapter_id = _slug("ch")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_story_chapter"
            "(id,user_id,character_id,title,stage,summary,ord,enabled,condition,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                chapter_id,
                user_id,
                character_id,
                title[:200],
                stage[:120],
                summary[:2000],
                int(order or 0),
                1 if enabled else 0,
                condition[:500],
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_chapter WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, chapter_id),
        ).fetchone()
    return _chapter_row(row)


def list_chapters(user_id: int, character_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_story_chapter WHERE user_id=? AND character_id=? "
            "ORDER BY ord ASC, created_at ASC, id ASC",
            (user_id, character_id),
        ).fetchall()
    return [_chapter_row(r) for r in rows]


def get_chapter(user_id: int, character_id: str, chapter_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_story_chapter WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, chapter_id),
        ).fetchone()
    return _chapter_row(row) if row else None


def update_chapter(
    user_id: int,
    character_id: str,
    chapter_id: str,
    *,
    title: str | None,
    stage: str | None,
    summary: str | None,
    order: int | None,
    enabled: bool | None,
    condition: str | None,
) -> dict[str, Any] | None:
    existing = get_chapter(user_id, character_id, chapter_id)
    if existing is None:
        return None
    next_title = existing["title"] if title is None else str(title)[:200]
    next_stage = existing["stage"] if stage is None else str(stage)[:120]
    next_summary = existing["summary"] if summary is None else str(summary)[:2000]
    next_order = existing["order"] if order is None else int(order)
    next_enabled = existing["enabled"] if enabled is None else bool(enabled)
    next_condition = existing["condition"] if condition is None else str(condition)[:500]
    now = _now()
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_story_chapter SET title=?,stage=?,summary=?,ord=?,enabled=?,"
            "condition=?,updated_at=? WHERE user_id=? AND character_id=? AND id=?",
            (
                next_title,
                next_stage,
                next_summary,
                next_order,
                1 if next_enabled else 0,
                next_condition,
                now,
                user_id,
                character_id,
                chapter_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_chapter WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, chapter_id),
        ).fetchone()
    return _chapter_row(row)


def delete_chapter(user_id: int, character_id: str, chapter_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_story_chapter WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, chapter_id),
        )
        if not cur.rowcount:
            return False
        # 级联：章节下的节点、以及引用这些节点的走向一并删除。
        node_rows = conn.execute(
            "SELECT id FROM app_v18_story_node WHERE user_id=? AND character_id=? AND chapter_id=?",
            (user_id, character_id, chapter_id),
        ).fetchall()
        node_ids = [str(r["id"]) for r in node_rows]
        if node_ids:
            marks = ",".join("?" * len(node_ids))
            conn.execute(
                f"DELETE FROM app_v18_story_branch WHERE user_id=? AND character_id=? "
                f"AND (node_id IN ({marks}) OR next_node_id IN ({marks}))",
                (user_id, character_id, *node_ids, *node_ids),
            )
            conn.execute(
                "DELETE FROM app_v18_story_node WHERE user_id=? AND character_id=? AND chapter_id=?",
                (user_id, character_id, chapter_id),
            )
    return True


# ── 节点 ──────────────────────────────────────────────────────────────


def _node_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "character_id": str(row["character_id"]),
        "chapter_id": str(row["chapter_id"]),
        "title": str(row["title"]),
        "detail": str(row["detail"] or ""),
        "tone": str(row["tone"] or ""),
        "order": int(row["ord"]),
        "enabled": bool(row["enabled"]),
        "condition": str(row["condition"] or ""),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_node(
    user_id: int,
    character_id: str,
    *,
    chapter_id: str,
    title: str,
    detail: str = "",
    tone: str = "",
    order: int = 0,
    enabled: bool = True,
    condition: str = "",
) -> dict[str, Any] | None:
    if get_chapter(user_id, character_id, chapter_id) is None:
        return None
    now = _now()
    node_id = _slug("nd")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_story_node"
            "(id,user_id,character_id,chapter_id,title,detail,tone,ord,enabled,condition,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                node_id,
                user_id,
                character_id,
                chapter_id,
                title[:200],
                detail[:4000],
                tone[:120],
                int(order or 0),
                1 if enabled else 0,
                condition[:500],
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_node WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, node_id),
        ).fetchone()
    return _node_row(row)


def list_nodes(user_id: int, character_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_story_node WHERE user_id=? AND character_id=? "
            "ORDER BY chapter_id ASC, ord ASC, created_at ASC, id ASC",
            (user_id, character_id),
        ).fetchall()
    return [_node_row(r) for r in rows]


def get_node(user_id: int, character_id: str, node_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_story_node WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, node_id),
        ).fetchone()
    return _node_row(row) if row else None


def update_node(
    user_id: int,
    character_id: str,
    node_id: str,
    *,
    chapter_id: str | None,
    title: str | None,
    detail: str | None,
    tone: str | None,
    order: int | None,
    enabled: bool | None,
    condition: str | None,
) -> dict[str, Any] | None:
    existing = get_node(user_id, character_id, node_id)
    if existing is None:
        return None
    if chapter_id is not None and get_chapter(user_id, character_id, chapter_id) is None:
        return None
    next_chapter = existing["chapter_id"] if chapter_id is None else str(chapter_id)
    next_title = existing["title"] if title is None else str(title)[:200]
    next_detail = existing["detail"] if detail is None else str(detail)[:4000]
    next_tone = existing["tone"] if tone is None else str(tone)[:120]
    next_order = existing["order"] if order is None else int(order)
    next_enabled = existing["enabled"] if enabled is None else bool(enabled)
    next_condition = existing["condition"] if condition is None else str(condition)[:500]
    now = _now()
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_story_node SET chapter_id=?,title=?,detail=?,tone=?,ord=?,"
            "enabled=?,condition=?,updated_at=? WHERE user_id=? AND character_id=? AND id=?",
            (
                next_chapter,
                next_title,
                next_detail,
                next_tone,
                next_order,
                1 if next_enabled else 0,
                next_condition,
                now,
                user_id,
                character_id,
                node_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_node WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, node_id),
        ).fetchone()
    return _node_row(row)


def delete_node(user_id: int, character_id: str, node_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_story_node WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, node_id),
        )
        if not cur.rowcount:
            return False
        conn.execute(
            "DELETE FROM app_v18_story_branch WHERE user_id=? AND character_id=? "
            "AND (node_id=? OR next_node_id=?)",
            (user_id, character_id, node_id, node_id),
        )
    return True


# ── 走向（分支）───────────────────────────────────────────────────────


def _branch_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "character_id": str(row["character_id"]),
        "node_id": str(row["node_id"]),
        "next_node_id": str(row["next_node_id"] or ""),
        "label": str(row["label"]),
        "condition": str(row["condition"] or ""),
        "order": int(row["ord"]),
        "enabled": bool(row["enabled"]),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_branch(
    user_id: int,
    character_id: str,
    *,
    node_id: str,
    next_node_id: str = "",
    label: str,
    condition: str = "",
    order: int = 0,
    enabled: bool = True,
) -> dict[str, Any] | None:
    if get_node(user_id, character_id, node_id) is None:
        return None
    if next_node_id and get_node(user_id, character_id, next_node_id) is None:
        return None
    now = _now()
    branch_id = _slug("br")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_story_branch"
            "(id,user_id,character_id,node_id,next_node_id,label,condition,ord,enabled,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                branch_id,
                user_id,
                character_id,
                node_id,
                next_node_id,
                label[:200],
                condition[:500],
                int(order or 0),
                1 if enabled else 0,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_branch WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, branch_id),
        ).fetchone()
    return _branch_row(row)


def list_branches(user_id: int, character_id: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_story_branch WHERE user_id=? AND character_id=? "
            "ORDER BY ord ASC, created_at ASC, id ASC",
            (user_id, character_id),
        ).fetchall()
    return [_branch_row(r) for r in rows]


def update_branch(
    user_id: int,
    character_id: str,
    branch_id: str,
    *,
    node_id: str | None,
    next_node_id: str | None,
    label: str | None,
    condition: str | None,
    order: int | None,
    enabled: bool | None,
) -> dict[str, Any] | None:
    existing = _branch_get(user_id, character_id, branch_id)
    if existing is None:
        return None
    next_node = existing["node_id"] if node_id is None else str(node_id)
    next_next = existing["next_node_id"] if next_node_id is None else str(next_node_id)
    if get_node(user_id, character_id, next_node) is None:
        return None
    if next_next and get_node(user_id, character_id, next_next) is None:
        return None
    next_label = existing["label"] if label is None else str(label)[:200]
    next_condition = existing["condition"] if condition is None else str(condition)[:500]
    next_order = existing["order"] if order is None else int(order)
    next_enabled = existing["enabled"] if enabled is None else bool(enabled)
    now = _now()
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_story_branch SET node_id=?,next_node_id=?,label=?,condition=?,"
            "ord=?,enabled=?,updated_at=? WHERE user_id=? AND character_id=? AND id=?",
            (
                next_node,
                next_next,
                next_label,
                next_condition,
                next_order,
                1 if next_enabled else 0,
                now,
                user_id,
                character_id,
                branch_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_story_branch WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, branch_id),
        ).fetchone()
    return _branch_row(row)


def _branch_get(
    user_id: int, character_id: str, branch_id: str
) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_story_branch WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, branch_id),
        ).fetchone()
    return _branch_row(row) if row else None


def delete_branch(user_id: int, character_id: str, branch_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_story_branch WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, branch_id),
        )
    return cur.rowcount > 0


# ── 剧情线树装配（扁平三数组）─────────────────────────────────────────


def get_tree(user_id: int, character_id: str) -> dict[str, Any]:
    """装配章节 / 节点 / 走向扁平三数组；全部按 (user_id, character_id) 隔离。"""
    return {
        "character_id": character_id,
        "chapters": list_chapters(user_id, character_id),
        "nodes": list_nodes(user_id, character_id),
        "branches": list_branches(user_id, character_id),
    }


# ── 世界书条目 ─────────────────────────────────────────────────────────


def _bible_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "character_id": str(row["character_id"]),
        "title": str(row["title"]),
        "content": str(row["content"] or ""),
        "keys": _json_list(row["keys"]),
        "enabled": bool(row["enabled"]),
        "priority": int(row["priority"]),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def create_bible(
    user_id: int,
    character_id: str,
    *,
    title: str,
    content: str = "",
    keys: list[str] | None = None,
    enabled: bool = True,
    priority: int = 0,
) -> dict[str, Any]:
    now = _now()
    entry_id = _slug("wb")
    key_list = [str(k).strip() for k in (keys or []) if str(k).strip()]
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_world_bible"
            "(id,user_id,character_id,title,content,keys,enabled,priority,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                entry_id,
                user_id,
                character_id,
                title[:200],
                content[:4000],
                json.dumps(key_list, ensure_ascii=False),
                1 if enabled else 0,
                int(priority or 0),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_world_bible WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, entry_id),
        ).fetchone()
    return _bible_row(row)


def list_bible(
    user_id: int, character_id: str, key: str | None = None
) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM app_v18_world_bible WHERE user_id=? AND character_id=? "
            "ORDER BY priority DESC, created_at ASC, id ASC",
            (user_id, character_id),
        ).fetchall()
    entries = [_bible_row(r) for r in rows]
    if key:
        needle = str(key).strip()
        entries = [e for e in entries if needle in e["keys"]]
    return entries


def get_bible(
    user_id: int, character_id: str, entry_id: str
) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_world_bible WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, entry_id),
        ).fetchone()
    return _bible_row(row) if row else None


def update_bible(
    user_id: int,
    character_id: str,
    entry_id: str,
    *,
    title: str | None,
    content: str | None,
    keys: list[str] | None,
    enabled: bool | None,
    priority: int | None,
) -> dict[str, Any] | None:
    existing = get_bible(user_id, character_id, entry_id)
    if existing is None:
        return None
    next_title = existing["title"] if title is None else str(title)[:200]
    next_content = existing["content"] if content is None else str(content)[:4000]
    next_keys = existing["keys"] if keys is None else [str(k).strip() for k in keys if str(k).strip()]
    next_enabled = existing["enabled"] if enabled is None else bool(enabled)
    next_priority = existing["priority"] if priority is None else int(priority)
    now = _now()
    with _connect() as conn:
        conn.execute(
            "UPDATE app_v18_world_bible SET title=?,content=?,keys=?,enabled=?,priority=?,"
            "updated_at=? WHERE user_id=? AND character_id=? AND id=?",
            (
                next_title,
                next_content,
                json.dumps(next_keys, ensure_ascii=False),
                1 if next_enabled else 0,
                next_priority,
                now,
                user_id,
                character_id,
                entry_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_world_bible WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, entry_id),
        ).fetchone()
    return _bible_row(row)


def delete_bible(user_id: int, character_id: str, entry_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM app_v18_world_bible WHERE user_id=? AND character_id=? AND id=?",
            (user_id, character_id, entry_id),
        )
    return cur.rowcount > 0


# ── 关系自定义元数据 ───────────────────────────────────────────────────


def get_relation_meta(user_id: int, character_id: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT description, tags FROM app_v18_relation_meta "
            "WHERE user_id=? AND character_id=?",
            (user_id, character_id),
        ).fetchone()
    if row is None:
        return {"description": "", "tags": []}
    return {
        "description": str(row["description"] or ""),
        "tags": _json_list(row["tags"]),
    }


def put_relation_meta(
    user_id: int,
    character_id: str,
    *,
    description: str | None,
    tags: list[str] | None,
) -> dict[str, Any]:
    existing = get_relation_meta(user_id, character_id)
    next_description = existing["description"] if description is None else str(description)[:1000]
    next_tags = existing["tags"] if tags is None else [str(k).strip() for k in tags if str(k).strip()]
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_relation_meta"
            "(user_id,character_id,description,tags,updated_at) VALUES(?,?,?,?,?)",
            (
                user_id,
                character_id,
                next_description,
                json.dumps(next_tags, ensure_ascii=False),
                now,
            ),
        )
    return {"description": next_description, "tags": next_tags}
