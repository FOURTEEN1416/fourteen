from __future__ import annotations

import logging
import math
from typing import Any

from .models import OceanTraits, PadState

logger = logging.getLogger("emotion_coupler")
SHORT_MSG_THRESHOLD = 15
HIGH_EMOTION_THRESHOLD = 0.7
class EmotionCoupler:
    def __init__(self, chameleon_threshold: float = 0.5):
        self.chameleon_threshold = chameleon_threshold
    def emotion_to_pad(self, emotion_name: str, intensity: float = 0.5) -> PadState:
        pad = PadState.from_emotion(emotion_name)
        pad.pleasure *= intensity
        pad.arousal *= intensity
        pad.dominance *= intensity
        return pad
    def batch_emotions_to_pad(
        self, emotions: list[tuple[str, float]]
    ) -> list[PadState]:
        return [self.emotion_to_pad(name, intensity)
                for name, intensity in emotions]
    def pad_to_emotion(self, pad: PadState) -> tuple[str, float]:
        closest = pad.closest_emotion()
        target = PadState.from_emotion(closest)
        dist = math.sqrt(
            (pad.pleasure - target.pleasure) ** 2 +
            (pad.arousal - target.arousal) ** 2 +
            (pad.dominance - target.dominance) ** 2
        )
        match = max(0.0, 1.0 - dist / 3.464)
        return closest, match
    def chameleon_filter(
        self,
        pad: PadState,
        message_len: int,
        emotion_intensity: float,
    ) -> PadState:
        compression = 1.0
        if message_len < SHORT_MSG_THRESHOLD:
            factor = message_len / SHORT_MSG_THRESHOLD
            compression *= factor
            logger.debug("Chameleon: short msg, compression=%.2f", compression)
        if emotion_intensity > HIGH_EMOTION_THRESHOLD:
            factor = 1.0 - (emotion_intensity - HIGH_EMOTION_THRESHOLD)
            compression *= max(0.3, factor)
            logger.debug("Chameleon: high emotion, compression=%.2f", compression)
        if compression < 1.0:
            return PadState(
                pleasure=pad.pleasure * compression,
                arousal=pad.arousal * compression,
                dominance=pad.dominance * compression,
            )
        return pad
    def get_ocean_adjusted_pad(self, ocean: OceanTraits, pad: PadState) -> PadState:
        baseline = PadState.from_ocean(ocean)
        return PadState(
            pleasure=max(-1.0, min(1.0, baseline.pleasure + pad.pleasure * 0.3)),
            arousal=max(-1.0, min(1.0, baseline.arousal + pad.arousal * 0.3)),
            dominance=max(-1.0, min(1.0, baseline.dominance + pad.dominance * 0.3)),
        )
    def adapt_to_emotion_engine(
        self,
        pad: PadState,
        engine_emotion_name: str,
    ) -> dict[str, Any]:
        return {
            "pad_pleasure": round(pad.pleasure, 2),
            "pad_arousal": round(pad.arousal, 2),
            "pad_dominance": round(pad.dominance, 2),
            "pad_source_emotion": engine_emotion_name,
            "pad_closest_emotion": self.pad_to_emotion(pad)[0],
        }
    def get_emotion_intensity(
        self,
        pad: PadState,
        emotion_name: str,
    ) -> float:
        target = PadState.from_emotion(emotion_name)
        dist = math.sqrt(
            (pad.pleasure - target.pleasure) ** 2 +
            (pad.arousal - target.arousal) ** 2 +
            (pad.dominance - target.dominance) ** 2
        )
        return max(0.0, 1.0 - dist / 3.464)
