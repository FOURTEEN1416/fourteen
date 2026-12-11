from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from .event_dispatcher import EventDispatcher, StageChangeEvent
from .stage_config import EmotionStageConfig, StageDefinition

logger = logging.getLogger("shisi.emotion_stage.stage_engine")
_DB_DEFAULT = Path(__file__).resolve().parent.parent.parent / "data" / "sqlite.db"
class EmotionStageEngine:
    def __init__(
        self,
        config: EmotionStageConfig | None = None,
        db_path: Path | str | None = None,
    ):
        self._config = config or EmotionStageConfig.from_yaml()
        self._dispatcher = EventDispatcher()
        self._states: dict[str, dict[str, Any]] = {}
        self._db_path = Path(db_path) if db_path else _DB_DEFAULT
        self._restore_from_db()
    @property
    def stages(self) -> list[StageDefinition]:
        return self._config.stages
    @property
    def dispatcher(self) -> EventDispatcher:
        return self._dispatcher
    def _restore_from_db(self) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                rows = conn.execute(
                    "SELECT character_id, current_stage, stage_index, affinity_value "
                    "FROM emotion_stage_state"
                ).fetchall()
        except Exception as e:  # noqa: BLE001
            logger.debug("阶段状态回放跳过: %s", e)
            return
        for key, stage_name, stage_index, affinity in rows or []:
            k = str(key or "")
            if not k:
                continue
            self._states[k] = {
                "current_stage": str(stage_name or "陌生"),
                "stage_index": int(stage_index or 0),
                "affinity_value": float(affinity or 0.0),
            }
        if self._states:
            logger.info("情感阶段回放恢复 %d 个键", len(self._states))
    def _persist(self, key: str, state: dict[str, Any]) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                conn.execute(
                    "INSERT INTO emotion_stage_state "
                    "(character_id, current_stage, stage_index, affinity_value, updated_at) "
                    "VALUES (?,?,?,?,datetime('now')) "
                    "ON CONFLICT(character_id) DO UPDATE SET "
                    "current_stage=excluded.current_stage, "
                    "stage_index=excluded.stage_index, "
                    "affinity_value=excluded.affinity_value, "
                    "updated_at=excluded.updated_at",
                    (
                        key,
                        str(state.get("current_stage") or "陌生"),
                        int(state.get("stage_index") or 0),
                        float(state.get("affinity_value") or 0.0),
                    ),
                )
                conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("阶段状态落盘失败 key=%s: %s", key, e)
    def resolve_stage(self, affinity: float) -> StageDefinition:
        return self._find_stage(affinity)
    def evaluate(self, character_id: str, affinity: float) -> StageDefinition:
        stage = self._find_stage(affinity)
        if character_id in self._states:
            old = self._states[character_id]
            old_index: int = old.get("stage_index", 0)
            new_index = self._config.stages.index(stage) if stage in self._config.stages else 0
            if new_index != old_index:
                if new_index < old_index and not self._config.allow_backward:
                    logger.warning("阶段回退被禁止: %s %s→%s", character_id, old["current_stage"], stage.name)
                    return self._config.stages[old_index]
                event = StageChangeEvent(
                    character_id=character_id,
                    old_stage=str(old["current_stage"]),
                    new_stage=stage.name,
                    old_index=old_index,
                    new_index=new_index,
                    affinity=affinity,
                )
                self._dispatcher.dispatch_sync(event)
                logger.info("情感阶段变更: %s %s→%s (好感度%.1f)", character_id, event.old_stage, event.new_stage, affinity)
        self._states[character_id] = {
            "current_stage": stage.name,
            "stage_index": self._config.stages.index(stage) if stage in self._config.stages else 0,
            "affinity_value": affinity,
        }
        self._persist(character_id, self._states[character_id])
        return stage
    def get_current_stage(self, character_id: str) -> StageDefinition | None:
        state = self._states.get(character_id)
        if not state:
            return None
        idx: int = state.get("stage_index", 0)
        if 0 <= idx < len(self._config.stages):
            return self._config.stages[idx]
        return None
    def get_progress(self, character_id: str) -> dict[str, Any]:
        state = self._states.get(character_id, {})
        stage = self.get_current_stage(character_id)
        return {
            "character_id": character_id,
            "current_stage": stage.name if stage else "陌生",
            "stage_index": state.get("stage_index", 0),
            "affinity": state.get("affinity_value", 0.0),
            "features": stage.features if stage else [],
            "total_stages": len(self._config.stages),
        }
    def subscribe(self, listener: Callable[[StageChangeEvent], Any]) -> None:
        self._dispatcher.subscribe(listener)
    def _find_stage(self, affinity: float) -> StageDefinition:
        for stage in self._config.stages:
            if stage.affinity_min <= affinity < stage.affinity_max:
                return stage
        if self._config.stages:
            last = self._config.stages[-1]
            if affinity >= last.affinity_max:
                return last
            return self._config.stages[0]
        return StageDefinition("陌生", 0, 100)
