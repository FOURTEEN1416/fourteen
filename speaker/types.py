from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UtteranceIntent:
    source: str
    session_key: str
    character_id: str = ""
    payload: dict[str, Any] | None = None
@dataclass(frozen=True)
class DeliveryResult:
    accepted: bool
    accepted_text: str = ""
    segments: tuple[str, ...] = ()
    channel: str = ""
    reason: str = ""
