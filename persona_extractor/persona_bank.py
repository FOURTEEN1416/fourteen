from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import sqlite3
import threading
from collections.abc import Sequence

from utils.session_key import owner_of

from .models import (
    OceanTraits,
    PadState,
    StyleVector,
    UserPersona,
    UserPersonaSnapshot,
)

logger = logging.getLogger("persona_bank")
PERSONA_DIMENSION_COLUMNS: tuple[str, ...] = (
    "hexaco_json",
    "dark_triad_json",
    "mental_health_json",
    "liwc_json",
    "cognitive_json",
)
_PERSONA_DIMENSION_FIELDS: dict[str, str] = {
    "hexaco_json": "hexaco",
    "dark_triad_json": "dark_triad",
    "mental_health_json": "mental_health",
    "liwc_json": "liwc",
    "cognitive_json": "cognitive",
}
_TRIGGER_HASH_PREFIX = "sha256:"
CREATE_USER_PERSONA_TABLE = """
CREATE TABLE IF NOT EXISTS user_persona (
    user_id TEXT PRIMARY KEY,
    ocean_json TEXT NOT NULL,
    pad_json TEXT NOT NULL,
    style_json TEXT NOT NULL,
    snapshot_count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    hexaco_json TEXT,
    dark_triad_json TEXT,
    mental_health_json TEXT,
    liwc_json TEXT,
    cognitive_json TEXT
)
"""
CREATE_USER_SNAPSHOT_TABLE = """
CREATE TABLE IF NOT EXISTS user_persona_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    ocean_json TEXT NOT NULL,
    pad_json TEXT NOT NULL,
    style_json TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.5,
    source TEXT NOT NULL DEFAULT '',
    trigger_message TEXT DEFAULT ''
)
"""
def privatize_trigger_message(text: str | None) -> str:
    raw = (text or "").strip()[:200]
    if not raw:
        return ""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"{_TRIGGER_HASH_PREFIX}{digest}|len:{len(raw)}"
def scope_owner_uid(scope: str) -> int | None:
    _char, sep, session = str(scope or "").partition(":")
    if not sep:
        return None
    return owner_of(session)
class UserPersonaBank:
    def __init__(
        self,
        db_path: str = "./data/sqlite.db",
        history_limit: int = 200,
    ):
        self.db_path = db_path
        self.history_limit = history_limit
        self._lock = threading.Lock()
        self._cache: dict[str, UserPersona] = {}
        self._conn: sqlite3.Connection | None = None
        self._init_db()
        self._load_all()
        logger.info("UserPersonaBank initialized (db=%s, cached=%d)",
                     db_path, len(self._cache))
    def _init_db(self) -> None:
        try:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.execute(CREATE_USER_PERSONA_TABLE)
            self._conn.execute(CREATE_USER_SNAPSHOT_TABLE)
            self._ensure_dimension_columns()
            with contextlib.suppress(Exception):  # noqa: BLE001
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_snapshots_user_time "
                    "ON user_persona_snapshots (user_id, timestamp DESC)"
                )
            self._conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.error("PersonaBank DB init error: %s", e)
    def _ensure_dimension_columns(self) -> None:
        if self._conn is None:
            return
        existing = {
            row[1]
            for row in self._conn.execute("PRAGMA table_info(user_persona)")
        }
        for col in PERSONA_DIMENSION_COLUMNS:
            if col not in existing:
                self._conn.execute(f"ALTER TABLE user_persona ADD COLUMN {col} TEXT")
    def get_connection(self) -> sqlite3.Connection | None:
        return self._conn
    def get_persona(self, user_id: str = "default") -> UserPersona | None:
        if user_id in self._cache:
            return self._cache[user_id]
        return self._load_from_db(user_id)
    def save_persona(self, persona: UserPersona) -> bool:
        if not self._conn:
            return False
        def _dim_json(value: dict | None) -> str | None:
            return json.dumps(value, ensure_ascii=False) if value else None
        with self._lock:
            try:
                self._conn.execute(
                    """INSERT OR REPLACE INTO user_persona
                       (user_id, ocean_json, pad_json, style_json,
                        snapshot_count, first_seen, last_updated,
                        hexaco_json, dark_triad_json, mental_health_json,
                        liwc_json, cognitive_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        persona.user_id,
                        json.dumps(persona.ocean.to_dict(), ensure_ascii=False),
                        json.dumps(persona.pad.to_dict(), ensure_ascii=False),
                        json.dumps(persona.style.to_dict(), ensure_ascii=False),
                        persona.snapshot_count,
                        persona.first_seen,
                        persona.last_updated,
                        _dim_json(persona.hexaco),
                        _dim_json(persona.dark_triad),
                        _dim_json(persona.mental_health),
                        _dim_json(persona.liwc),
                        _dim_json(persona.cognitive),
                    ),
                )
                self._conn.commit()
                self._cache[persona.user_id] = persona
                return True
            except Exception as e:  # noqa: BLE001
                logger.error("Failed to save persona: %s", e)
                return False
    def add_snapshot(self, snapshot: UserPersonaSnapshot,
                     user_id: str = "default") -> bool:
        if not self._conn:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """INSERT INTO user_persona_snapshots
                       (user_id, timestamp, ocean_json, pad_json, style_json,
                        confidence, source, trigger_message)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        user_id,
                        snapshot.timestamp,
                        json.dumps(snapshot.ocean.to_dict(), ensure_ascii=False),
                        json.dumps(snapshot.pad.to_dict(), ensure_ascii=False),
                        json.dumps(snapshot.style.to_dict(), ensure_ascii=False),
                        snapshot.confidence,
                        snapshot.source,
                        privatize_trigger_message(snapshot.trigger_message),
                    ),
                )
                self._conn.execute(
                    """DELETE FROM user_persona_snapshots
                       WHERE id IN (
                           SELECT id FROM user_persona_snapshots
                           WHERE user_id = ?
                           ORDER BY timestamp DESC
                           LIMIT -1 OFFSET ?
                       )""",
                    (user_id, self.history_limit),
                )
                self._conn.commit()
                return True
            except Exception as e:  # noqa: BLE001
                logger.error("Failed to add snapshot: %s", e)
                return False
    def update_persona_with_snapshot(
        self, snapshot: UserPersonaSnapshot, user_id: str = "default"
    ) -> UserPersona:
        persona = self.get_persona(user_id)
        if persona is None:
            persona = UserPersona(user_id=user_id)
        persona.apply_snapshot(snapshot)
        self.add_snapshot(snapshot, user_id)
        self.save_persona(persona)
        return persona
    def is_stable(self, user_id: str = "default",
                  min_samples: int = 5) -> bool:
        persona = self.get_persona(user_id)
        if persona is None:
            return False
        return persona.snapshot_count >= min_samples
    def get_stability_score(self, user_id: str = "default") -> float:
        persona = self.get_persona(user_id)
        if persona is None:
            return 0.0
        count = persona.snapshot_count
        return 1.0 / (1.0 + 10.0 * (2.718 ** (-0.5 * count)))  # type: ignore[no-any-return]
    def _load_from_db(self, user_id: str) -> UserPersona | None:
        if not self._conn:
            return None
        try:
            cols = [
                "user_id", "ocean_json", "pad_json", "style_json",
                "snapshot_count", "first_seen", "last_updated",
                *PERSONA_DIMENSION_COLUMNS,
            ]
            row = self._conn.execute(
                f"SELECT {', '.join(cols)} FROM user_persona WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row is None:
                return None
            by_name = dict(zip(cols, row, strict=True))
            def _dim(col: str) -> dict | None:
                raw = by_name.get(col)
                if not raw:
                    return None
                try:
                    loaded = json.loads(raw)
                except (TypeError, ValueError):
                    logger.warning("persona %s 列 %s 不是合法 JSON，按缺失处理",
                                   user_id, col)
                    return None
                return loaded if isinstance(loaded, dict) else None
            persona = UserPersona(
                user_id=by_name["user_id"],
                ocean=OceanTraits.from_dict(json.loads(by_name["ocean_json"])),
                pad=PadState.from_dict(json.loads(by_name["pad_json"])),
                style=StyleVector.from_dict(json.loads(by_name["style_json"])),
                snapshot_count=by_name["snapshot_count"],
                first_seen=by_name["first_seen"],
                last_updated=by_name["last_updated"],
                **{
                    _PERSONA_DIMENSION_FIELDS[col]: _dim(col)
                    for col in PERSONA_DIMENSION_COLUMNS
                },
            )
            self._cache[user_id] = persona
            return persona
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to load persona from DB: %s", e)
            return None
    def _load_all(self) -> None:
        if not self._conn:
            return
        try:
            rows = self._conn.execute(
                "SELECT user_id FROM user_persona"
            ).fetchall()
            for (user_id,) in rows:
                self._load_from_db(user_id)
        except Exception as e:  # noqa: BLE001
            logger.debug("No existing personas to load: %s", e)
    def get_recent_snapshots(
        self, user_id: str = "default", limit: int = 10
    ) -> list[UserPersonaSnapshot]:
        if not self._conn:
            return []
        try:
            rows = self._conn.execute(
                """SELECT timestamp, ocean_json, pad_json, style_json,
                          confidence, source, trigger_message
                   FROM user_persona_snapshots
                   WHERE user_id = ?
                   ORDER BY timestamp DESC
                   LIMIT ?""",
                (user_id, limit),
            ).fetchall()
            snapshots = []
            for row in rows:
                snapshots.append(UserPersonaSnapshot(
                    timestamp=row[0],
                    ocean=OceanTraits.from_dict(json.loads(row[1])),
                    pad=PadState.from_dict(json.loads(row[2])),
                    style=StyleVector.from_dict(json.loads(row[3])),
                    confidence=row[4],
                    source=row[5],
                    trigger_message=row[6] or "",
                ))
            return snapshots
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to load snapshots: %s", e)
            return []
    def list_persona_scopes(self) -> list[str]:
        if not self._conn:
            return []
        try:
            rows = self._conn.execute(
                "SELECT user_id FROM user_persona ORDER BY last_updated DESC"
            ).fetchall()
            return [row[0] for row in rows]
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to list persona scopes: %s", e)
            return []
    def clear_users(self, user_ids: Sequence[str]) -> int:
        if not self._conn:
            return 0
        cleared = 0
        for user_id in user_ids:
            try:
                with self._lock:
                    self._conn.execute(
                        "DELETE FROM user_persona WHERE user_id = ?", (user_id,)
                    )
                    self._conn.execute(
                        "DELETE FROM user_persona_snapshots WHERE user_id = ?",
                        (user_id,),
                    )
                    self._conn.commit()
                    self._cache.pop(user_id, None)
                cleared += 1
            except Exception as e:  # noqa: BLE001
                logger.error("Failed to clear scope %s: %s", user_id, e)
        return cleared
    def _owner_scope_rows(self, user_id: int) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for table in ("user_persona", "user_persona_snapshots"):
            rows = self._conn.execute(
                f"SELECT DISTINCT user_id FROM {table}"  # noqa: S608
            ).fetchall()
            out[table] = [
                r[0] for r in rows if scope_owner_uid(r[0]) == user_id
            ]
        return out
    def purge_owner_scopes(self, user_id: int) -> dict[str, int]:
        if not self._conn:
            return {"user_persona": 0, "user_persona_snapshots": 0}
        uid = int(user_id)
        deleted = {"user_persona": 0, "user_persona_snapshots": 0}
        with self._lock:
            try:
                for table, victims in self._owner_scope_rows(uid).items():
                    for scope in victims:
                        cur = self._conn.execute(
                            f"DELETE FROM {table} WHERE user_id = ?",  # noqa: S608
                            (scope,),
                        )
                        deleted[table] += max(cur.rowcount, 0)
                        self._cache.pop(scope, None)
                self._conn.commit()
            except Exception as e:  # noqa: BLE001
                logger.error("Failed to purge persona scopes for uid %s: %s",
                             uid, e)
                raise
        return deleted
    def count_owner_scopes(self, user_id: int) -> dict[str, int]:
        if not self._conn:
            return {"user_persona": 0, "user_persona_snapshots": 0}
        uid = int(user_id)
        counts = {"user_persona": 0, "user_persona_snapshots": 0}
        for table, victims in self._owner_scope_rows(uid).items():
            if not victims:
                continue
            placeholders = ",".join("?" for _ in victims)
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id IN ({placeholders})",  # noqa: S608
                victims,
            ).fetchone()
            counts[table] = int(row[0])
        return counts
    def health_check(self) -> dict:
        return {
            "db_path": self.db_path,
            "db_connected": self._conn is not None,
            "cached_users": len(self._cache),
            "history_limit": self.history_limit,
        }
