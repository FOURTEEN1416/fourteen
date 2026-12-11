from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from shisi.affinity import scale as affinity_scale

if TYPE_CHECKING:
    from ..emotion_stage.stage_engine import EmotionStageEngine
    from .enhancer import AffinityEnhancer
logger = logging.getLogger("shisi.affinity.mapper")
class AffinityMapper:
    def __init__(
        self,
        enhancer: AffinityEnhancer | None = None,
        stage_engine: EmotionStageEngine | None = None,
    ):
        self._enhancer = enhancer
        self._stage_engine = stage_engine
    def set_enhancer(self, enhancer: AffinityEnhancer) -> None:
        self._enhancer = enhancer
    def set_stage_engine(self, stage_engine: EmotionStageEngine) -> None:
        self._stage_engine = stage_engine
    @staticmethod
    def emotion_max() -> float:
        return affinity_scale.POINTS_MAX
    @staticmethod
    def points_to_level(points: float) -> int:
        return affinity_scale.points_to_level(points)
    @staticmethod
    def points_to_shisi(points: float) -> float:
        return affinity_scale.points_to_shisi(points)
    def to_shisi(self, affection_points: float) -> float:
        if self._enhancer is None:
            raise RuntimeError("AffinityEnhancer 未设置")
        min_value = self._enhancer._min
        max_value = self._enhancer._max
        return affinity_scale.points_to_shisi(affection_points, min_value, max_value)
    def to_emotion(self, shisi_affinity: float) -> float:
        if self._enhancer is None:
            raise RuntimeError("AffinityEnhancer 未设置")
        min_value = self._enhancer._min
        max_value = self._enhancer._max
        return affinity_scale.shisi_to_points(shisi_affinity, min_value, max_value)
    def current_points(self, character_id: str, user_id: str = "") -> float:
        if self._enhancer is None:
            return 0.0
        return self.to_emotion(self._enhancer.get_value(character_id, user_id=user_id))
    @staticmethod
    def _track_key(character_id: str, user_id: str = "") -> str:
        uid = str(user_id or "").strip()
        return f"{uid}::{character_id}" if uid else str(character_id)
    def sync(
        self,
        character_id: str,
        affection_points: float,
        reason: str = "emotion_sync",
        source: str = "chat",
        max_delta: float = 3.0,
        user_id: str = "",
    ) -> dict[str, Any] | None:
        if self._enhancer is None:
            return None
        target = self.to_shisi(affection_points)
        track = self._track_key(character_id, user_id)
        last = self._enhancer.get_value(character_id, user_id=user_id)
        delta = target - last
        if abs(delta) < 0.01:
            return {"affinity": last, "unlocks": []}
        delta = max(-max_delta, min(max_delta, delta))
        new_val, unlocks = self._enhancer.update(
            character_id, delta, reason, source, user_id=user_id
        )
        if self._stage_engine is not None:
            try:
                self._stage_engine.evaluate(track, new_val)
            except Exception:  # noqa: BLE001
                logger.debug("阶段评估失败（不回退裸角色键）track=%s", track)
        return {"affinity": new_val, "unlocks": unlocks}
