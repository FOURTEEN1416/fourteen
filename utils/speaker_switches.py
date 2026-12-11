from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)
LEDGER_ENV = "AGENT_CORE_EVENTS"
SPEAKER_ENV = "SPEAKER_PROACTIVE"
REPLY_ENV = "SPEAKER_REPLY"
REMINDER_ENV = "SPEAKER_REMINDER"
PROACTIVE_VOICE_ENV = "PROACTIVE_VOICE_VIA_PLANE"
_DEFAULT_ON = "1"
_OFF_VALUES = frozenset({"0", "false", "off", "no"})
_AUTO_DISABLED_EVENT = "speaker_auto_disabled:ledger_off"
def _effective(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return _DEFAULT_ON
    return "0" if text.lower() in _OFF_VALUES else "1"
def validate_speaker_switches() -> dict[str, str]:
    ledger = _effective(os.environ.get(LEDGER_ENV))
    speaker = _effective(os.environ.get(SPEAKER_ENV))
    if speaker == "1" and ledger == "0":
        logger.error("%s", _AUTO_DISABLED_EVENT)
        return {"agent_core_events": "0", "speaker_proactive": "0"}
    return {"agent_core_events": ledger, "speaker_proactive": speaker}
def speaker_proactive_enabled() -> bool:
    return validate_speaker_switches()["speaker_proactive"] == "1"
def speaker_reply_enabled() -> bool:
    return _effective(os.environ.get(REPLY_ENV)) == "1"
def speaker_reminder_enabled() -> bool:
    return _effective(os.environ.get(REMINDER_ENV)) == "1"
def proactive_voice_via_plane_enabled() -> bool:
    return _effective(os.environ.get(PROACTIVE_VOICE_ENV)) == "1"
