"""投影：给 App 的只读快照。

纪律：本模块所有函数不得写库、不得生成事件；事件只由 clock.settle / 用户消息 / 群聊发言产生。
DTO 字段逐字对齐 02-app-v1-rest.md §2.6–2.10。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from world import ledger, places, relations
from world import state as state_mod
from world.models import RelationEdge, WorldEvent

_BEIJING = timezone(timedelta(hours=8))
_TS_FMT = "%Y-%m-%d %H:%M:%S"

# 投影快照短 TTL 缓存（v190 性能优化）：App 打开世界页会连续拉 now/life/关系网，
# 旧实现每次都重连库 + 多表重读。缓存按 (视图, 用户, 角色) 存快照，TTL 2s；
# 世界写入（事件追加 / 离线结算 / 用户消息）由服务层调 invalidate_world 清本进程
# 对应角色缓存。语义边界：TTL 内读到的世界状态最多滞后 2s（now 时间戳同理），
# 对只读视图可接受；本进程写后即清，多 worker 下其他 worker 最长在 2s TTL 后收敛。
_PROJ_CACHE: dict[str, tuple[float, Any]] = {}
_PROJ_TTL_SEC = 2.0


def invalidate_world(user_id: int, character_id: str) -> None:
    """世界写入后清空该 (用户, 角色) 的投影缓存。"""
    for key in list(_PROJ_CACHE):
        parts = key.split("|")
        if len(parts) >= 3 and parts[1] == str(user_id) and parts[2] == str(character_id):
            _PROJ_CACHE.pop(key, None)


def _cached(view: str, user_id: int, character_id: str, producer: Callable[[], Any]) -> Any:
    key = f"{view}|{user_id}|{character_id}"
    hit = _PROJ_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _PROJ_TTL_SEC:
        return hit[1]
    payload = producer()
    _PROJ_CACHE[key] = (time.monotonic(), payload)
    return payload


def _session_key(user_id: int, character_id: str) -> str:
    return f"character:{user_id}:{character_id}"


def _plan_epoch(plan: dict[str, Any] | None) -> int | None:
    if not plan:
        return None
    raw = str(plan.get("next_at") or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.strptime(raw, _TS_FMT).replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None


def _mood_label(value: int) -> str:
    if value >= 60:
        return "心情很好"
    if value >= 20:
        return "有点开心"
    if value > -20:
        return "平静"
    if value > -60:
        return "有点烦"
    return "很难过"


def _plan_for(user_id: int, character_id: str) -> dict[str, Any] | None:
    """复用既有话题状态机的下一步计划（只读，不消费）。"""
    from utils import topic_state

    return topic_state.take_next_plan(
        _session_key(user_id, character_id),
        character_id,
        consume=False,
    )


def now_view(user_id: int, character_id: str, now: int | None = None) -> dict[str, Any]:
    """§2.6 此刻视图（TTL 缓存快照）。"""
    return _cached("now", user_id, character_id, lambda: _now_view(user_id, character_id, now))


def _now_view(user_id: int, character_id: str, now: int | None = None) -> dict[str, Any]:
    now = int(now) if now is not None else ledger.epoch_now()
    state_obj = state_mod.load_state(user_id, character_id)

    cause_event: WorldEvent | None = None
    if state_obj.reason_event_id:
        cause_event = ledger.get_event(user_id, state_obj.reason_event_id)

    plan = _plan_for(user_id, character_id)
    next_at = _plan_epoch(plan)
    next_text = ""
    if plan:
        next_text = str(plan.get("intent") or plan.get("topic") or "").strip()
    if not next_text:
        next_at = now + 3600
        next_text = "接着聊聊"

    return {
        "character_id": str(character_id),
        "ts": now,
        "day": ledger.local_day(now),
        "place": places.resolve_place(state_obj.loc),
        "action": {"id": state_obj.loc, "text": state_obj.act},
        "mood": {
            "value": int(state_obj.mood),
            "label": _mood_label(state_obj.mood),
            "reason_event_id": state_obj.reason_event_id,
        },
        "energy": int(state_obj.energy),
        "needs": dict(state_obj.needs),
        "cause": {
            "event_id": cause_event.id if cause_event else None,
            "text": cause_event.action if cause_event else "",
            "cause": cause_event.cause if cause_event else "",
            "effect": cause_event.effect if cause_event else "",
        },
        "next": {"at": int(next_at), "text": next_text},
        "chapter": places.resolve_chapter(
            state_obj.chapter_id, stage=state_obj.chapter_stage
        ),
        "updated_at": int(state_obj.updated_at),
    }


def life_view(user_id: int, character_id: str) -> dict[str, Any]:
    """§2.7 生活线（TTL 缓存快照）。"""
    return _cached("life", user_id, character_id, lambda: _life_view(user_id, character_id))


def _life_view(user_id: int, character_id: str) -> dict[str, Any]:
    now = ledger.epoch_now()
    week_ago = now - 7 * 86400
    recent = ledger.recent_events(user_id, character_id, limit=100)
    beats = [
        {"ts": int(e.ts), "text": e.action, "event_id": e.id}
        for e in recent
        if e.ts >= week_ago and e.action != "休整"
    ]
    today = [
        {"ts": int(e.ts), "text": e.action, "event_id": e.id}
        for e in ledger.events_of_day(user_id, character_id, ledger.local_day(now))
        if e.action != "休整"
    ]

    plan = _plan_for(user_id, character_id)
    tomorrow: list[dict[str, Any]] = []
    next_at = _plan_epoch(plan)
    if plan and next_at is not None:
        # 只把真正落在“明天”的计划放进明天；当晚尚未执行的计划不再冒充明天。
        tomorrow_str = ledger.local_day(now + 86400)
        if ledger.local_day(int(next_at)) == tomorrow_str:
            tomorrow.append({"at": int(next_at), "text": str(plan.get("intent") or plan.get("topic") or "")})

    state_obj = state_mod.load_state(user_id, character_id)
    return {
        "character_id": str(character_id),
        "chapters": [
            {
                **places.resolve_chapter(state_obj.chapter_id, stage=state_obj.chapter_stage),
                "beats": beats,
            }
        ],
        "today": today,
        "tomorrow": tomorrow,
    }


def _seed_cast_edges(user_id: int, character_id: str) -> list[RelationEdge]:
    """新用户关系网为空时，先给出三人基础关系，避免“她身边的人”永远空白。

    这是世界设定的初始状态，不是从聊天里抽取的记忆；真实聊天产生共同事件后，
    relations.apply_event 会在这个基础上继续累加。
    """
    cast = {"default": ("alan", "xiaoman"), "alan": ("default", "xiaoman"), "xiaoman": ("default", "alan")}
    others = cast.get(str(character_id))
    if not others:
        return []
    now = ledger.epoch_now()
    seeds = {
        "alan": ("一起合租，常为谁洗碗拌嘴", 58.0, 6.0, 5),
        "xiaoman": ("她常来借书，顺便蹭一顿饭", 44.0, 0.0, 3),
        "default": ("认识很久了，很多事不用解释", 66.0, 0.0, 7),
    }
    out: list[RelationEdge] = []
    for other in others:
        text, close, tension, shared = seeds.get(other, ("认识的人", 35.0, 0.0, 1))
        out.append(
            RelationEdge(
                from_id=str(character_id),
                to_id=other,
                close=close,
                tension=tension,
                shared=shared,
                last_event_id=None,
                last_ts=now - 5400,
                samples=[{"ts": now - 5400, "text": text, "event_id": "seed"}],
            )
        )
    return out


def relation_web(user_id: int, character_id: str) -> dict[str, Any]:
    """§2.8 关系网（TTL 缓存快照）。"""
    return _cached("relation", user_id, character_id, lambda: _relation_web(user_id, character_id))


def _relation_web(user_id: int, character_id: str) -> dict[str, Any]:
    edges = relations.load_edges(user_id)
    if not edges:
        edges = _seed_cast_edges(user_id, character_id)
    node_ids: set[str] = {str(character_id)}
    for edge in edges:
        node_ids.add(edge.from_id)
        node_ids.add(edge.to_id)

    nodes = [
        {"id": nid, "name": nid, "avatar_url": ""}
        for nid in sorted(node_ids)
    ]
    return {
        "nodes": nodes,
        "edges": [edge.as_dict() for edge in edges],
    }


def replay(
    user_id: int,
    character_id: str,
    before_ts: int = 0,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """§2.9 事件回放。"""
    events = ledger.recent_events(
        user_id, character_id=character_id, limit=limit, before_ts=before_ts
    )
    return [event.as_dict() for event in events]


def daily(user_id: int, character_id: str, day: str | None = None) -> dict[str, Any]:
    """§2.10 世界日报。"""
    day = day or ledger.local_day(ledger.epoch_now())
    events = ledger.events_of_day(user_id, character_id, day)

    # 按事件顺序重放状态，得到心情曲线（纯内存，不落库）
    probe = state_mod.load_state(user_id, character_id)
    mood_curve: list[dict[str, int]] = []
    places_minutes: dict[str, int] = {}
    people: dict[str, int] = {}
    place_names: dict[str, str] = {}

    key_event: WorldEvent | None = None
    for event in events:
        state_mod.apply_event(probe, event)
        mood_curve.append({"ts": int(event.ts), "value": int(probe.mood)})
        places_minutes[event.loc] = places_minutes.get(event.loc, 0) + 30
        place_names.setdefault(event.loc, event.loc)
        for speaker in tuple(event.actors) + tuple(event.witnesses):
            if speaker.startswith("character:"):
                other = speaker[len("character:"):]
                if other and other != character_id:
                    people[other] = people.get(other, 0) + 1
        if key_event is None or event.salience > key_event.salience:
            key_event = event

    headline = key_event.action if key_event else "今天还没有特别的事"
    return {
        "day": day,
        "character_id": str(character_id),
        "headline": headline,
        "places": [
            {"id": loc, "name": place_names.get(loc, loc), "minutes": minutes}
            for loc, minutes in sorted(places_minutes.items(), key=lambda kv: -kv[1])
        ],
        "people": [
            {"character_id": cid, "name": cid, "count": count}
            for cid, count in sorted(people.items(), key=lambda kv: -kv[1])
        ],
        "mood_curve": mood_curve,
        "key_event_id": key_event.id if key_event else None,
    }
