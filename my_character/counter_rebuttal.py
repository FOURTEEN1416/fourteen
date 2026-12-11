from __future__ import annotations

import logging
import threading

logger = logging.getLogger("counter_rebuttal")
class CounterRebuttal:
    TRIGGER_PATTERNS = ["没事", "我没事", "我很好", "还行", "还好"]
    THRESHOLD = 5
    def __init__(self):
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()
    def _is_perfunctory(self, message: str) -> bool:
        if not message:
            return False
        msg = message.strip()
        if len(msg) > 10:
            return False
        return any(p in msg for p in self.TRIGGER_PATTERNS)
    def check_and_increment(self, message: str, session_id: str) -> int | None:
        if not session_id:
            session_id = "__default__"
        with self._lock:
            if not self._is_perfunctory(message):
                if self._counts.get(session_id, 0) > 0:
                    self._counts[session_id] = 0
                    logger.debug("CounterRebuttal reset: session=%s", session_id)
                return None
            current = self._counts.get(session_id, 0) + 1
            self._counts[session_id] = current
            logger.debug(
                "CounterRebuttal increment: session=%s count=%d", session_id, current
            )
            if current >= self.THRESHOLD:
                self._counts[session_id] = 0
                logger.info(
                    "CounterRebuttal triggered: session=%s count=%d", session_id, current
                )
                return current
            return None
    def reset(self, session_id: str) -> None:
        if not session_id:
            return
        with self._lock:
            if session_id in self._counts:
                del self._counts[session_id]
    def get_count(self, session_id: str) -> int:
        if not session_id:
            return 0
        with self._lock:
            return self._counts.get(session_id, 0)
