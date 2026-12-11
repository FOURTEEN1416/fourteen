from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from utils.session_key import is_wechat_key, peer_of

HISTORY_RECENT_LIMIT = 20
class Speaker(str, Enum):
    USER = "user"
    CHARACTER = "character"
    NARRATOR = "narrator"
    @property
    def llm_role(self) -> str:
        return {Speaker.USER: "user", Speaker.CHARACTER: "assistant", Speaker.NARRATOR: "system"}[self]
    @classmethod
    def from_role(cls, role: str) -> Speaker:
        r = str(role or "").strip().lower()
        if r in {"user", "human"}:
            return cls.USER
        if r in {"assistant", "ai", "bot", "character"}:
            return cls.CHARACTER
        return cls.NARRATOR
@dataclass
class Turn:
    turn_id: str = ""
    session_key: str = ""
    user_key: str = ""
    character_id: str = ""
    channel: str = ""
    user_text: str = ""
    reply_text: str = ""
    emotion_tag: str = ""
    importance: float = 0.0
    ts: str = ""
    row_ids: list[int] = field(default_factory=list)
    @property
    def is_complete(self) -> bool:
        return bool(self.user_text) and bool(self.reply_text)
    @property
    def is_wechat(self) -> bool:
        return is_wechat_key(self.session_key)
    @property
    def peer(self) -> str:
        return peer_of(self.session_key)
def isolation_key(user_key: str, character_id: str) -> str:
    return f"{str(user_key or '').strip()}::{str(character_id or '').strip()}"
def build_turns(rows: list[dict[str, Any]] | None) -> list[Turn]:
    turns: list[Turn] = []
    current: Turn | None = None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        speaker = Speaker.from_role(str(row.get("role") or ""))
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        row_id = int(row.get("id") or 0)
        if speaker is Speaker.USER or current is None or current.reply_text:
            current = Turn(
                turn_id=str(row.get("turn_id") or ""),
                session_key=str(row.get("session_id") or ""),
                user_key=str(row.get("user_key") or row.get("session_id") or ""),
                character_id=str(row.get("character_id") or ""),
                channel=str(row.get("channel") or ""),
                emotion_tag=str(row.get("emotion_tag") or ""),
                importance=float(row.get("importance") or 0.0),
                ts=str(row.get("created_at") or ""),
            )
            turns.append(current)
        if speaker is Speaker.USER and not current.user_text:
            current.user_text = content
        else:
            current.reply_text = (
                f"{current.reply_text}\n{content}".strip() if current.reply_text else content
            )
        if row_id:
            current.row_ids.append(row_id)
    return turns
def render_turns(
    turns: list[Turn] | None,
    user_label: str = "用户",
    character_label: str = "我",
) -> list[str]:
    out: list[str] = []
    for turn in turns or []:
        if turn.user_text:
            out.append(f"{user_label}: {turn.user_text}")
        if turn.reply_text:
            out.append(f"{character_label}: {turn.reply_text}")
    return out
def filter_by_character(turns: list[Turn] | None, character_id: str) -> list[Turn]:
    cid = str(character_id or "").strip()
    if not cid:
        return list(turns or [])
    return [t for t in (turns or []) if t.character_id == cid]
