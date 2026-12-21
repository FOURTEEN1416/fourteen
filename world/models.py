"""世界域的冻结数据契约。

只放数据类型与序列化，不含行为：行为分散在 ledger/clock/state/relations/projection。
任何模块改这里的字段 = 改契约，必须同步 docs/app/contracts/05-world.md 与 App 端 TS 镜像。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

VISIBILITIES = ("private", "shared", "public")
SOURCES = ("world", "user", "system", "social")


def new_event_id() -> str:
    return f"evt_{uuid.uuid4().hex}"


def _json_list(items: Iterable[str]) -> str:
    return json.dumps(list(items), ensure_ascii=False)


def _read_list(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(x) for x in raw]
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


@dataclass(frozen=True)
class WorldEvent:
    """账本里的一条事实。先写事件，再改状态。"""

    id: str
    user_id: int
    ts: int
    day: str
    actors: tuple[str, ...]
    witnesses: tuple[str, ...]
    loc: str
    action: str
    cause: str
    effect: str
    salience: float
    visibility: str
    source: str
    character_id: str | None = None
    room_id: str | None = None
    turn_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ts": self.ts,
            "day": self.day,
            "actors": list(self.actors),
            "witnesses": list(self.witnesses),
            "loc": self.loc,
            "action": self.action,
            "cause": self.cause,
            "effect": self.effect,
            "salience": round(float(self.salience), 3),
            "visibility": self.visibility,
            "source": self.source,
            "character_id": self.character_id,
            "room_id": self.room_id,
            "turn_id": self.turn_id,
        }

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": int(self.user_id),
            "ts": int(self.ts),
            "day": self.day,
            "actors": _json_list(self.actors),
            "witnesses": _json_list(self.witnesses),
            "loc": self.loc,
            "action": self.action,
            "cause": self.cause,
            "effect": self.effect,
            "salience": float(self.salience),
            "visibility": self.visibility,
            "source": self.source,
            "character_id": self.character_id,
            "room_id": self.room_id,
            "turn_id": self.turn_id,
        }

    @classmethod
    def from_row(cls, row: Any) -> WorldEvent:
        get = row.get if hasattr(row, "get") else (lambda k, d=None: row[k])
        return cls(
            id=str(get("id")),
            user_id=int(get("user_id")),
            ts=int(get("ts")),
            day=str(get("day")),
            actors=tuple(_read_list(get("actors"))),
            witnesses=tuple(_read_list(get("witnesses"))),
            loc=str(get("loc") or ""),
            action=str(get("action") or ""),
            cause=str(get("cause") or ""),
            effect=str(get("effect") or ""),
            salience=float(get("salience") or 0.0),
            visibility=str(get("visibility") or "private"),
            source=str(get("source") or "world"),
            character_id=(str(get("character_id")) if get("character_id") else None),
            room_id=(str(get("room_id")) if get("room_id") else None),
            turn_id=(str(get("turn_id")) if get("turn_id") else None),
        )


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    kind: str  # home | work | street | shop | cafe | transit | other

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "kind": self.kind}


@dataclass(frozen=True)
class Chapter:
    id: str
    title: str
    stage: str

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "stage": self.stage}


@dataclass
class CharacterState:
    """状态是事件的投影：只能由 apply_event / 时钟衰减写入。"""

    character_id: str
    user_id: int = 0
    loc: str = "home"
    act: str = "看书"
    mood: int = 62
    energy: int = 68
    needs: dict[str, int] = field(
        default_factory=lambda: {"rest": 50, "social": 40, "eat": 40, "solitude": 40}
    )
    traits: dict[str, float] = field(
        default_factory=lambda: {"warmth": 0.5, "coldness": 0.3, "playfulness": 0.4, "gloom": 0.2}
    )
    chapter_id: str = "default"
    chapter_stage: str = "日常"
    updated_at: int = 0
    reason_event_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "character_id": self.character_id,
            "loc": self.loc,
            "act": self.act,
            "mood": int(self.mood),
            "energy": int(self.energy),
            "needs": dict(self.needs),
            "traits": dict(self.traits),
            "chapter_id": self.chapter_id,
            "chapter_stage": self.chapter_stage,
            "updated_at": int(self.updated_at),
            "reason_event_id": self.reason_event_id,
        }


@dataclass
class RelationEdge:
    """有向边：from 对 to 的观感。"""

    from_id: str
    to_id: str
    close: float = 20.0
    tension: float = 0.0
    shared: int = 0
    last_event_id: str | None = None
    last_ts: int = 0
    samples: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "from": self.from_id,
            "to": self.to_id,
            "close": round(float(self.close), 1),
            "tension": round(float(self.tension), 1),
            "shared": int(self.shared),
            "last_event_id": self.last_event_id,
            "last_ts": int(self.last_ts),
            "samples": list(self.samples)[-5:],
        }
