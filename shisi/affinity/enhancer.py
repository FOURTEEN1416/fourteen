from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import get_config
from .decay_engine import DecayEngine
from .unlock_manager import UnlockEvent, UnlockManager

logger = logging.getLogger("shisi.affinity.enhancer")
_DB_DEFAULT = Path(__file__).resolve().parent.parent.parent / "data" / "sqlite.db"
MIRROR_REASON_POINTS = "user_scheduler_persist"
MIRROR_REASON_SHISI = "user_scheduler_persist_shisi"
def _scale_points_to_shisi(pts: float, shisi_min: float, shisi_max: float) -> float:
    try:
        from . import scale as affinity_scale
        return affinity_scale.points_to_shisi(pts, shisi_min, shisi_max)
    except Exception:  # noqa: BLE001
        ratio = max(0.0, min(1.0, float(pts or 0.0) / 500.0))
        return shisi_min + ratio * (shisi_max - shisi_min)
def default_db_path() -> Path:
    return _DB_DEFAULT
def affinity_key(character_id: str, user_id: str = "") -> str:
    cid = str(character_id or "")
    uid = str(user_id or "").strip()
    return f"{uid}::{cid}" if uid else cid
class AffinityEnhancer:
    def __init__(self, db_path: Path | str | None = None):
        self._db_path = Path(db_path) if db_path else _DB_DEFAULT
        self._decay = DecayEngine()
        self._unlock = UnlockManager(db_path=self._db_path)
        self._min = get_config("affinity", "min_value", 0)
        self._max = get_config("affinity", "max_value", 100)
        self._audit_enabled = get_config("affinity", "audit_enabled", True)
        self._values: dict[str, float] = {}
        self._last_interaction: dict[str, datetime] = {}
        self._last_decay_at: dict[str, datetime] = {}
        self._restore_from_audit()
    @property
    def unlock_manager(self) -> UnlockManager:
        return self._unlock
    @staticmethod
    def _parse_ts(raw: Any) -> datetime | None:
        if not raw:
            return None
        try:
            ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return None
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    def _restore_from_audit(self) -> None:
        rows: list = []
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                rows = conn.execute(
                    "SELECT cur.character_id, cur.new_value, cur.reason, "
                    "  (SELECT r2.created_at FROM affinity_records r2 "
                    "    WHERE r2.id = g.inter_mid), "
                    "  (SELECT r3.created_at FROM affinity_records r3 "
                    "    WHERE r3.id = g.decay_mid) "
                    "FROM (SELECT character_id AS cid, MAX(id) AS cur_mid, "
                    "        MAX(CASE WHEN reason IS NULL OR reason != 'decay' "
                    "                  THEN id END) AS inter_mid, "
                    "        MAX(CASE WHEN reason = 'decay' THEN id END) AS decay_mid "
                    "      FROM affinity_records GROUP BY character_id) g "
                    "JOIN affinity_records cur ON cur.id = g.cur_mid"
                ).fetchall()
        except Exception as e:  # noqa: BLE001
            logger.warning("好感度审计回放失败（转点存兜底）: %s", e)
        for key, value, row_reason, inter_at, decay_at in rows:
            k = str(key or "")
            if not k:
                continue
            raw_val = float(value or 0)
            if str(row_reason or "") == MIRROR_REASON_POINTS:
                raw_val = _scale_points_to_shisi(raw_val, self._min, self._max)
            self._values[k] = max(self._min, min(self._max, raw_val))
            now = datetime.now(tz=timezone.utc)
            self._last_interaction[k] = self._parse_ts(inter_at) or now
            last_decay = self._parse_ts(decay_at)
            if last_decay is not None:
                self._last_decay_at[k] = last_decay
        self._restore_missing_from_points()
        if self._values:
            logger.info("好感度审计回放恢复 %d 个隔离键", len(self._values))
    def _restore_missing_from_points(self) -> None:
        try:
            from utils import affinity_state, json_state
            data = json_state.read_json(affinity_state._PATH, default={}) or {}
        except Exception as e:  # noqa: BLE001
            logger.debug("好感度点存兜底读取失败（忽略）: %s", e)
            return
        restored = 0
        for key, val in data.items():
            k = str(key or "")
            if not k or k in self._values:
                continue
            try:
                pts = float((val or {}).get("affection_points", 0.0) or 0.0)
            except (TypeError, ValueError, AttributeError):
                continue
            self._values[k] = _scale_points_to_shisi(pts, self._min, self._max)
            self._last_interaction[k] = datetime.now(tz=timezone.utc)
            restored += 1
        if restored:
            logger.info("好感度点存兜底回填 %d 个审计缺失键", restored)
    @staticmethod
    def _key(character_id: str, user_id: str = "") -> str:
        return affinity_key(character_id, user_id)
    @staticmethod
    def split_key(key: str) -> tuple[str, str]:
        if "::" in key:
            uid, cid = key.split("::", 1)
            return uid, cid
        return "", key
    def update(
        self,
        character_id: str,
        delta: float,
        reason: str = "",
        source: str = "chat",
        user_id: str = "",
    ) -> tuple[float, list[UnlockEvent]]:
        key = self._key(character_id, user_id)
        old = self._values.get(key, 0.0)
        new = max(self._min, min(self._max, old + delta))
        self._values[key] = new
        self._last_interaction[key] = datetime.now(tz=timezone.utc)
        unlocks = self._unlock.check_unlocks(
            key if user_id else str(character_id), old, new
        )
        self._record_affinity(key, old, new, delta, reason, source)
        if self._audit_enabled:
            self._audit(key, "update", f"delta={delta}, reason={reason}, user={user_id or '-'}")
        return new, unlocks
    def apply_decay(self, character_id: str, now: datetime | None = None,
                    user_id: str = "") -> float:
        key = self._key(character_id, user_id)
        if key not in self._values:
            return 0.0
        now = now or datetime.now(tz=timezone.utc)
        last = self._last_interaction.get(key, now)
        start = self._decay.grace_start(last)
        applied = self._last_decay_at.get(key)
        if applied is not None and applied > start:
            start = applied
        decay = self._decay.decay_for_interval(self._values[key], start, now)
        if decay > 0:
            old = self._values[key]
            new = max(self._min, old - decay)
            self._values[key] = new
            self._last_decay_at[key] = now
            self._record_affinity(key, old, new, -decay, "decay", "system")
        return decay
    def decay_all(self, now: datetime | None = None) -> float:
        total = 0.0
        for key in list(self._values.keys()):
            uid, cid = self.split_key(key)
            total += self.apply_decay(cid, now=now, user_id=uid)
        return total
    def get_progress(self, character_id: str, user_id: str = "") -> dict[str, Any]:
        key = self._key(character_id, user_id)
        value = self._values.get(key, 0.0)
        return {
            "character_id": character_id,
            "user_id": user_id or "",
            "affinity_key": key,
            "affinity": value,
            "min": self._min,
            "max": self._max,
            "percentage": (value - self._min) / (self._max - self._min) * 100 if self._max > self._min else 0,
            "unlocks": [u.__dict__ for u in self._unlock.get_unlocks_at(value)],
        }
    def get_value(self, character_id: str, user_id: str = "") -> float:
        key = self._key(character_id, user_id)
        return self._values.get(key, 0.0)
    def _record_affinity(self, cid: str, old: float, new: float, delta: float, reason: str, source: str) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                conn.execute(
                    "INSERT INTO affinity_records (character_id, old_value, new_value, delta, reason, source) VALUES (?,?,?,?,?,?)",
                    (cid, old, new, delta, reason, source),
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("记录好感度变更失败: %s", e)
    def _audit(self, cid: str, action: str, detail: str) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                conn.execute(
                    "INSERT INTO affinity_audit (character_id, action, detail) VALUES (?,?,?)",
                    (cid, action, detail),
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("审计记录失败: %s", e)
