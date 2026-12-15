"""状态投影：CharacterState 是事件的投影。

唯一写入口是 `apply_event(state, event)`；禁止在别处 random 直接写 mood/energy。
衰减由 clock 生成状态事件走同一入口落地。
"""

from __future__ import annotations

import json
import re
import sqlite3

from world.models import CharacterState, WorldEvent

_NEED_KEYS = ("rest", "social", "eat", "solitude")

# 效果文本里的增量标记：心情 -6 / 精力 +5 / rest -2 / 社交 4
_DELTA_RE = re.compile(
    r"(心情|情绪|精力|energy|休息|rest|社交|social|吃饭|eat|独处|solitude)\s*([+-]?\d+)"
)

# 同义词 → 状态字段
_FIELD_ALIAS: dict[str, str] = {
    "心情": "mood", "情绪": "mood",
    "精力": "energy", "energy": "energy",
    "休息": "rest", "rest": "rest",
    "社交": "social", "social": "social",
    "吃饭": "eat", "eat": "eat",
    "独处": "solitude", "solitude": "solitude",
}

_COMFORT_WORDS = ("安慰", "陪着", "谢谢", "喜欢", "一起吃饭", "拥抱", "关心")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _row_to_state(row: sqlite3.Row) -> CharacterState:
    state = CharacterState(
        character_id=str(row["character_id"]),
        user_id=int(row["user_id"]),
        loc=str(row["loc"]),
        act=str(row["act"]),
        mood=int(row["mood"]),
        energy=int(row["energy"]),
        updated_at=int(row["updated_at"]),
        reason_event_id=(row["reason_event_id"] or None),
    )
    try:
        needs = json.loads(row["needs"] or "{}")
        if isinstance(needs, dict):
            state.needs.update({k: int(v) for k, v in needs.items() if k in _NEED_KEYS})
    except (TypeError, ValueError):
        pass
    try:
        traits = json.loads(row["traits"] or "{}")
        if isinstance(traits, dict):
            state.traits.update({k: float(v) for k, v in traits.items()})
    except (TypeError, ValueError):
        pass
    state.chapter_id = str(row["chapter_id"])
    state.chapter_stage = str(row["chapter_stage"])
    return state


def load_state(user_id: int, character_id: str) -> CharacterState:
    """读取角色状态；无记录时返回默认 fallback 状态（不依赖角色卡）。"""
    from world.store import connection

    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM world_state WHERE user_id=? AND character_id=?",
            (int(user_id), str(character_id)),
        ).fetchone()
    if row is None:
        return CharacterState(character_id=str(character_id), user_id=int(user_id))
    return _row_to_state(row)


def save_state(conn: sqlite3.Connection, state: CharacterState) -> None:
    """状态行 upsert（状态表允许写，事件表仍然只 append）。"""
    conn.execute(
        "INSERT INTO world_state "
        "(user_id, character_id, loc, act, mood, energy, needs, traits, "
        "chapter_id, chapter_stage, updated_at, reason_event_id) "
        "VALUES (:user_id, :character_id, :loc, :act, :mood, :energy, :needs, "
        ":traits, :chapter_id, :chapter_stage, :updated_at, :reason_event_id) "
        "ON CONFLICT(user_id, character_id) DO UPDATE SET "
        "loc=excluded.loc, act=excluded.act, mood=excluded.mood, "
        "energy=excluded.energy, needs=excluded.needs, traits=excluded.traits, "
        "chapter_id=excluded.chapter_id, chapter_stage=excluded.chapter_stage, "
        "updated_at=excluded.updated_at, reason_event_id=excluded.reason_event_id",
        {
            "user_id": int(state.user_id),
            "character_id": str(state.character_id),
            "loc": state.loc,
            "act": state.act,
            "mood": int(state.mood),
            "energy": int(state.energy),
            "needs": json.dumps(state.needs, ensure_ascii=False),
            "traits": json.dumps(state.traits, ensure_ascii=False),
            "chapter_id": state.chapter_id,
            "chapter_stage": state.chapter_stage,
            "updated_at": int(state.updated_at),
            "reason_event_id": state.reason_event_id,
        },
    )


def _apply_delta(state: CharacterState, field: str, delta: int) -> None:
    if field == "mood":
        state.mood = _clamp(state.mood + delta, -100, 100)
    elif field == "energy":
        state.energy = _clamp(state.energy + delta, 0, 100)
    elif field in _NEED_KEYS:
        state.needs[field] = _clamp(state.needs.get(field, 40) + delta, 0, 100)


def apply_event(state: CharacterState, event: WorldEvent) -> None:
    """事件 → 状态投影的唯一写入口。

    顺序：地点/行动/事由落盘 → 解析效果文本增量 → 基础情绪反应 → 特质漂移。
    不在这里生成新事件，也不触碰关系表。
    """
    state.loc = event.loc or state.loc
    state.act = event.action or state.act
    state.reason_event_id = event.id
    state.updated_at = event.ts

    text = f"{event.action} {event.effect}"
    for alias, raw in _DELTA_RE.findall(text):
        field = _FIELD_ALIAS[alias]
        _apply_delta(state, field, int(raw))

    # 基础反应：用户主动搭话 → 心情与社交需求小幅回升；其余来源无默认增减
    if event.source == "user":
        state.mood = _clamp(state.mood + 2, -100, 100)
        state.needs["social"] = _clamp(state.needs.get("social", 40) + 1, 0, 100)

    # 特质缓慢漂移：被安慰/被喜欢时暖意小幅上升；每日上限由时钟聚合约束
    if any(word in text for word in _COMFORT_WORDS):
        state.traits["warmth"] = min(1.0, state.traits.get("warmth", 0.5) + 0.005)
