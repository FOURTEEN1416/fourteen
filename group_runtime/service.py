"""群聊对外服务层（契约 07 §2 / 04-group-runtime.md）。

路由只调用这里的函数；失败抛 ValueError / RuntimeError，由路由翻译。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from group_runtime import prompt as prompt_mod
from group_runtime import room_store, runtime
from group_runtime.models import (
    GroupEvent,
    Participant,
    RoomState,
    new_event_id,
    new_room_id,
    now_ts,
)

logger = logging.getLogger("group_runtime.service")

_store = room_store.GroupStore()
_LLM_OVERRIDE: Any = None


def get_store() -> room_store.GroupStore:
    """进程共享的群聊存储实例（跨模块一律取它，避免各自 new 出不同库文件）。"""
    return _store


def set_llm_for_tests(fake: Any) -> None:
    """测试注入假 LLM；生产路径从 api.deps 解析真实 LLM。"""
    global _LLM_OVERRIDE
    _LLM_OVERRIDE = fake


def _resolve_llm() -> Any:
    if _LLM_OVERRIDE is not None:
        return _LLM_OVERRIDE
    try:
        from api.deps import deps

        orch = getattr(deps, "orch", None)
        if orch is not None and hasattr(orch, "components"):
            llm = orch.components.get("llm")
            if llm is not None:
                return llm
    except Exception as exc:  # noqa: BLE001
        logger.debug("真实 LLM 解析失败: %s", exc)
    return None


def _summary(state: Any) -> dict[str, Any]:
    members = list(state.members)
    return {
        "room_id": state.room_id,
        "name": state.name,
        "member_ids": members,
        "member_count": len(members),
        "created_at": int(state.created_at),
        "last_event_ts": int(state.last_event_ts),
        "unread": 0,
        "avatar_stack": members[:3],
    }


def _validate_members(member_ids: list[str]) -> list[str]:
    members: list[str] = []
    for mid in member_ids:
        cid = str(mid or "").strip()
        if cid and cid not in members:
            members.append(cid)
    if len(members) < 2:
        raise ValueError("GROUP_TOO_FEW_MEMBERS")
    if len(members) > 6:
        raise ValueError("GROUP_TOO_MANY_MEMBERS")
    return members


async def create_room(user_id: int, name: str, member_ids: list[str]) -> dict[str, Any]:
    members = _validate_members(member_ids)
    name = str(name or "").strip() or "她们"

    room_id = new_room_id()
    created_at = now_ts()
    state = RoomState(
        room_id=room_id,
        user_id=user_id,
        name=name,
        members=members,
        created_at=created_at,
    )
    _store.upsert_room(state)

    for cid in members:
        p = Participant(
            character_id=cid,
            private_scope=f"character:{user_id}:{cid}",
            relations={},
        )
        _store.upsert_participant(user_id, room_id, p)

    system_evt = GroupEvent(
        id=new_event_id(),
        room_id=room_id,
        ts=created_at,
        sender_id="system",
        text=(
            "你、"
            + "、".join(
                prompt_mod.display_name(cid, prompt_mod.load_card(cid)) for cid in members
            )
            + "，都在这里了"
        ),
    )
    _store.append_event(user_id, system_evt)
    state.last_event_id = system_evt.id
    state.last_event_ts = created_at
    _store.upsert_room(state)

    return _summary(state)


def list_rooms(user_id: int) -> list[dict[str, Any]]:
    return [_summary(s) for s in _store.list_rooms(user_id)]


def get_room(user_id: int, room_id: str) -> dict[str, Any] | None:
    state = _store.get_room(user_id, room_id)
    return _summary(state) if state is not None else None


def transcript(
    user_id: int,
    room_id: str,
    before_id: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    events = _store.load_events(user_id, room_id, before_id=before_id, limit=limit)
    return [e.as_dict() for e in events]


def recall(user_id: int, room_id: str, event_id: str) -> dict[str, Any]:
    """撤回自己发的一条群消息：清正文 + 留墓碑，返回墓碑后的投影响应。"""
    room = _store.get_room(user_id, room_id)
    if room is None:
        raise ValueError("ROOM_NOT_FOUND")
    ts = now_ts()
    ok = _store.recall_event(user_id, room_id, str(event_id or ""), ts)
    if not ok:
        raise ValueError("MESSAGE_NOT_RECALLABLE")
    return {"message_id": str(event_id), "room_id": room_id, "recalled_at": ts}


async def stream_from_user(
    user_id: int,
    room_id: str,
    text: str,
    *,
    client_msg_id: str = "",
    mentions: list[str] = (),
    reply_to: str = "",
) -> AsyncIterator[dict[str, Any]]:
    state = _store.get_room(user_id, room_id)
    if state is None:
        raise ValueError("ROOM_NOT_FOUND")

    user_evt = GroupEvent(
        id=new_event_id(),
        room_id=room_id,
        ts=now_ts(),
        sender_id=f"user:{user_id}",
        text=str(text or ""),
        mentions=tuple(mentions or ()),
        reply_to=(reply_to or None),
    )
    _store.append_event(user_id, user_evt)

    rt = await runtime.GroupRuntime.load(
        user_id,
        room_id,
        _store,
        llm=_resolve_llm(),
    )
    async for evt in rt.run(
        user_evt,
        ack_event_id=user_evt.id,
        client_msg_id=client_msg_id,
    ):
        yield evt


async def simulate(
    user_id: int,
    room_id: str,
    *,
    rounds: int = 2,
    seed_text: str = "",
) -> AsyncIterator[dict[str, Any]]:
    state = _store.get_room(user_id, room_id)
    if state is None:
        raise ValueError("ROOM_NOT_FOUND")

    rt = await runtime.GroupRuntime.load(
        user_id,
        room_id,
        _store,
        llm=_resolve_llm(),
        max_turns=max(1, int(rounds)),
    )

    recent = rt.events[-1] if rt.events else None
    if recent is not None:
        trigger = recent
    else:
        trigger = GroupEvent(
            id=new_event_id(),
            room_id=room_id,
            ts=now_ts(),
            sender_id="system",
            text=seed_text or "大家在群里随便聊两句吧",
        )
        _store.append_event(user_id, trigger)

    async for evt in rt.run(trigger, ack_event_id=trigger.id):
        yield evt
