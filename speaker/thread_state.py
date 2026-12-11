from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger("speaker.thread_state")
class ThreadState:
    def __init__(self, session_key: str, character_id: str = ""):
        self.session_key = str(session_key or "").strip()
        self.character_id = str(character_id or "").strip()
    def snapshot(self) -> dict[str, Any]:
        if not self.character_id:
            return {}
        try:
            from utils import topic_state
            return topic_state.get_topic_snapshot(
                self.session_key, self.character_id
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] snapshot 失败 session=%s: %s", self.session_key, e)
            return {}
    def text_block(self) -> str:
        if not self.character_id:
            return ""
        try:
            from utils import topic_state
            return topic_state.render_topic_state_block(self.snapshot()) or ""
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] text_block 失败 session=%s: %s", self.session_key, e)
            return ""
    def record_turn(
        self,
        user_message: str,
        assistant_reply: str = "",
        *,
        turn_id: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not self.character_id:
            return {}
        try:
            from utils import topic_state
            return topic_state.update_after_turn(
                self.session_key,
                self.character_id,
                user_message,
                assistant_reply,
                turn_id=turn_id,
                now=now,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] record_turn 失败 session=%s: %s", self.session_key, e)
            return {}
    def take_plan(
        self, now: datetime | None = None, consume: bool = False
    ) -> dict[str, Any] | None:
        if not self.character_id:
            return None
        try:
            from utils import topic_state
            return topic_state.take_next_plan(
                self.session_key,
                self.character_id,
                now=now,
                consume=consume,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] take_plan 失败 session=%s: %s", self.session_key, e)
            return None
    def save_plan(
        self,
        topic: str,
        intent: str,
        wait_minutes: int = 0,
        *,
        planned_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        if not self.character_id:
            return None
        try:
            from utils import topic_state
            return topic_state.save_next_plan(
                self.session_key,
                self.character_id,
                topic,
                intent,
                wait_minutes=wait_minutes,
                planned_at=planned_at,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] save_plan 失败 session=%s: %s", self.session_key, e)
            return None
    def mark_recalled(self, topic_id: str, *, now: datetime | None = None) -> bool:
        if not self.character_id:
            return False
        try:
            from utils import topic_state
            return bool(
                topic_state.mark_topic_recalled(
                    self.session_key, self.character_id, topic_id, now=now
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] mark_recalled 失败 session=%s: %s", self.session_key, e)
            return False
    def followup_allowed(
        self, topic: str, *, now: datetime | None = None, limit: int = 1,
    ) -> bool:
        if not self.character_id:
            return True
        try:
            from utils import topic_state
            return bool(
                topic_state.topic_followup_allowed(
                    self.session_key,
                    self.character_id,
                    topic,
                    now=now,
                    limit=limit,
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] followup_allowed 失败 session=%s: %s", self.session_key, e)
            return True
    def note_followup(
        self, topic: str, *, now: datetime | None = None,
    ) -> bool:
        if not self.character_id:
            return False
        try:
            from utils import topic_state
            return bool(
                topic_state.note_topic_followup(
                    self.session_key, self.character_id, topic, now=now
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][thread] note_followup 失败 session=%s: %s", self.session_key, e)
            return False
