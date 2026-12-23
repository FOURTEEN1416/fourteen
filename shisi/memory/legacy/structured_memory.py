from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from utils import session_key as session_key_mod
from utils.local_time import (
    local_day_utc_bounds,
    local_text_to_utc_text,
    now_utc_naive,
    to_utc_naive,
    utc_text_to_local_text,
)

_DB_DEFAULT = "./data/sqlite.db"
def default_db_path():
    from pathlib import Path as _Path

    from utils.project_paths import PROJECT_ROOT
    p = _Path(_DB_DEFAULT)
    return p if p.is_absolute() else PROJECT_ROOT / p
logger = logging.getLogger("structured_memory")
def _write_jsonl_backup(kind: str, rows: list[dict[str, Any]], backup_dir: Any = None) -> str | None:
    if not rows:
        return None
    from pathlib import Path
    if backup_dir is not None:
        root = Path(backup_dir)
    else:
        from utils.project_paths import project_path
        root = project_path("data", "backups", "memory_lifecycle")
    root.mkdir(parents=True, exist_ok=True)
    stamp = now_utc_naive().strftime("%Y%m%dT%H%M%S%f")
    path = root / f"{kind}_{stamp}.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    return str(path.resolve())
_structured_memory_instances: list[StructuredMemory] = []
_instances_lock = threading.Lock()
def _register_structured_memory(instance: StructuredMemory) -> None:
    with _instances_lock:
        if instance not in _structured_memory_instances:
            _structured_memory_instances.append(instance)
def _unregister_structured_memory(instance: StructuredMemory) -> None:
    with _instances_lock:
        if instance in _structured_memory_instances:
            _structured_memory_instances.remove(instance)
def _close_all_structured_memory() -> None:
    with _instances_lock:
        instances = _structured_memory_instances.copy()
    for instance in instances:
        try:
            instance.close()
            logger.debug("StructuredMemory 连接已关闭: %s", instance.db_path)
        except Exception as e:  # noqa: BLE001
            logger.warning("关闭 StructuredMemory 连接时出错: %s", e)
atexit.register(_close_all_structured_memory)
class StructuredMemory:
    def __init__(self, db_path: str | None = None):
        db_path = db_path or _DB_DEFAULT
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._connection = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._write_lock = threading.RLock()
        self._closed = False
        _register_structured_memory(self)
        self._init_db()
        logger.info("StructuredMemory ready: %s", self.db_path)
    def close(self):
        if self._closed:
            return
        with self._write_lock:
            if self._connection:
                try:
                    self._connection.close()
                    logger.debug("SQLite 连接已关闭: %s", self.db_path)
                except Exception as e:  # noqa: BLE001
                    logger.warning("关闭 SQLite 连接时出错: %s", e)
                finally:
                    self._connection = None
                    self._closed = True
        _unregister_structured_memory(self)
    def __del__(self):
        self.close()
    def _init_db(self) -> None:
        with self._conn() as conn:
            assert conn is not None
            self._heal_facts_fts(conn)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS user_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    source TEXT DEFAULT '',
                    character_id TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    emotion_tag TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS fact_deletion_watermarks (
                    user_key TEXT NOT NULL,
                    fact TEXT NOT NULL,
                    through_chat_id INTEGER NOT NULL,
                    PRIMARY KEY(user_key, fact)
                );

                CREATE TABLE IF NOT EXISTS user_identity_map (
                    user_key TEXT PRIMARY KEY,
                    identity_id TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_user_identity_map_group
                    ON user_identity_map(identity_id);

                CREATE TABLE IF NOT EXISTS memory_extraction_progress (
                    session_id TEXT NOT NULL,
                    character_id TEXT NOT NULL,
                    last_id INTEGER NOT NULL DEFAULT 0,
                    claim_token TEXT NOT NULL DEFAULT '',
                    lease_until TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(session_id, character_id)
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    trigger_time TIMESTAMP,
                    active BOOLEAN DEFAULT 1,
                    triggered BOOLEAN DEFAULT 0,
                    session_key TEXT DEFAULT '',
                    user_id INTEGER,
                    status TEXT DEFAULT 'pending',
                    delivered_at TIMESTAMP,
                    fail_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS pending_intents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_key TEXT NOT NULL,
                    user_id INTEGER,
                    intent TEXT NOT NULL DEFAULT 'set_reminder',
                    slots_json TEXT NOT NULL DEFAULT '{}',
                    ask_count INTEGER NOT NULL DEFAULT 0,
                    last_question TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_pending_intents_session
                    ON pending_intents(session_key, status);
                CREATE INDEX IF NOT EXISTS idx_reminders_due
                    ON reminders(trigger_time, active, triggered);

                CREATE TABLE IF NOT EXISTS persona_evolution_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dimension TEXT NOT NULL,
                    before_val REAL NOT NULL,
                    after_val REAL NOT NULL,
                    delta REAL NOT NULL,
                    trigger_reason TEXT DEFAULT '',
                    llm_reasoning TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                -- 2026-11-21 可观测性批：tool_call_log 全仓零读写、生产/本地 0 行，
                -- 已按 DELETION_LOG 退役。存量表由 scripts/retire_tool_call_log.py
                -- 迁移删除；此处不得再建表，否则 DROP 后会被下次启动复活。

                CREATE TABLE IF NOT EXISTS reflections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    session_id TEXT DEFAULT '',
                    source_fact_ids TEXT DEFAULT '[]',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS trace_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id TEXT NOT NULL,
                    node TEXT NOT NULL,
                    duration_ms REAL DEFAULT 0,
                    metadata TEXT DEFAULT '{}',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_facts_category ON user_facts(category);
                CREATE INDEX IF NOT EXISTS idx_chat_timestamp ON chat_history(created_at);
                CREATE INDEX IF NOT EXISTS idx_trace_id ON trace_log(trace_id);

                CREATE INDEX IF NOT EXISTS idx_facts_category_confidence_updated
                    ON user_facts(category, confidence, updated_at);
                CREATE INDEX IF NOT EXISTS idx_chat_session_created
                    ON chat_history(session_id, created_at);

                CREATE INDEX IF NOT EXISTS idx_reflections_created
                    ON reflections(created_at DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS user_facts_fts USING fts5(
                    fact,
                    content='user_facts',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS facts_fts_insert
                AFTER INSERT ON user_facts BEGIN
                    INSERT INTO user_facts_fts(rowid, fact)
                    VALUES (new.id, new.fact);
                END;

                CREATE TRIGGER IF NOT EXISTS facts_fts_delete
                AFTER DELETE ON user_facts BEGIN
                    INSERT INTO user_facts_fts(user_facts_fts, rowid, fact)
                    VALUES ('delete', old.id, old.fact);
                END;
            """)
            self._migrate_reminders_columns(conn)
            self._migrate_user_facts_columns(conn)
            self._migrate_chat_history_columns(conn)
            if "character_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(reflections)")}:
                conn.execute("ALTER TABLE reflections ADD COLUMN character_id TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reflection_owner ON reflections(session_id, character_id, id)")
            for dead in (
                "pending_events",
                "affinity_log",
                "emotion_trajectory",
                "working_memory",
                "sessions",
            ):
                conn.execute(f"DROP TABLE IF EXISTS {dead}")  # noqa: S608
            conn.commit()
    def _heal_facts_fts(self, conn) -> None:
        try:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_facts_fts'"
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return
                broken = False
                try:
                    n = conn.execute(
                        "SELECT COUNT(*) FROM user_facts_fts_config"
                    ).fetchone()[0]
                    broken = not n
                except sqlite3.OperationalError:
                    broken = True
                if not broken:
                    conn.execute("ROLLBACK")
                    return
                logger.warning(
                    "user_facts_fts 虚表残缺（_config 缺失/空），执行自愈重建: %s",
                    self.db_path,
                )
                for shadow_ddl in (
                    "CREATE TABLE IF NOT EXISTS 'user_facts_fts_data'"
                    "(id INTEGER PRIMARY KEY, block BLOB)",
                    "CREATE TABLE IF NOT EXISTS 'user_facts_fts_idx'"
                    "(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID",
                    "CREATE TABLE IF NOT EXISTS 'user_facts_fts_docsize'"
                    "(id INTEGER PRIMARY KEY, sz BLOB)",
                    "CREATE TABLE IF NOT EXISTS 'user_facts_fts_config'"
                    "(k PRIMARY KEY, v) WITHOUT ROWID",
                ):
                    conn.execute(shadow_ddl)  # noqa: S608
                conn.execute(
                    "INSERT OR REPLACE INTO user_facts_fts_config VALUES('version','4')"
                )
                conn.execute("DROP TABLE user_facts_fts")
                conn.execute(
                    "CREATE VIRTUAL TABLE user_facts_fts USING fts5("
                    "fact, content='user_facts', content_rowid='id')"
                )
                conn.execute("COMMIT")
                logger.warning("user_facts_fts 自愈重建完成")
            except Exception:
                with contextlib.suppress(sqlite3.OperationalError):
                    conn.execute("ROLLBACK")
                raise
        except Exception as e:  # noqa: BLE001
            logger.error("user_facts_fts 自愈检查失败: %s", e)
    def _migrate_chat_history_columns(self, conn) -> None:
        existing = {
            row["name"] for row in conn.execute("PRAGMA table_info(chat_history)").fetchall()
        }
        migrations = {
            "character_id": "ALTER TABLE chat_history ADD COLUMN character_id TEXT NOT NULL DEFAULT ''",
            "user_key": "ALTER TABLE chat_history ADD COLUMN user_key TEXT NOT NULL DEFAULT ''",
            "turn_id": "ALTER TABLE chat_history ADD COLUMN turn_id TEXT NOT NULL DEFAULT ''",
            "importance": "ALTER TABLE chat_history ADD COLUMN importance REAL NOT NULL DEFAULT 0.0",
            "channel": "ALTER TABLE chat_history ADD COLUMN channel TEXT NOT NULL DEFAULT ''",
        }
        for column, ddl in migrations.items():
            if column not in existing:
                conn.execute(ddl)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_session_character "
            "ON chat_history(session_id, character_id, id)"
        )
        # 线程 / 全局搜索按 character_id 等值 + session_id 前缀过滤，
        # 前置 character_id 的复合索引让两边都能走索引 seek（旧索引首列 session_id
        # 在等值 + 前缀混合过滤时容易退化为全表扫）。
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_char_session "
            "ON chat_history(character_id, session_id, id)"
        )
    def _migrate_user_facts_columns(self, conn) -> None:
        existing = {
            row["name"] for row in conn.execute("PRAGMA table_info(user_facts)").fetchall()
        }
        migrations = {
            "user_key": "ALTER TABLE user_facts ADD COLUMN user_key TEXT NOT NULL DEFAULT ''",
            "access_count": "ALTER TABLE user_facts ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0",
            "status": "ALTER TABLE user_facts ADD COLUMN status TEXT NOT NULL DEFAULT 'active'",
            "topics": "ALTER TABLE user_facts ADD COLUMN topics TEXT NOT NULL DEFAULT ''",
            "last_seen_at": "ALTER TABLE user_facts ADD COLUMN last_seen_at TEXT",
            "character_id": "ALTER TABLE user_facts ADD COLUMN character_id TEXT NOT NULL DEFAULT ''",
        }
        for column, ddl in migrations.items():
            if column not in existing:
                conn.execute(ddl)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_facts_user_key "
            "ON user_facts(user_key, status, confidence)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_facts_character "
            "ON user_facts(character_id, status, confidence)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS memory_recycle_bin (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                character_id TEXT NOT NULL,
                memory_id TEXT NOT NULL,
                memory_content TEXT NOT NULL,
                deleted_at TEXT NOT NULL DEFAULT (datetime('now')),
                restore_before TEXT NOT NULL,
                restored INTEGER NOT NULL DEFAULT 0
            )"""
        )
    @staticmethod
    def user_key_from_session(session_id: str) -> str:
        if not session_id:
            return ""
        return str(session_id).strip()
    def iter_active_facts_oldest_first(self, batch_size: int = 50):
        size = max(1, int(batch_size or 50))
        cursor = 0
        while True:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM user_facts WHERE status = 'active' AND id > ? "
                    "ORDER BY id ASC LIMIT ?",
                    (cursor, size),
                ).fetchall()
            if not rows:
                return
            batch = [dict(r) for r in rows]
            cursor = int(batch[-1]["id"])
            yield batch
    def get_facts_by_ids(self, fact_ids: list[int], user_key: str | None = None,
                         character_id: str = "") -> list[dict[str, Any]]:
        ids = [int(i) for i in fact_ids or [] if i is not None]
        if not ids:
            return []
        ph = ",".join("?" for _ in ids)
        clauses = [f"id IN ({ph})", "status = 'active'"]
        params: list[Any] = list(ids)
        if user_key is not None:
            keys = self.identity_keys(str(user_key))
            if len(keys) == 1:
                clauses.append("user_key = ?")
                params.append(keys[0])
            else:
                clauses.append(f"user_key IN ({','.join('?' for _ in keys)})")
                params.extend(keys)
        if str(character_id or "").strip():
            clauses.append("(character_id = ? OR character_id = '')")
            params.append(str(character_id).strip())
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM user_facts WHERE " + " AND ".join(clauses)
                + " ORDER BY id ASC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
    @staticmethod
    def _key_fingerprint(user_key: str) -> str:
        k = str(user_key or "")
        return f"{len(k)}:*{k[-4:]}" if k else "*"
    def identity_keys(self, user_key: str) -> list[str]:
        key = str(user_key or "")
        if not key:
            return [""]
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT identity_id FROM user_identity_map WHERE user_key = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    return [key]
                gid = str(row["identity_id"] or "")
                if not gid:
                    return [key]
                members = conn.execute(
                    "SELECT user_key FROM user_identity_map WHERE identity_id = ?",
                    (gid,),
                ).fetchall()
                return sorted({str(r["user_key"]) for r in members if r["user_key"]} | {key})
        except Exception as e:  # noqa: BLE001
            logger.debug("identity_keys 解析失败，按未关联处理: %s", e)
            return [key]
    def identity_keys_by_prefix(self, prefix: str) -> list[str]:
        p = str(prefix or "")
        if not p:
            return []
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT user_key FROM user_identity_map "
                    "WHERE substr(user_key, 1, ?) = ?",
                    (len(p), p),
                ).fetchall()
                keys = [str(r["user_key"]) for r in rows if r["user_key"]]
            if not keys:
                return []
            members: set[str] = set()
            for key in keys:
                members.update(self.identity_keys(key))
            return sorted(members)
        except Exception as e:  # noqa: BLE001
            logger.debug("identity_keys_by_prefix 解析失败，按未关联处理: %s", e)
            return []
    def link_identities(self, user_key_a: str, user_key_b: str) -> list[str]:
        a, b = str(user_key_a or "").strip(), str(user_key_b or "").strip()
        if not a or not b:
            raise ValueError("link_identities 需要两个非空 user_key")
        if a == b:
            return self.identity_keys(a)
        with self._conn(write=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ga = conn.execute(
                    "SELECT identity_id FROM user_identity_map WHERE user_key=?", (a,)
                ).fetchone()
                gb = conn.execute(
                    "SELECT identity_id FROM user_identity_map WHERE user_key=?", (b,)
                ).fetchone()
                ida = str(ga["identity_id"]) if ga else ""
                idb = str(gb["identity_id"]) if gb else ""
                if ida and idb and ida == idb:
                    gid = ida
                    action = "already_linked"
                elif ida:
                    action = "join_group"
                    gid = ida
                    if idb:
                        conn.execute(
                            "UPDATE user_identity_map SET identity_id=? WHERE identity_id=?",
                            (ida, idb),
                        )
                        action = "merge_groups"
                    conn.execute(
                        "INSERT OR REPLACE INTO user_identity_map(user_key, identity_id) VALUES(?,?)",
                        (b, ida),
                    )
                elif idb:
                    gid = idb
                    action = "join_group"
                    conn.execute(
                        "INSERT OR REPLACE INTO user_identity_map(user_key, identity_id) VALUES(?,?)",
                        (a, idb),
                    )
                else:
                    gid = f"igrp_{os.urandom(8).hex()}"
                    action = "new_group"
                    conn.executemany(
                        "INSERT OR REPLACE INTO user_identity_map(user_key, identity_id) VALUES(?,?)",
                        [(a, gid), (b, gid)],
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        logger.info(
            "identity_link action=%s group=%s members=[%s, %s]",
            action, gid,
            self._key_fingerprint(a), self._key_fingerprint(b),
        )
        return self.identity_keys(a)
    def unlink_identity(self, user_key: str) -> bool:
        key = str(user_key or "").strip()
        if not key:
            return False
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT identity_id FROM user_identity_map WHERE user_key=?", (key,)
            ).fetchone()
            if row is None:
                return False
            gid = str(row["identity_id"] or "")
            conn.execute("DELETE FROM user_identity_map WHERE user_key=?", (key,))
            rest = conn.execute(
                "SELECT COUNT(*) FROM user_identity_map WHERE identity_id=?", (gid,)
            ).fetchone()[0]
            remaining = int(rest or 0)
            cleared = 0
            if remaining <= 1:
                conn.execute("DELETE FROM user_identity_map WHERE identity_id=?", (gid,))
                cleared = 1
            conn.commit()
        logger.info(
            "identity_unlink key=%s group=%s remaining=%d cleared=%d",
            self._key_fingerprint(key), gid, remaining, cleared,
        )
        return True
    def migrate_legacy_isolation_keys(self) -> dict[str, int]:
        stats = {
            "facts_migrated": 0,
            "facts_orphaned": 0,
            "chats_migrated": 0,
            "chats_orphaned": 0,
        }
        try:
            with self._conn(write=True) as conn:
                bare_keys: set[str] = set()
                for row in conn.execute(
                    "SELECT DISTINCT user_key FROM user_facts "
                    "WHERE user_key != '' AND user_key NOT LIKE '%:%'"
                ):
                    bare_keys.add(str(row["user_key"] or ""))
                bare_sessions: set[str] = set()
                for row in conn.execute(
                    "SELECT DISTINCT session_id FROM chat_history "
                    "WHERE session_id != '' AND session_id NOT LIKE '%:%'"
                ):
                    bare_sessions.add(str(row["session_id"] or ""))
                def _unique_owner(peer: str) -> str | None:
                    owners: set[str] = set()
                    for row in conn.execute(
                        "SELECT DISTINCT session_id FROM chat_history "
                        "WHERE session_id = ? OR session_id LIKE ?",
                        (peer, f"%:{peer}"),
                    ):
                        sid = str(row["session_id"] or "")
                        if sid == peer:
                            continue
                        head, _rest = session_key_mod.split_owner(sid)
                        if head:
                            owners.add(head)
                    if len(owners) == 1:
                        only = next(iter(owners))
                        return f"{only}:{peer}"
                    return None
                for bare in bare_keys:
                    if not bare:
                        continue
                    target = _unique_owner(bare)
                    if target:
                        conn.execute(
                            "UPDATE user_facts SET user_key = ? WHERE user_key = ?",
                            (target, bare),
                        )
                        stats["facts_migrated"] += 1
                    else:
                        stats["facts_orphaned"] += 1
                for bare in bare_sessions:
                    if not bare:
                        continue
                    target = _unique_owner(bare)
                    if target:
                        conn.execute(
                            "UPDATE chat_history SET session_id = ? WHERE session_id = ?",
                            (target, bare),
                        )
                        stats["chats_migrated"] += 1
                    else:
                        stats["chats_orphaned"] += 1
                conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.warning("migrate_legacy_isolation_keys failed: %s", e)
        if any(stats.values()):
            logger.info("隔离键迁移完成: %s", stats)
        return stats
    def _migrate_reminders_columns(self, conn) -> None:
        existing = {
            row["name"] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()
        }
        migrations = {
            "session_key": "ALTER TABLE reminders ADD COLUMN session_key TEXT DEFAULT ''",
            "user_id": "ALTER TABLE reminders ADD COLUMN user_id INTEGER",
            "status": "ALTER TABLE reminders ADD COLUMN status TEXT DEFAULT 'pending'",
            "delivered_at": "ALTER TABLE reminders ADD COLUMN delivered_at TIMESTAMP",
            "fail_count": "ALTER TABLE reminders ADD COLUMN fail_count INTEGER DEFAULT 0",
        }
        for column, ddl in migrations.items():
            if column not in existing:
                conn.execute(ddl)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reminders_due "
            "ON reminders(trigger_time, active, triggered)"
        )
    @contextmanager
    def _conn(self, write: bool = False):
        with self._write_lock:
            yield self._connection
    @contextmanager
    def get_connection(self, write: bool = False):
        with self._conn(write=write) as conn:
            yield conn
    @staticmethod
    def _normalize_fact_text(text: str) -> str:
        t = "".join(str(text or "").lower().split()).rstrip("。.!！?？")
        for x, y in (("十二", "12"), ("十一", "11"), ("十", "10")):
            t = t.replace(x, y)
        return t
    @classmethod
    def facts_near_duplicate(cls, a: str, b: str, threshold: float = 0.72) -> bool:
        ta, tb = cls._normalize_fact_text(a), cls._normalize_fact_text(b)
        if not ta or not tb:
            return False
        return ta == tb
    @classmethod
    def _dedup_identity_equivalents(cls, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if len(rows) < 2:
            return rows
        out: list[dict[str, Any]] = []
        idx_of_norm: dict[str, int] = {}
        for r in rows:
            norm = cls._normalize_fact_text(str(r.get("fact") or ""))
            if not norm:
                out.append(r)
                continue
            i = idx_of_norm.get(norm)
            if i is None:
                idx_of_norm[norm] = len(out)
                out.append(r)
            elif float(r.get("confidence") or 0.0) > float(out[i].get("confidence") or 0.0):
                out[i] = r
        return out
    def add_fact(self, fact: str, category: str = "general",
                 confidence: float = 0.5, source: str = "",
                 user_key: str = "", topics: str | list[str] | None = None,
                 source_last_id: int | None = None,
                 character_id: str = "") -> int:
        receipt = self.add_fact_receipt(
            fact, category=category, confidence=confidence, source=source,
            user_key=user_key, topics=topics, source_last_id=source_last_id,
            character_id=character_id,
        )
        action = receipt.get("action")
        if action == "skipped_deleted_source":
            return -2
        if action == "invalid":
            return -1
        return int(receipt.get("fact_id") or -1)
    def add_fact_receipt(self, fact: str, category: str = "general",
                         confidence: float = 0.5, source: str = "",
                         user_key: str = "", topics: str | list[str] | None = None,
                         source_last_id: int | None = None,
                         character_id: str = "") -> dict[str, Any]:
        topics_text = (
            ",".join(str(t).strip() for t in topics if str(t).strip())
            if isinstance(topics, (list, tuple))
            else str(topics or "")
        )
        fact = str(fact or "").strip()
        cid = str(character_id or "").strip()
        base = {
            "user_key": user_key or "",
            "character_id": cid,
            "source_last_id": source_last_id,
        }
        if not fact:
            return {**base, "fact_id": -1, "action": "invalid"}
        with self._conn(write=True) as conn:
            if source_last_id is not None and self.is_deleted_source(fact, user_key, source_last_id):
                return {**base, "fact_id": -2, "action": "skipped_deleted_source"}
            group_keys = self.identity_keys(str(user_key or ""))
            ph = ",".join("?" for _ in group_keys)
            rows = conn.execute(
                f"SELECT id, fact, confidence, access_count, category, topics, user_key, character_id FROM user_facts "  # noqa: S608
                f"WHERE user_key IN ({ph}) AND status = 'active'",
                tuple(group_keys),
            ).fetchall()
            for row in rows:
                existing = dict(row)
                # 角色隔离：不同角色的同名事实不互相 reinforce；legacy 空角色行保持可见兼容。
                if cid and str(existing.get("character_id") or "") and existing["character_id"] != cid:
                    continue
                if self.facts_near_duplicate(fact, existing.get("fact") or ""):
                    new_conf = max(float(existing.get("confidence") or 0.0), float(confidence))
                    merged_topics = existing.get("topics") or ""
                    if topics_text:
                        parts = [p for p in (merged_topics.split(",") + topics_text.split(",")) if p]
                        merged_topics = ",".join(dict.fromkeys(parts))
                    new_cat = existing.get("category") or category
                    if category in ("relationship", "commitment") and new_cat not in (
                        "relationship",
                        "commitment",
                    ):
                        new_cat = category
                    conn.execute(
                        "UPDATE user_facts SET confidence = ?, access_count = access_count + 1, "
                        "category = ?, topics = ?, last_seen_at = CURRENT_TIMESTAMP, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (new_conf, new_cat, merged_topics, existing["id"]),
                    )
                    conn.commit()
                    return {**base, "fact_id": int(existing["id"]), "action": "reinforced"}
            cursor = conn.execute(
                "INSERT INTO user_facts "
                "(fact, category, confidence, source, user_key, access_count, status, topics, last_seen_at, character_id) "
                "VALUES (?, ?, ?, ?, ?, 0, 'active', ?, CURRENT_TIMESTAMP, ?)",
                (fact, category, confidence, source, user_key or "", topics_text, cid),
            )
            conn.commit()
            return {**base, "fact_id": int(cursor.lastrowid), "action": "inserted"}

    def backfill_facts_character_id(
        self,
        fact_character_map: dict[int, str] | None = None,
        session_fact_map: dict[str, list[int]] | None = None,
        session_character_map: dict[str, str] | None = None,
    ) -> dict[str, int]:
        """保守回填存量事实的 ``character_id``（零误绑，可重复执行，幂等）。

        背景：角色隔离列上线前写入的历史行 ``character_id=''``，查询按
        ``character_id=? OR character_id=''`` 兼容可见，存在跨角色串画像风险。
        本表**没有** session_id / thread_id / chat_id / meta 列，无法从行内字段反推
        会话→角色；归属只能由调用方显式提供：

        - ``fact_character_map``：``fact_id -> character_id``（最直接，优先采用）；
        - ``session_fact_map`` + ``session_character_map``：会话 → 事实 id 列表、
          会话 → 角色；仅当某个会话唯一映射到一个非空角色时，才绑定该会话下事实。

        口径（防误绑优先于回填覆盖）：
        - 只更新 ``character_id='' OR character_id IS NULL`` 的行；已有归属的行不动；
        - 同一 fact_id 在两处映射到不同角色 → 冲突，保持 '' 不绑；
        - 来源不明 / 无法唯一归属的历史空串事实**保持跨角色共享可见**，绝不强行绑到
          某一角色——误绑会把 A 的偏好泄到 B 的画像，比共享可见更糟；
        - 第二遍执行 0 行更新（幂等）。

        返回 ``{"scanned": n, "bound": n, "skipped_unresolved": n}``。
        """
        bindings: dict[int, str] = {}
        conflicts: set[int] = set()

        for fact_id, cid in (fact_character_map or {}).items():
            cid = str(cid or "").strip()
            if not cid:
                continue
            fid = int(fact_id)
            if fid in bindings and bindings[fid] != cid:
                conflicts.add(fid)
                bindings.pop(fid, None)
            else:
                bindings[fid] = cid

        for sid, fact_ids in (session_fact_map or {}).items():
            cid = str((session_character_map or {}).get(sid) or "").strip()
            if not cid:
                continue
            for fid in (int(x) for x in (fact_ids or [])):
                if fid in conflicts:
                    continue
                if fid in bindings and bindings[fid] != cid:
                    conflicts.add(fid)
                    bindings.pop(fid, None)
                else:
                    bindings.setdefault(fid, cid)

        bound = 0
        skipped = 0
        with self._conn(write=True) as conn:
            rows = conn.execute(
                "SELECT id, character_id FROM user_facts "
                "WHERE character_id = '' OR character_id IS NULL"
            ).fetchall()
            for row in rows:
                fid = int(row["id"])
                cid = bindings.get(fid)
                if cid:
                    conn.execute(
                        "UPDATE user_facts SET character_id = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ? AND (character_id = '' OR character_id IS NULL)",
                        (cid, fid),
                    )
                    bound += 1
                else:
                    skipped += 1
            conn.commit()
        return {"scanned": len(rows), "bound": bound, "skipped_unresolved": skipped}

    def get_facts(self, category: str | None = None,
                  min_confidence: float = 0.0,
                  limit: int = 50,
                  user_key: str | None = None,
                  include_legacy: bool = False, owner_prefix: str | None = None,
                  character_id: str = "") -> list[dict[str, Any]]:
        with self._conn() as conn:
            clauses = ["status = 'active'", "confidence >= ?"]
            params: list[Any] = [min_confidence]
            if str(character_id or "").strip():
                clauses.append("(character_id = ? OR character_id = '')")
                params.append(str(character_id).strip())
            if user_key is not None:
                keys = self.identity_keys(str(user_key))
                if include_legacy:
                    keys = list(dict.fromkeys([*keys, ""]))
                if len(keys) == 1:
                    clauses.append("user_key = ?")
                    params.append(keys[0])
                else:
                    clauses.append(f"user_key IN ({','.join('?' for _ in keys)})")
                    params.extend(keys)
            if owner_prefix is not None:
                clauses.append("substr(user_key, 1, ?) = ?")
                params.extend((len(owner_prefix), owner_prefix))
            if category:
                clauses.append("category = ?")
                params.append(category)
            sql = (
                "SELECT * FROM user_facts WHERE " + " AND ".join(clauses)
                + " ORDER BY updated_at DESC LIMIT ?"
            )
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
            return self._dedup_identity_equivalents([dict(r) for r in rows])
    def search_facts(self, keyword: str, user_key: str | None = None,
                     include_legacy: bool = False,
                     character_id: str = "") -> list[dict[str, Any]]:
        with self._conn() as conn:
            group_keys = (
                self.identity_keys(str(user_key)) if user_key is not None else None
            )
            key_sql = ""
            key_params: list[Any] = []
            cid = str(character_id or "").strip()
            cid_sql = ""
            cid_params: list[Any] = []
            if cid:
                cid_sql = " AND (f.character_id = ? OR f.character_id = '')"
                cid_params = [cid]
            if group_keys is not None:
                keys = list(
                    dict.fromkeys([*group_keys, ""]) if include_legacy else group_keys
                )
                if len(keys) == 1:
                    key_sql = " AND user_key = ?"
                    key_params = [keys[0]]
                else:
                    key_sql = f" AND user_key IN ({','.join('?' for _ in keys)})"
                    key_params = list(keys)
            def _filter(rows: list) -> list[dict[str, Any]]:
                out = [dict(r) for r in rows]
                if user_key is None:
                    return [r for r in out if r.get("status", "active") == "active"]
                allowed = set(group_keys or [])
                if include_legacy:
                    allowed.add("")
                return [
                    r for r in out
                    if r.get("status", "active") == "active" and r.get("user_key", "") in allowed
                    and (not cid or str(r.get("character_id") or "") in ("", cid))
                ]
            try:
                rows = conn.execute(
                    """SELECT f.* FROM user_facts f
                       JOIN user_facts_fts fts ON f.id = fts.rowid
                       WHERE user_facts_fts MATCH ? AND f.status = 'active'"""
                    + key_sql.replace("user_key", "f.user_key")
                    + cid_sql
                    + """
                       ORDER BY rank
                       LIMIT 20""",
                    (keyword, *key_params, *cid_params),
                ).fetchall()
                filtered = self._dedup_identity_equivalents(_filter(rows))
                if filtered:
                    return filtered
            except Exception as e:  # noqa: BLE001
                logger.debug("FTS5 search failed, falling back to LIKE: %s", e)
            rows = conn.execute(
                "SELECT * FROM user_facts WHERE fact LIKE ? AND status = 'active'"
                + key_sql
                + cid_sql.replace("f.character_id", "character_id")
                + " ORDER BY confidence DESC LIMIT 20",
                (f"%{keyword}%", *key_params, *cid_params),
            ).fetchall()
            return self._dedup_identity_equivalents(_filter(rows))
    def is_deleted_source(self, text: str, user_key: str, source_last_id: int) -> bool:
        keys = self.identity_keys(str(user_key or ""))
        with self._conn() as conn:
            ph = ",".join("?" for _ in keys)
            rows = conn.execute(
                f"SELECT fact,through_chat_id FROM fact_deletion_watermarks WHERE user_key IN ({ph})",  # noqa: S608
                tuple(keys),
            ).fetchall()
            return any(source_last_id <= row["through_chat_id"] and self.facts_near_duplicate(text, row["fact"]) for row in rows)
    def has_active_fact(self, text: str, user_key: str,
                        character_id: str = "") -> bool:
        return self.find_active_fact_id(text, user_key, character_id) is not None
    def find_active_fact_id(self, text: str, user_key: str,
                            character_id: str = "") -> int | None:
        keys = self.identity_keys(str(user_key or ""))
        cid = str(character_id or "").strip()
        with self._conn() as conn:
            ph = ",".join("?" for _ in keys)
            cid_clause = " AND (character_id = ? OR character_id = '')" if cid else ""
            cid_params = [cid] if cid else []
            row = conn.execute(
                f"SELECT id FROM user_facts WHERE user_key IN ({ph}) AND fact=? AND status='active' "  # noqa: S608
                + cid_clause
                + " ORDER BY id DESC LIMIT 1",
                (*keys, text, *cid_params),
            ).fetchone()
            return None if row is None else int(row["id"])
    def has_reflection(self, text: str, session_id: str, character_id: str = "") -> bool:
        with self._conn() as conn:
            return conn.execute(
                "SELECT 1 FROM reflections WHERE content=? AND session_id=? AND character_id=? LIMIT 1",
                (text, session_id, character_id),
            ).fetchone() is not None
    def update_fact_confidence(self, fact_id: int, confidence: float) -> None:
        with self._conn(write=True) as conn:
            conn.execute(
                "UPDATE user_facts SET confidence = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (confidence, fact_id),
            )
            conn.commit()
    def increment_fact_access(self, fact_ids: list[int]) -> int:
        ids = [int(i) for i in fact_ids or [] if i is not None]
        if not ids:
            return 0
        with self._conn(write=True) as conn:
            placeholders = ",".join("?" * len(ids))
            cur = conn.execute(
                f"UPDATE user_facts SET access_count = access_count + 1 WHERE id IN ({placeholders})",  # noqa: S608
                ids,
            )
            conn.commit()
            return cur.rowcount or 0
    def delete_fact(self, fact_id: int, recycle: bool = True,
                    user_key: str = "", retain_days: int = 30) -> bool:
        import json
        from datetime import timedelta as _td
        victims: list[dict[str, Any]] = []
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM user_facts WHERE id = ?", (fact_id,)
            ).fetchone()
            if row is None:
                return False
            data = dict(row)
            row_key = str(data.get("user_key") or "")
            group_keys = self.identity_keys(row_key)
            if user_key and row_key != str(user_key) and str(user_key) not in group_keys:
                logger.warning(
                    "delete_fact 拒绝跨用户删除: id=%s 归属=%r 调用键=%r",
                    fact_id,
                    row_key,
                    user_key,
                )
                return False
            target_fact = str(data.get("fact") or "")
            ph = ",".join("?" for _ in group_keys)
            equiv = conn.execute(
                f"SELECT * FROM user_facts WHERE user_key IN ({ph}) AND status = 'active'",  # noqa: S608
                tuple(group_keys),
            ).fetchall()
            victims = [data] + [
                dict(r) for r in equiv
                if int(r["id"]) != int(fact_id)
                and self.facts_near_duplicate(str(r["fact"] or ""), target_fact)
            ]
            deleted_at = now_utc_naive()
            for v in victims:
                v_key = str(v.get("user_key") or "")
                if recycle:
                    content = json.dumps(v, ensure_ascii=False, default=str)
                    uk = v_key or "legacy"
                    restore_before = (deleted_at + _td(days=retain_days)).strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        "INSERT INTO memory_recycle_bin "
                        "(character_id, memory_id, memory_content, deleted_at, restore_before, restored) "
                        "VALUES (?, ?, ?, ?, ?, 0)",
                        (
                            f"user_fact:{uk}",
                            str(v["id"]),
                            content,
                            deleted_at.strftime("%Y-%m-%d %H:%M:%S"),
                            restore_before,
                        ),
                    )
                conn.execute("DELETE FROM user_facts WHERE id = ?", (int(v["id"]),))
                conn.execute(
                    "DELETE FROM reflections WHERE session_id=? AND "
                    "(source_fact_ids='[]' OR EXISTS (SELECT 1 FROM json_each(source_fact_ids) WHERE value=?))",
                    (v_key, int(v["id"])),
                )
            for gk in group_keys:
                source_last = conn.execute(
                    "SELECT COALESCE(MAX(id),0) FROM chat_history WHERE session_id=?", (gk,)
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO fact_deletion_watermarks(user_key,fact,through_chat_id) VALUES (?,?,?) "
                    "ON CONFLICT(user_key,fact) DO UPDATE SET through_chat_id=MAX(through_chat_id,excluded.through_chat_id)",
                    (gk, target_fact, source_last),
                )
            conn.commit()
        invalidator = getattr(self, "_derived_memory_invalidator", None)
        if invalidator is not None:
            for v in victims:
                try:
                    invalidator(str(v.get("fact") or ""), str(v.get("user_key") or ""))
                except Exception as exc:
                    logger.warning("派生向量清理失败，主库已删除: %s", exc)
        return True
    def restore_fact_from_recycle(self, recycle_id: int) -> int | None:
        import json
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM memory_recycle_bin WHERE id = ? AND restored = 0",
                (recycle_id,),
            ).fetchone()
            if row is None:
                return None
            data = json.loads(dict(row)["memory_content"])
            fact_text = str(data.get("fact", "") or "")
            fact_user_key = str(data.get("user_key", "") or "")
            if fact_text:
                existing = conn.execute(
                    "SELECT id FROM user_facts WHERE user_key = ? AND fact = ? "
                    "AND status = 'active' ORDER BY id LIMIT 1",
                    (fact_user_key, fact_text),
                ).fetchone()
                if existing is not None:
                    conn.execute(
                        "UPDATE memory_recycle_bin SET restored = 1 WHERE id = ?",
                        (recycle_id,),
                    )
                    conn.commit()
                    return int(existing["id"])
            cur = conn.execute(
                "INSERT INTO user_facts (fact, category, confidence, source, user_key, access_count, status, character_id) "
                "VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
                (
                    fact_text,
                    data.get("category", "general"),
                    data.get("confidence", 0.5),
                    data.get("source", ""),
                    fact_user_key,
                    int(data.get("access_count", 0) or 0),
                    str(data.get("character_id") or ""),
                ),
            )
            conn.execute(
                "UPDATE memory_recycle_bin SET restored = 1 WHERE id = ?", (recycle_id,)
            )
            conn.commit()
            return cur.lastrowid  # type: ignore[no-any-return]
    def purge_expired_recycle_bin(
        self,
        grace_days: int = 7,
        *,
        now: datetime | None = None,
        backup_dir: Any = None,
    ) -> dict[str, Any]:
        grace = max(0, int(grace_days or 0))
        base = to_utc_naive(now) if now is not None else now_utc_naive()
        cutoff = base - timedelta(days=grace)
        with self._conn() as conn:
            if not self._has_table(conn, "memory_recycle_bin"):
                return {"expired": 0, "deleted": 0, "backup": None}
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM memory_recycle_bin ORDER BY id"
            ).fetchall()]
        expired: list[dict[str, Any]] = []
        for row in rows:
            raw = str(row.get("restore_before") or "").strip()
            if not raw:
                continue
            try:
                deadline = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                logger.warning("回收站行 %s 的 restore_before 不可解析，跳过", row.get("id"))
                continue
            if deadline <= cutoff:
                expired.append(row)
        if not expired:
            return {"expired": 0, "deleted": 0, "backup": None}
        backup = _write_jsonl_backup("memory_recycle_bin", expired, backup_dir)
        ids = [int(r["id"]) for r in expired]
        with self._conn(write=True) as conn:
            conn.executemany(
                "DELETE FROM memory_recycle_bin WHERE id = ?",
                [(i,) for i in ids],
            )
            conn.commit()
        logger.info("回收站 TTL 出库：删除 %d 行（备份=%s）", len(ids), backup)
        return {"expired": len(expired), "deleted": len(ids), "backup": backup}
    def prune_deletion_watermarks(self, *, backup_dir: Any = None) -> dict[str, Any]:
        with self._conn() as conn:
            if not self._has_table(conn, "fact_deletion_watermarks"):
                return {"candidates": 0, "pruned": 0, "backup": None}
            rows = [dict(r) for r in conn.execute(
                """
                SELECT w.user_key, w.fact, w.through_chat_id,
                       (SELECT MIN(c.id) FROM chat_history c
                         WHERE c.session_id = w.user_key) AS min_chat_id
                  FROM fact_deletion_watermarks w
                 ORDER BY w.user_key, w.fact
                """
            ).fetchall()]
        dead = [
            r for r in rows
            if r.get("min_chat_id") is not None
            and int(r.get("through_chat_id") or 0) < int(r.get("min_chat_id") or 0)
        ]
        if not dead:
            return {"candidates": 0, "pruned": 0, "backup": None}
        backup = _write_jsonl_backup("fact_deletion_watermarks", dead, backup_dir)
        with self._conn(write=True) as conn:
            conn.executemany(
                "DELETE FROM fact_deletion_watermarks WHERE user_key = ? AND fact = ?",
                [(str(r["user_key"]), str(r["fact"])) for r in dead],
            )
            conn.commit()
        logger.info("删除水位裁剪：归档 %d 行（备份=%s）", len(dead), backup)
        return {"candidates": len(dead), "pruned": len(dead), "backup": backup}
    def dedupe_exact_facts(
        self, *, user_key: str | None = None, backup_dir: Any = None
    ) -> dict[str, Any]:
        scope_keys: set[str] | None = None
        if user_key:
            scope_keys = set(self.identity_keys(str(user_key)))
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM user_facts WHERE status = 'active' ORDER BY id"
            ).fetchall()]
        groups: dict[tuple[tuple[str, ...], str], list[dict[str, Any]]] = {}
        group_cache: dict[str, tuple[str, ...]] = {}
        def _identity_group(key: str) -> tuple[str, ...]:
            if key not in group_cache:
                group_cache[key] = tuple(sorted(self.identity_keys(key)))
            return group_cache[key]
        for row in rows:
            row_key = str(row.get("user_key") or "")
            if scope_keys is not None and row_key not in scope_keys:
                continue
            norm = self._normalize_fact_text(str(row.get("fact") or ""))
            if not norm:
                continue
            groups.setdefault((_identity_group(row_key), norm), []).append(row)
        plan: list[tuple[dict[str, Any], list[dict[str, Any]], list[str], str]] = []
        victims: list[dict[str, Any]] = []
        for (_scope, _norm), items in groups.items():
            if len(items) < 2:
                continue
            items.sort(key=lambda r: (-float(r.get("confidence") or 0.0), int(r["id"])))
            keep = items[0]
            rest = items[1:]
            topics: list[str] = []
            for r in items:
                for t in str(r.get("topics") or "").split(","):
                    if t and t not in topics:
                        topics.append(t)
            category = keep.get("category") or "general"
            for r in rest:
                if str(r.get("category") or "") in ("relationship", "commitment"):
                    category = r["category"]
                    break
            plan.append((keep, items, topics, category))
            victims.extend(rest)
        if not victims:
            return {"groups": 0, "deleted": 0, "backup": None}
        backup = _write_jsonl_backup("user_facts_exact_dupes", victims, backup_dir)
        with self._conn(write=True) as conn:
            for keep, items, topics, category in plan:
                conn.execute(
                    "UPDATE user_facts SET confidence = ?, access_count = ?, "
                    "category = ?, topics = ?, last_seen_at = CURRENT_TIMESTAMP, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (
                        max(float(r.get("confidence") or 0.0) for r in items),
                        sum(int(r.get("access_count") or 0) for r in items),
                        category,
                        ",".join(topics),
                        int(keep["id"]),
                    ),
                )
                for r in items[1:]:
                    conn.execute("DELETE FROM user_facts WHERE id = ?", (int(r["id"]),))
            conn.commit()
        logger.info(
            "事实精确去重：合并 %d 组、删除 %d 行（备份=%s）",
            len(plan), len(victims), backup,
        )
        return {"groups": len(plan), "deleted": len(victims), "backup": backup}
    def add_reflection(self, content: str, session_id: str = "",
                       source_fact_ids: list[int] | None = None, character_id: str = "") -> int:
        import json
        source_ids = json.dumps(source_fact_ids or [])
        with self._conn(write=True) as conn:
            cursor = conn.execute(
                "INSERT INTO reflections (content, session_id, source_fact_ids, character_id) VALUES (?, ?, ?, ?)",
                (content, session_id, source_ids, character_id),
            )
            conn.commit()
            return cursor.lastrowid  # type: ignore[no-any-return]
    def get_reflections(self, limit: int = 10,
                        session_id: str | None = None, character_id: str = "") -> list[dict[str, Any]]:
        conditions, params = [], []
        if session_id is not None:
            conditions.append("session_id = ?")
            params.append(str(session_id))
        if character_id:
            conditions.append("character_id = ?")
            params.append(character_id)
        sql = "SELECT * FROM reflections"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
            return [dict(r) for r in rows]
    def add_chat(self, role: str, content: str,
                 emotion_tag: str = "", session_id: str = "",
                 character_id: str = "", user_key: str = "",
                 turn_id: str = "", importance: float = 0.0,
                 channel: str = "") -> int:
        with self._conn(write=True) as conn:
            cursor = conn.execute(                "INSERT INTO chat_history (role, content, emotion_tag, session_id, character_id, user_key, turn_id, importance, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (role, content, emotion_tag, session_id, character_id, user_key,
                 turn_id, float(importance or 0.0), channel),
            )
            conn.commit()
            return cursor.lastrowid  # type: ignore[no-any-return]
    def add_chat_turn(
        self, user_msg: str, reply: str, *, session_id: str, character_id: str = "",
        user_key: str = "", turn_id: str = "", importance: float = 0.0,
        channel: str = "", emotion_tag: str = "",
    ) -> bool:
        from uuid import uuid4

        from utils.deletion_guard import is_session_blocked
        if is_session_blocked(session_id):
            logger.warning("已删除账号的迟到写入被丢弃 session=%s", session_id)
            return False
        turn_id = turn_id or uuid4().hex
        messages = [(role, text) for role, text in (("user", user_msg), ("assistant", reply)) if text]
        if not messages:
            return False
        with self._conn(write=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for role, content in messages:
                    existing = conn.execute(
                        "SELECT content FROM chat_history WHERE session_id = ? AND character_id = ? "
                        "AND turn_id = ? AND role = ? LIMIT 1",
                        (session_id, character_id, turn_id, role),
                    ).fetchone()
                    if existing:
                        if existing["content"] != content:
                            raise ValueError("turn_id already belongs to different message content")
                        continue
                    conn.execute(
                        "INSERT INTO chat_history (role, content, emotion_tag, session_id, character_id, "
                        "user_key, turn_id, importance, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (role, content, emotion_tag, session_id, character_id, user_key,
                         turn_id, float(importance or 0.0), channel),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return True
    def chat_turn_last_id(self, session_id: str, turn_id: str) -> int:
        if not session_id or not turn_id:
            return 0
        with self._conn() as conn:
            return int(conn.execute("SELECT COALESCE(MAX(id),0) FROM chat_history WHERE session_id=? AND turn_id=?",
                                    (session_id, turn_id)).fetchone()[0])
    def chat_last_id(self, session_id: str) -> int:
        if not session_id:
            return 0
        with self._conn() as conn:
            return int(conn.execute(
                "SELECT COALESCE(MAX(id),0) FROM chat_history WHERE session_id=?",
                (session_id,),
            ).fetchone()[0])
    def get_chats_by_session_limit(
        self, session_id: str, limit: int, character_id: str = "", through_id: int = 0,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM chat_history WHERE session_id = ?"
        params: list[Any] = [session_id]
        if character_id:
            sql += " AND character_id = ?"
            params.append(character_id)
        if through_id:
            sql += " AND id <= ?"
            params.append(through_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            out = [dict(r) for r in rows][::-1]
        return out
    def get_session_rows(
        self,
        session_ids: list[str] | tuple[str, ...],
        limit: int = 8,
        character_id: str = "",
    ) -> list[dict[str, Any]]:
        forms = [str(s) for s in (session_ids or []) if str(s or "").strip()]
        if not forms:
            return []
        placeholders = ",".join("?" for _ in forms)
        sql = f"SELECT * FROM chat_history WHERE session_id IN ({placeholders})"
        params: list[Any] = list(forms)
        if character_id:
            sql += " AND character_id = ?"
            params.append(character_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out = [dict(r) for r in rows][::-1]
        return out
    def get_cross_session_tail(
        self,
        session_id: str,
        limit: int = 8,
        user_key: str | None = None,
        character_id: str = "",
    ) -> list[str]:
        if limit <= 0:
            return []
        uk = user_key if user_key is not None else self.user_key_from_session(session_id)
        forms: set[str] = set()
        for key in (uk, session_id):
            k = str(key or "").strip()
            if k:
                forms.add(k)
        if not forms:
            return []
        rows = self.get_session_rows(sorted(forms), limit=limit, character_id=character_id)
        lines: list[str] = []
        for r in rows:
            role = "用户" if r.get("role") == "user" else f"角色（{r.get('character_id') or '归属未知'}）"
            content = str(r.get("content") or "").strip()
            if not content:
                continue
            if "处理超时" in content or content.startswith("（处理消息"):
                continue
            if len(content) > 200:
                content = content[:200] + "…"
            ts_local = ""
            try:
                from utils.local_time import beijing_wall
                wall = beijing_wall(r.get("created_at"))
                if wall is not None:
                    ts_local = f"（{wall:%m-%d %H:%M}）"
            except Exception:  # noqa: BLE001
                pass
            lines.append(f"- {role}{ts_local}：{content}")
        return lines[-limit:]
    def claim_extraction(self, session_id: str, character_id: str, limit: int = 40):
        from uuid import uuid4
        token = uuid4().hex
        with self._conn(write=True) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT OR IGNORE INTO memory_extraction_progress(session_id,character_id) VALUES (?,?)",
                             (session_id, character_id))
                row = conn.execute("SELECT * FROM memory_extraction_progress WHERE session_id=? AND character_id=?",
                                   (session_id, character_id)).fetchone()
                busy = conn.execute("SELECT ? != '' AND ? > datetime('now')", (row["claim_token"], row["lease_until"])).fetchone()[0]
                if busy:
                    conn.rollback()
                    return None
                rows = conn.execute(
                    "SELECT * FROM chat_history WHERE session_id=? AND character_id=? AND id>? ORDER BY id LIMIT ?",
                    (session_id, character_id, row["last_id"], limit),
                ).fetchall()
                if not rows:
                    conn.rollback()
                    return None
                conn.execute("UPDATE memory_extraction_progress SET claim_token=?,lease_until=datetime('now','+10 minutes') "
                             "WHERE session_id=? AND character_id=?", (token, session_id, character_id))
                conn.commit()
                return token, [dict(r) for r in rows]
            except Exception:
                conn.rollback()
                raise
    def finish_extraction(self, session_id: str, character_id: str, token: str, last_id: int, success: bool) -> None:
        with self._conn(write=True) as conn:
            conn.execute(
                "UPDATE memory_extraction_progress SET last_id=CASE WHEN ? THEN MAX(last_id,?) ELSE last_id END, "
                "claim_token='',lease_until='' WHERE session_id=? AND character_id=? AND claim_token=?",
                (success, last_id, session_id, character_id, token),
            )
            conn.commit()
    def extraction_backlog(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ch.session_id AS session_id, ch.character_id AS character_id, "
                "COUNT(*) AS pending, MIN(ch.id) AS oldest_id "
                "FROM chat_history ch "
                "LEFT JOIN memory_extraction_progress p "
                "ON p.session_id = ch.session_id AND p.character_id = ch.character_id "
                "WHERE ch.id > COALESCE(p.last_id, 0) "
                "GROUP BY ch.session_id, ch.character_id "
                "ORDER BY oldest_id ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
    def extraction_pending_turns(self, session_id: str, character_id: str) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM chat_history ch "
                "WHERE ch.session_id=? AND ch.character_id=? AND ch.role='user' "
                "AND ch.id > COALESCE((SELECT last_id FROM memory_extraction_progress "
                "WHERE session_id=? AND character_id=?), 0)",
                (session_id, character_id, session_id, character_id),
            ).fetchone()
        return int(row["n"]) if row else 0
    def get_chats_for_day(self, day=None, session_id: str | None = None) -> list[dict[str, Any]]:
        start, end = local_day_utc_bounds(day)
        with self._conn() as conn:
            if session_id is not None:
                rows = conn.execute(
                    "SELECT * FROM chat_history "
                    "WHERE created_at >= ? AND created_at < ? AND session_id = ? "
                    "AND role IN ('user', 'assistant') ORDER BY id ASC",
                    (start, end, str(session_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM chat_history WHERE created_at >= ? AND created_at < ? "
                    "AND role IN ('user', 'assistant') ORDER BY id ASC",
                    (start, end),
                ).fetchall()
            return [dict(r) for r in rows]
    def count_chats_today(self) -> int:
        start, end = local_day_utc_bounds()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM chat_history "
                "WHERE created_at >= ? AND created_at < ?",
                (start, end),
            ).fetchone()
            return row["cnt"] if row else 0
    def count_facts(self, owner_prefix: str | None = None) -> int:
        with self._conn() as conn:
            clauses = ["status = 'active'"]
            params: list[Any] = []
            if owner_prefix is not None:
                clauses.append("substr(user_key, 1, ?) = ?")
                params.extend((len(owner_prefix), owner_prefix))
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM user_facts WHERE " + " AND ".join(clauses),
                params,
            ).fetchone()
            return int(row["cnt"]) if row else 0
    @staticmethod
    def _now_utc() -> str:
        return now_utc_naive().strftime("%Y-%m-%d %H:%M:%S")
    @staticmethod
    def _reminder_row_for_display(row: Any) -> dict[str, Any]:
        data = dict(row)
        for key in ("trigger_time", "delivered_at"):
            if data.get(key):
                data[key] = utc_text_to_local_text(data[key])
        return data
    def add_reminder(
        self,
        content: str,
        trigger_time: str | None = None,
        session_key: str = "",
        user_id: int | None = None,
    ) -> int:
        stored_trigger = local_text_to_utc_text(trigger_time) if trigger_time else None
        with self._conn(write=True) as conn:
            cursor = conn.execute(
                "INSERT INTO reminders (content, trigger_time, session_key, user_id) "
                "VALUES (?, ?, ?, ?)",
                (content, stored_trigger, session_key, user_id),
            )
            conn.commit()
            return cursor.lastrowid  # type: ignore[no-any-return]
    def get_pending_reminders(self, session_key: str = "") -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = (
                "SELECT * FROM reminders WHERE active = 1 AND triggered = 0 "
                "AND trigger_time IS NOT NULL"
            )
            params: list[Any] = []
            if session_key:
                sql += " AND session_key = ?"
                params.append(session_key)
            sql += " ORDER BY trigger_time ASC"
            rows = conn.execute(sql, params).fetchall()
            return [self._reminder_row_for_display(r) for r in rows]
    def get_due_reminders(self, now_utc: str | None = None) -> list[dict[str, Any]]:
        now_utc = now_utc or self._now_utc()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE active = 1 AND triggered = 0 "
                "AND status = 'pending' AND session_key != '' "
                "AND trigger_time IS NOT NULL AND trigger_time <= ? "
                "ORDER BY trigger_time ASC",
                (now_utc,),
            ).fetchall()
            return [dict(r) for r in rows]
    def mark_reminder_result(self, reminder_id: int, delivered: bool) -> None:
        now = self._now_utc()
        with self._conn(write=True) as conn:
            if delivered:
                conn.execute(
                    "UPDATE reminders SET triggered = 1, status = 'delivered', "
                    "delivered_at = ? WHERE id = ?",
                    (now, reminder_id),
                )
            else:
                conn.execute(
                    "UPDATE reminders SET fail_count = fail_count + 1, "
                    "status = CASE WHEN fail_count + 1 >= 3 "
                    "THEN 'failed' ELSE status END, "
                    "active = CASE WHEN fail_count + 1 >= 3 "
                    "THEN 0 ELSE active END WHERE id = ?",
                    (reminder_id,),
                )
            conn.commit()
    def get_reminder(self, reminder_id: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            return self._reminder_row_for_display(row) if row else None
    def list_reminders(
        self, session_key: str, status: str | None = None
    ) -> list[dict[str, Any]]:
        if not session_key:
            raise ValueError("list_reminders 必须带 session_key（归属谓词）")
        sql = "SELECT * FROM reminders WHERE session_key = ?"
        params: list[Any] = [session_key]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY trigger_time IS NULL, trigger_time ASC, id ASC"
        with self._conn() as conn:
            return [
                self._reminder_row_for_display(r)
                for r in conn.execute(sql, params).fetchall()
            ]
    def cancel_reminder(self, reminder_id: int, session_key: str) -> bool:
        if not session_key:
            return False
        with self._conn(write=True) as conn:
            cur = conn.execute(
                "UPDATE reminders SET active = 0, status = 'cancelled' "
                "WHERE id = ? AND session_key = ? AND status != 'delivered'",
                (reminder_id, session_key),
            )
            conn.commit()
            return cur.rowcount > 0
    def reschedule_reminder(
        self, reminder_id: int, session_key: str, trigger_time: str
    ) -> dict[str, Any] | None:
        if not session_key or not trigger_time:
            return None
        stored_trigger = local_text_to_utc_text(trigger_time)
        with self._conn(write=True) as conn:
            cur = conn.execute(
                "UPDATE reminders SET trigger_time = ?, status = 'pending', "
                "active = 1, fail_count = 0 "
                "WHERE id = ? AND session_key = ? AND status != 'delivered'",
                (stored_trigger, reminder_id, session_key),
            )
            conn.commit()
            if cur.rowcount <= 0:
                return None
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            return self._reminder_row_for_display(row) if row else None
    def restore_reminder(self, reminder_id: int, session_key: str) -> bool:
        if not session_key:
            return False
        with self._conn(write=True) as conn:
            cur = conn.execute(
                "UPDATE reminders SET active = 1, status = 'pending', "
                "fail_count = 0 WHERE id = ? AND session_key = ? "
                "AND status IN ('failed', 'cancelled')",
                (reminder_id, session_key),
            )
            conn.commit()
            return cur.rowcount > 0
    _PENDING_INTENT_TTL_MIN = 15
    def upsert_pending_intent(
        self,
        session_key: str,
        intent: str,
        slots: dict[str, Any],
        ask_count: int,
        last_question: str = "",
        user_id: int | None = None,
        ttl_minutes: int = _PENDING_INTENT_TTL_MIN,
    ) -> int:
        now_str = self._now_utc()
        now_dt = datetime.strptime(now_str, "%Y-%m-%d %H:%M:%S")
        expires = (now_dt + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%d %H:%M:%S")
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT id FROM pending_intents "
                "WHERE session_key = ? AND status = 'active'",
                (session_key,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE pending_intents SET intent = ?, slots_json = ?, "
                    "ask_count = ?, last_question = ?, updated_at = ?, expires_at = ? "
                    "WHERE id = ?",
                    (
                        intent,
                        json.dumps(slots, ensure_ascii=False),
                        ask_count,
                        last_question,
                        now_str,
                        expires,
                        row["id"],
                    ),
                )
                conn.commit()
                return row["id"]  # type: ignore[no-any-return]
            cursor = conn.execute(
                "INSERT INTO pending_intents (session_key, user_id, intent, slots_json, "
                "ask_count, last_question, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    session_key,
                    user_id,
                    intent,
                    json.dumps(slots, ensure_ascii=False),
                    ask_count,
                    last_question,
                    expires,
                ),
            )
            conn.commit()
            return cursor.lastrowid  # type: ignore[no-any-return]
    def get_active_pending_intent(self, session_key: str) -> dict[str, Any] | None:
        with self._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM pending_intents "
                "WHERE session_key = ? AND status = 'active'",
                (session_key,),
            ).fetchone()
            if row and row["expires_at"] and row["expires_at"] <= self._now_utc():
                conn.execute(
                    "UPDATE pending_intents SET status = 'expired' WHERE id = ?",
                    (row["id"],),
                )
                conn.commit()
                return None
            return dict(row) if row else None
    def resolve_pending_intent(self, session_key: str, status: str = "fulfilled") -> None:
        with self._conn(write=True) as conn:
            conn.execute(
                "UPDATE pending_intents SET status = ?, updated_at = ? "
                "WHERE session_key = ? AND status = 'active'",
                (status, self._now_utc(), session_key),
            )
            conn.commit()
    def expire_stale_intents(self) -> int:
        with self._conn(write=True) as conn:
            cursor = conn.execute(
                "UPDATE pending_intents SET status = 'expired', updated_at = ? "
                "WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?",
                (self._now_utc(), self._now_utc()),
            )
            conn.commit()
            return cursor.rowcount  # type: ignore[no-any-return]
    def purge_owner_data(
        self, owner_id: int, session_keys: list[str] | None = None,
        bare_peers: list[str] | None = None,
    ) -> dict[str, int]:
        uid_prefix = f"{int(owner_id)}:"
        explicit = [k for k in (session_keys or []) if k]
        peers = [p for p in (bare_peers or []) if p]
        with self._conn(write=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                known = {
                    r["session_id"]
                    for r in conn.execute("SELECT DISTINCT session_id FROM chat_history")
                    if r["session_id"]
                }
                keys = sorted(
                    set(explicit)
                    | {k for k in known if k.startswith(uid_prefix)}
                    | set(peers)
                )
                counts: dict[str, int] = {}
                def _run(table: str, where: str, params: tuple) -> None:
                    cur = conn.execute(f"DELETE FROM {table} WHERE {where}", params)
                    counts[table] = int(cur.rowcount or 0)
                if keys:
                    ph = ",".join("?" for _ in keys)
                    _run("chat_history",
                         f"session_id IN ({ph})", tuple(keys))
                    _run("reflections", f"session_id IN ({ph})", tuple(keys))
                    _run("reminders", f"session_key IN ({ph})", tuple(keys))
                    _run("pending_intents", f"session_key IN ({ph})", tuple(keys))
                    _run("memory_extraction_progress", f"session_id IN ({ph})", tuple(keys))
                    _run("user_facts", f"user_key IN ({ph})", tuple(keys))
                    _run("fact_deletion_watermarks", f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "user_identity_map"):
                        _run("user_identity_map", f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "user_profile"):
                        _run("user_profile", f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "user_proactive_config"):
                        _run("user_proactive_config",
                             f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "user_humanize"):
                        _run("user_humanize", f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "user_reply_mode"):
                        _run("user_reply_mode", f"user_key IN ({ph})", tuple(keys))
                    if self._has_table(conn, "daily_summaries"):
                        like_ph = " OR ".join("date LIKE ?" for _ in keys)
                        _run("daily_summaries",
                             like_ph, tuple(f"{k}|%" for k in keys))
                    if self._has_table(conn, "memory_recycle_bin"):
                        recycle_like = " OR ".join(
                            "character_id LIKE ?" for _ in keys
                        )
                        _run("memory_recycle_bin",
                             recycle_like, tuple(f"user_fact:{k}%" for k in keys))
                if peers:
                    ph = ",".join("?" for _ in peers)
                    cur = conn.execute(
                        f"DELETE FROM chat_history WHERE session_id IN ({ph}) "
                        f"AND session_id NOT LIKE ?",
                        tuple(peers) + (uid_prefix,),
                    )
                    counts["chat_history_bare"] = int(cur.rowcount or 0)
                for table in ("reminders", "pending_intents"):
                    cur = conn.execute(
                        f"DELETE FROM {table} WHERE user_id = ?", (int(owner_id),)
                    )
                    counts[f"{table}_by_uid"] = int(cur.rowcount or 0)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        logger.warning(
            "identity_purge owner=%s: %s", f"{int(owner_id)}:", counts,
        )
        return counts
    def export_owner_chats_page(
        self, session_key: str, before_id: int = 0, limit: int = 500,
    ) -> dict:
        cap = max(1, min(int(limit), 1000))
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, role, content, emotion_tag, created_at, character_id, turn_id, "
                "session_id, user_key "
                "FROM chat_history WHERE (session_id = ? OR user_key = ?) AND id < ? "
                "ORDER BY id DESC LIMIT ?",
                (session_key, session_key, int(before_id) if before_id else 2**63 - 1, cap),
            ).fetchall()
        messages = [dict(r) for r in rows][::-1]
        next_before = messages[0]["id"] if len(messages) == cap and messages else None
        return {"messages": messages, "next_before_id": next_before}
    @staticmethod
    def _has_table(conn, name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None
    def _owner_resolution(
        self, owner_id: int, session_keys: list[str] | None,
        bare_peers: list[str] | None,
    ) -> tuple[str, list[str], list[str], bool]:
        uid_prefix = f"{int(owner_id)}:"
        explicit = [k for k in (session_keys or []) if k]
        peers = [p for p in (bare_peers or []) if p]
        has_daily = False
        with self._conn() as conn:
            known = {
                r["session_id"]
                for r in conn.execute("SELECT DISTINCT session_id FROM chat_history")
                if r["session_id"]
            }
            has_daily = self._has_table(conn, "daily_summaries")
        keys = sorted(
            set(explicit) | {k for k in known if k.startswith(uid_prefix)} | set(peers)
        )
        return uid_prefix, keys, peers, has_daily
    def count_owner_rows(
        self, owner_id: int, session_keys: list[str] | None = None,
        bare_peers: list[str] | None = None,
    ) -> dict[str, int]:
        uid_prefix, keys, peers, has_daily = self._owner_resolution(
            owner_id, session_keys, bare_peers
        )
        out: dict[str, int] = {}
        if not keys and not peers:
            return out
        with self._conn() as conn:
            def _cnt(table: str, col: str) -> int:
                conds = [f"{col} LIKE ?"]
                params: list = [uid_prefix + "%"]
                if keys:
                    conds.append(f"{col} IN ({','.join('?' * len(keys))})")
                    params.extend(keys)
                return int(conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE ({' OR '.join(conds)})",
                    tuple(params),
                ).fetchone()[0])
            out["chat_history"] = _cnt("chat_history", "session_id")
            out["user_facts"] = _cnt("user_facts", "user_key")
            out["reflections"] = _cnt("reflections", "session_id")
            out["reminders"] = _cnt("reminders", "session_key") + int(
                conn.execute(
                    "SELECT COUNT(*) FROM reminders WHERE user_id = ?",
                    (int(owner_id),),
                ).fetchone()[0]
            )
            out["pending_intents"] = _cnt("pending_intents", "session_key") + int(
                conn.execute(
                    "SELECT COUNT(*) FROM pending_intents WHERE user_id = ?",
                    (int(owner_id),),
                ).fetchone()[0]
            )
            if self._has_table(conn, "user_profile"):
                out["user_profile"] = _cnt("user_profile", "user_key")
            if self._has_table(conn, "user_proactive_config"):
                out["user_proactive_config"] = _cnt(
                    "user_proactive_config", "user_key"
                )
            if self._has_table(conn, "user_humanize"):
                out["user_humanize"] = _cnt("user_humanize", "user_key")
            if self._has_table(conn, "user_reply_mode"):
                out["user_reply_mode"] = _cnt("user_reply_mode", "user_key")
            out["fact_deletion_watermarks"] = _cnt("fact_deletion_watermarks", "user_key")
            if has_daily and keys:
                like_ph = " OR ".join("date LIKE ?" for _ in keys)
                out["daily_summaries"] = int(conn.execute(
                    f"SELECT COUNT(*) FROM daily_summaries WHERE {like_ph}",
                    tuple(f"{k}|%" for k in keys),
                ).fetchone()[0])
        return out
    def verify_owner_purged(
        self, owner_id: int, session_keys: list[str] | None = None,
        bare_peers: list[str] | None = None,
    ) -> dict[str, int]:
        uid_prefix, keys, peers, has_daily = self._owner_resolution(
            owner_id, session_keys, bare_peers
        )
        counts = self.count_owner_rows(owner_id, session_keys, bare_peers)
        counts.setdefault("chat_history", 0)
        with self._conn() as conn:
            if self._has_table(conn, "memory_recycle_bin"):
                counts["memory_recycle_bin"] = int(conn.execute(
                    "SELECT COUNT(*) FROM memory_recycle_bin WHERE character_id LIKE ?",
                    (f"user_fact:{uid_prefix}%",),
                ).fetchone()[0])
            if peers and self._has_table(conn, "chat_history"):
                ph = ",".join("?" for _ in peers)
                counts["chat_history_bare"] = int(conn.execute(
                    f"SELECT COUNT(*) FROM chat_history WHERE session_id IN ({ph})",
                    tuple(peers),
                ).fetchone()[0])
        if not has_daily:
            counts.pop("daily_summaries", None)
        return counts
    def health_check(self) -> dict:
        try:
            with self._conn() as conn:
                conn.execute("SELECT 1")
                return {"connected": True, "path": self.db_path}
        except Exception:
            logger.exception("StructuredMemory健康检查异常")
            return {"connected": False, "error": "db_check_failed"}
