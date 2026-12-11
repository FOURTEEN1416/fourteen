from __future__ import annotations

import re
from dataclasses import dataclass

WECHAT_CHANNEL = "im.wechat"
_OWNER_RE = re.compile(r"^\d+$")
@dataclass(frozen=True)
class SessionKey:
    owner: int | None
    peer: str
    channel: str
    segments: int
    @property
    def is_wechat(self) -> bool:
        return is_wechat(self)
def build(owner_user_id: int | str, peer: str) -> str:
    return f"{int(owner_user_id)}:{str(peer).strip()}"
def parse(session_key: str) -> SessionKey:
    raw = str(session_key or "").strip()
    if not raw:
        return SessionKey(None, "", "", 0)
    parts = raw.split(":")
    marked_wechat = WECHAT_CHANNEL in raw
    if len(parts) == 1:
        return SessionKey(None, parts[0], WECHAT_CHANNEL if marked_wechat else "", 1)
    head = parts[0]
    owner = int(head) if _OWNER_RE.match(head) else None
    if len(parts) == 2:
        channel = WECHAT_CHANNEL if (marked_wechat or owner is not None) else ""
        return SessionKey(owner, parts[1], channel, 2)
    mid = parts[1]
    channel = WECHAT_CHANNEL if marked_wechat else mid
    return SessionKey(owner, ":".join(parts[2:]), channel, len(parts))
def is_wechat(parsed: SessionKey) -> bool:
    if not parsed.peer:
        return False
    if parsed.channel == WECHAT_CHANNEL:
        return True
    return parsed.segments == 2 and parsed.owner is not None
def is_wechat_key(session_key: str) -> bool:
    return is_wechat(parse(session_key))
def owner_of(session_key: str) -> int | None:
    return parse(session_key).owner
def peer_of(session_key: str) -> str:
    return parse(session_key).peer
def split_owner(session_key: str) -> tuple[str, str]:
    raw = str(session_key or "").strip()
    if not raw:
        return "", ""
    head, sep, rest = raw.partition(":")
    if not sep:
        return "", raw
    if _OWNER_RE.match(head):
        return head, rest
    return "", raw
_DATE_TAIL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
def character_suffix_of(key: str) -> str:
    raw = str(key or "").strip()
    if "|" not in raw:
        return ""
    tail = raw.rsplit("|", 1)[-1].strip()
    if not tail or _DATE_TAIL_RE.match(tail) or tail.startswith(WECHAT_CHANNEL):
        return ""
    return tail
