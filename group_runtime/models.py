"""群聊运行时冻结契约。

对应 docs/app/contracts/04-group-runtime.md。
关键语义：没有导演。每个角色自己算 impulse、自己决定说/不说。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

DECISIONS = ("speak", "decline", "silent")

PART_WEIGHTS: dict[str, float] = {
    "addressed": 1.0,
    "relevance": 1.0,
    "relation": 1.0,
    "mood": 0.8,
    "personality": 0.9,
    "randomness": 0.5,
    "silence": 1.0,
}

DEFAULT_THRESHOLD = 62.0
DEFAULT_MAX_TURNS = 3
SPEAK_COOLDOWN_ROUNDS = 2
SPEAK_COOLDOWN_SECONDS = 8


def new_event_id() -> str:
    return f"evt_{uuid.uuid4().hex}"


def new_room_id() -> str:
    return f"g_{uuid.uuid4().hex[:8]}"


def now_ts() -> int:
    return int(time.time())


@dataclass(frozen=True)
class GroupEvent:
    id: str
    room_id: str
    ts: int
    sender_id: str  # "user:1" | "character:shisi" | "system"
    text: str
    mentions: tuple[str, ...] = ()
    reply_to: str | None = None
    visibility: str = "group"
    impulse: float | None = None
    # 撤回墓碑：非空表示这条被撤回了，正文已被清空（不物理删除）
    recalled_at: int | None = None

    @property
    def is_character(self) -> bool:
        return self.sender_id.startswith("character:")

    @property
    def character_id(self) -> str:
        return self.sender_id.split(":", 1)[1] if self.is_character else ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "room_id": self.room_id,
            "ts": self.ts,
            "sender_id": self.sender_id,
            "text": self.text,
            "mentions": list(self.mentions),
            "reply_to": self.reply_to,
            "visibility": self.visibility,
            "impulse": None if self.impulse is None else round(float(self.impulse), 1),
            "recalled_at": self.recalled_at,
        }

    def to_row(self) -> dict[str, Any]:
        import json

        return {
            "id": self.id,
            "room_id": self.room_id,
            "ts": int(self.ts),
            "sender_id": self.sender_id,
            "text": self.text,
            "mentions": json.dumps(list(self.mentions), ensure_ascii=False),
            "reply_to": self.reply_to,
            "visibility": self.visibility,
            "impulse": self.impulse,
        }

    @classmethod
    def from_row(cls, row: Any) -> GroupEvent:
        import json

        if hasattr(row, "keys"):
            raw = row["mentions"]
        elif hasattr(row, "get"):
            raw = row.get("mentions")
        else:
            raw = None
        try:
            mentions = tuple(json.loads(raw or "[]"))
        except (TypeError, ValueError):
            mentions = ()
        row_keys = row.keys()  # sqlite3.Row 的 `in` 判断的是值，列名必须查 keys()
        return cls(
            id=str(row["id"]),
            room_id=str(row["room_id"]),
            ts=int(row["ts"]),
            sender_id=str(row["sender_id"]),
            text=str(row["text"] or ""),
            mentions=mentions,
            reply_to=(str(row["reply_to"]) if row["reply_to"] else None),
            visibility=str(row["visibility"] or "group"),
            impulse=(float(row["impulse"]) if row["impulse"] is not None else None),
            recalled_at=(
                int(row["recalled_at"])
                if ("recalled_at" in row_keys and row["recalled_at"] is not None)
                else None
            ),
        )


@dataclass(frozen=True)
class Consideration:
    """一个角色在这一轮自己的判断结果（可回放、可给 UI 解释「为什么是她」）。"""

    character_id: str
    impulse: float
    parts: dict[str, float]
    decided: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "character_id": self.character_id,
            "impulse": round(float(self.impulse), 1),
            "parts": {k: round(float(v), 1) for k, v in self.parts.items()},
            "decided": self.decided,
            "reason": self.reason,
        }


@dataclass
class Participant:
    character_id: str
    private_scope: str
    relations: dict[str, Any] = field(default_factory=dict)
    last_spoke_at: int = 0
    cooldown_until: int = 0
    later_intent: str | None = None
    spoke_count: int = 0

    def in_cooldown(self, ts: int) -> bool:
        return ts < self.cooldown_until

    def as_dict(self) -> dict[str, Any]:
        return {
            "character_id": self.character_id,
            "last_spoke_at": self.last_spoke_at,
            "cooldown_until": self.cooldown_until,
            "later_intent": self.later_intent,
            "spoke_count": self.spoke_count,
        }


@dataclass
class RoomState:
    room_id: str
    user_id: int
    name: str
    members: list[str]
    created_at: int
    last_event_id: str | None = None
    last_event_ts: int = 0
    rounds_total: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "name": self.name,
            "member_ids": list(self.members),
            "member_count": len(self.members),
            "created_at": int(self.created_at),
            "last_event_ts": int(self.last_event_ts),
        }

