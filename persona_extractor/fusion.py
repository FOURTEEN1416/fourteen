from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from .emotion_coupler import EmotionCoupler
from .pado_detector import PADODetector
from .persona_bank import UserPersonaBank
from .style_vectorizer import StyleVectorizer

logger = logging.getLogger("persona_extractor")
def profile_scope(character_id: str, session_id: str = "") -> str:
    cid = (character_id or "").strip()
    sid = (session_id or "").strip()
    if cid and sid:
        return f"{cid}:{sid}"
    return cid or sid
class PersonaExtractor:
    def __init__(
        self,
        llm_gateway=None,
        db_path: str = "./data/sqlite.db",
        pado_mode: str = "lite",
        user_id: str = "default",
        detect_frequency: int = 3,
        inject_persona: bool = True,
        enable_mental_health: bool = True,
        non_blocking: bool = True,
    ):
        self._llm = llm_gateway
        self.user_id = user_id
        self.detect_frequency = detect_frequency
        self.inject_persona = inject_persona
        self.non_blocking = non_blocking
        self._msg_count = 0
        self._msg_counts: dict[str, int] = {user_id: 0}
        self._msg_counts_lock = threading.Lock()
        self._pending: dict[str, asyncio.Task[None]] = {}
        self._pending_lock = threading.Lock()
        self.detector = PADODetector(
            llm_gateway=llm_gateway,
            mode=pado_mode,
        )
        self.bank = UserPersonaBank(db_path=db_path)
        self.vectorizer = StyleVectorizer()
        self.coupler = EmotionCoupler()
        self.enable_mental_health = enable_mental_health
        if enable_mental_health:
            from .cognitive_distortions import CognitiveDistortionDetector
            from .dark_triad import DarkTriadDetector
            from .liwc_analyzer import LiwcAnalyzer
            from .mental_health import MentalHealthScreener
            self.mental_health = MentalHealthScreener(llm_gateway=llm_gateway)
            self.dark_triad = DarkTriadDetector(llm_gateway=llm_gateway)
            self.liwc = LiwcAnalyzer()
            self.cognitive = CognitiveDistortionDetector(llm_gateway=llm_gateway)
        else:
            self.mental_health = None  # type: ignore[assignment]
            self.dark_triad = None  # type: ignore[assignment]
            self.liwc = None  # type: ignore[assignment]
            self.cognitive = None  # type: ignore[assignment]
        self._initialized = False
        logger.info("PersonaExtractor created (mode=%s, freq=%d, inject=%s, mh=%s)",
                      pado_mode, detect_frequency, inject_persona, enable_mental_health)
    async def initialize(self) -> bool:
        if self._initialized:
            return True
        self._initialized = True
        logger.info("PersonaExtractor initialized")
        return True
    async def process_message(
        self,
        message: str,
        context: str = "",
        force_detect: bool = False,
        user_id: str | None = None,
    ) -> str:
        effective_user_id = user_id or self.user_id
        with self._msg_counts_lock:
            message_count = self._msg_counts.get(effective_user_id, 0) + 1
            self._msg_counts[effective_user_id] = message_count
            if effective_user_id == self.user_id:
                self._msg_count = message_count
        should_detect = (
            force_detect
            or message_count == 1
            or message_count % self.detect_frequency == 0
            or not self.bank.is_stable(effective_user_id)
        )
        if not should_detect:
            return self._get_enhancement(effective_user_id)
        if self.non_blocking and self.bank.get_persona(effective_user_id) is not None:
            self._schedule_detection(
                message=message,
                context=context,
                user_id=effective_user_id,
            )
            return self._get_enhancement(effective_user_id)
        await self._detect_and_update(
            message=message,
            context=context,
            user_id=effective_user_id,
        )
        return self._get_enhancement(effective_user_id)
    def _schedule_detection(self, message: str, context: str, user_id: str) -> None:
        with self._pending_lock:
            running = self._pending.get(user_id)
            if running is not None and not running.done():
                return
            task = asyncio.create_task(
                self._detect_and_update(
                    message=message,
                    context=context,
                    user_id=user_id,
                )
            )
            self._pending[user_id] = task
        def _done(finished: asyncio.Task[None]) -> None:
            with self._pending_lock:
                if self._pending.get(user_id) is finished:
                    self._pending.pop(user_id, None)
            if finished.cancelled():
                return
            exc = finished.exception()
            if exc is not None:
                logger.warning("后台人格检测失败 user=%s: %s", user_id, exc)
        task.add_done_callback(_done)
    async def _detect_and_update(self, message: str, context: str, user_id: str) -> None:
        snapshot = await self.detector.detect(
            message=message,
            context=context,
            user_id=user_id,
        )
        current_persona = self.bank.get_persona(user_id)
        if current_persona:
            new_style = self.vectorizer.update(
                message, current_persona.style, weight=0.2
            )
            snapshot.style = new_style
        else:
            new_style = self.vectorizer.analyze([message])
            snapshot.style = new_style
        msg_len = len(message)
        emotion_intensity = abs(snapshot.pad.pleasure) + abs(snapshot.pad.arousal)
        filtered_pad = self.coupler.chameleon_filter(
            snapshot.pad, msg_len, emotion_intensity
        )
        snapshot.pad = filtered_pad
        self.bank.update_persona_with_snapshot(snapshot, user_id)
        if self.enable_mental_health and self.mental_health:
            self._run_mental_health_pipeline(message, context, user_id)
        try:
            from my_character.tone_mimic import ToneMimic  # noqa: F401
            if user_id == self.user_id and hasattr(self, '_tone_mimic') and self._tone_mimic:
                profile_updates = self.vectorizer.to_tone_mimic_profile(snapshot.style)
                self._tone_mimic.update_style_profile(profile_updates)
        except ImportError:
            pass
    def set_tone_mimic(self, tone_mimic) -> None:
        self._tone_mimic = tone_mimic
    def set_user_id(self, user_id: str) -> None:
        if self.user_id != user_id:
            logger.debug("PersonaExtractor user_id 切换: %s → %s", self.user_id, user_id)
            self.user_id = user_id
            self._msg_count = 0
            with self._msg_counts_lock:
                self._msg_counts.setdefault(user_id, 0)
    def _get_enhancement(self, user_id: str | None = None) -> str:
        if not self.inject_persona:
            return ""
        persona = self.bank.get_persona(user_id or self.user_id)
        if persona is None or persona.snapshot_count < 1:
            return ""
        return persona.to_prompt_enhancement()
    def _run_mental_health_pipeline(
        self, message: str, context: str, user_id: str | None = None,
    ) -> None:
        persona = self.bank.get_persona(user_id or self.user_id)
        if persona is None:
            return
        try:
            from .hexaco import HexacoTraits
            hex_traits = HexacoTraits.from_ocean(persona.ocean)
            persona.hexaco = hex_traits.to_dict()
            dt = self.dark_triad.detect(message)
            persona.dark_triad = dt.to_dict()
            liwc_profile = self.liwc.analyze(message)
            persona.liwc = liwc_profile.to_dict()
            cog_result = self.cognitive.detect(message)
            persona.cognitive = cog_result.to_dict()
            mh_snapshot = self.mental_health.quick_screen(message)
            persona.mental_health = mh_snapshot.to_dict()
            self.bank.save_persona(persona)
        except Exception as e:  # noqa: BLE001
            logger.debug("Mental health pipeline skipped: %s", e)
    def adapt_to_emotion_engine(self) -> dict[str, Any]:
        persona = self.bank.get_persona(self.user_id)
        if persona is None:
            return {}
        return self.coupler.adapt_to_emotion_engine(
            persona.pad,
            persona.pad.closest_emotion(),
        )
    def get_ocean_adjusted_pad(self) -> dict[str, float]:
        persona = self.bank.get_persona(self.user_id)
        if persona is None:
            return {"pleasure": 0.0, "arousal": 0.0, "dominance": 0.0}
        adjusted = self.coupler.get_ocean_adjusted_pad(
            persona.ocean, persona.pad
        )
        return adjusted.to_dict()
    def profile_scopes(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> list[str]:
        stored = self.bank.list_persona_scopes()
        cid = (character_id or "").strip()
        sid = (session_id or "").strip()
        if cid and sid:
            exact = profile_scope(cid, sid)
            return [k for k in stored if k == exact]
        if cid:
            return [k for k in stored if k == cid or k.startswith(f"{cid}:")]
        if sid:
            return [k for k in stored if k == sid or k.endswith(f":{sid}")]
        return list(stored)
    def resolve_profile_scope(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> tuple[str, int]:
        scopes = self.profile_scopes(character_id, session_id)
        if scopes:
            return scopes[0], len(scopes)
        cid = (character_id or "").strip()
        sid = (session_id or "").strip()
        if cid or sid:
            return profile_scope(cid, sid), 0
        return self.user_id, 0
    def clear_profiles(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> dict[str, Any]:
        stored = self.bank.list_persona_scopes()
        targets = self.profile_scopes(character_id, session_id)
        if not (character_id or session_id) and self.user_id in stored:
            targets = [*targets, self.user_id]
        cleared = self.bank.clear_users(targets)
        return {
            "targets": targets,
            "cleared": cleared,
            "failed": len(targets) - cleared,
        }
    def profile_summary(self, scope: str, scope_count: int = 1) -> dict:
        persona = self.bank.get_persona(scope)
        if persona is None:
            return {
                "user_id": scope,
                "scope": scope,
                "scope_count": scope_count,
                "status": "insufficient_data",
                "snapshots": 0,
            }
        summary = {
            "user_id": scope,
            "scope": scope,
            "scope_count": scope_count,
            "status": "stable" if self.bank.is_stable(scope) else "learning",
            "stability": round(self.bank.get_stability_score(scope), 3),
            "snapshots": persona.snapshot_count,
            "ocean": persona.ocean.to_dict(),
            "pad": persona.pad.to_dict(),
            "style": persona.style.to_dict(),
            "first_seen": persona.first_seen,
            "last_updated": persona.last_updated,
        }
        if persona.hexaco:
            summary["hexaco"] = persona.hexaco
        if persona.dark_triad:
            summary["dark_triad"] = persona.dark_triad
        if persona.mental_health:
            summary["mental_health"] = persona.mental_health
        if persona.liwc:
            summary["liwc"] = persona.liwc
        if persona.cognitive:
            summary["cognitive"] = persona.cognitive
        return summary
    def health_check(self) -> dict:
        return {
            "initialized": self._initialized,
            "detector": self.detector.health_check(),
            "bank": self.bank.health_check(),
            "user_id": self.user_id,
            "msg_count": self._msg_count,
            "inject_persona": self.inject_persona,
            "detect_frequency": self.detect_frequency,
        }
