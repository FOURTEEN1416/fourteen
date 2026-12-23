"""群聊：rooms / transcript / messages / stream / simulate

契约见 docs/app/contracts/02-app-v1-rest.md（§1 第 11–16 项、§2.4、§3 幂等）
与 03-realtime.md §2–§4、04-group-runtime.md。本文件由该域 owner 实现，
路由前缀在 api/app_v1/router.py 统一加 /api/app/v1，此处不要再写前缀。

边界纪律：
- 发言权完全在 group_runtime：本文件不做任何「谁说话」判断或排序；
- 事件字典原样转发：不改 type、不增删字段；
- 房间不属于该用户一律 404 APP_CHARACTER_NOT_FOUND，禁止 403；
- 同步 store / service 调用一律经 ``asyncio.to_thread`` 投递，避免阻塞事件循环。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.app_v1 import assets, deps, seeds, store, store_v18_chat
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_INTERNAL,
    AppError,
    GroupCreateBody,
    GroupMessageBody,
    SimulateBody,
)
from api.database import User

router = APIRouter(tags=["app-v1"])

logger = logging.getLogger("api.app_v1.routes_groups")

# 重连同步一次回放的事件上限；实时心跳间隔；单条流最长存活时间（秒）。
_SYNC_LIMIT = 50
_HEARTBEAT_SECONDS = 15.0
_STREAM_MAX_SECONDS = 600.0

# SSE 公共响应头：禁用缓存与缓冲，保证事件即时下发。
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


# ── 投影与小工具（只读，不触碰内核写路径）─────────────────────────────


def _group_key(room_id: str) -> str:
    """未读计数 / 幂等作用域里的群线程标识。"""
    return f"group:{room_id}"


def _group_summary(room: dict[str, Any], unread: int = 0) -> dict[str, Any]:
    """群会话条目（GroupSummary，DTO §2.4）；服务端缺省字段用本地口径补齐。"""
    members = list(room.get("member_ids") or [])
    service_unread = room.get("unread")
    return {
        "room_id": str(room.get("room_id") or ""),
        "name": str(room.get("name") or ""),
        "member_ids": members,
        "member_count": int(room.get("member_count") or len(members)),
        "last_event_ts": int(room.get("last_event_ts") or room.get("created_at") or 0),
        "unread": int(service_unread if service_unread is not None else unread),
        "avatar_stack": list(room.get("avatar_stack") or [""] * len(members)),
        "created_at": int(room.get("created_at") or 0),
    }


def _ensure_room(svc: Any, uid: int, room_id: str) -> dict[str, Any]:
    """房间存在且归属该用户；否则 404 APP_CHARACTER_NOT_FOUND（绝不返回 403）。"""
    room = svc.get_room(uid, room_id)
    if not room:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return room


class GroupRenameBody(BaseModel):
    """改群名请求体（契约 §2.4）。"""

    name: str = Field(..., min_length=1, max_length=40)


def _runtime_state(svc: Any, uid: int, room_id: str) -> Any:
    """取 group_runtime 房间全量状态；不存在返回 None（路由层翻 404）。"""
    return svc._store.get_room(uid, room_id)  # noqa: SLF001 —— 服务模块共享存储单例


def _member_entry(cid: str, request: Request) -> dict[str, str]:
    """成员投影：角色 id / 名字 / 头像；卡缺失时回落 id 与默认头像。"""
    name, avatar = cid, ""
    try:
        card = deps.character_card(cid)
        name = str(card.get("name") or cid)
        avatar = str(card.get("avatar_url") or card.get("avatar") or "")
    except Exception:  # noqa: BLE001 —— 卡片缺失不拖垮群资料
        pass
    return {
        "character_id": cid,
        "name": name,
        "avatar": assets.avatar_url(request, cid, avatar),
    }


def _project_detail(state: Any, request: Request) -> dict[str, Any]:
    """群资料投影（GroupInfo，DTO §2.4）。"""
    members = [_member_entry(cid, request) for cid in state.members]
    return {
        "id": state.room_id,
        "name": state.name,
        "members": members,
        "owner": str(state.user_id),
        "created_at": int(state.created_at),
        "member_count": len(state.members),
    }


def _error_event(exc: BaseException) -> dict[str, Any]:
    """把流内异常投影成 App 端已实现解析的 error 事件。"""
    if isinstance(exc, AppError):
        return {
            "type": "error",
            "error_code": exc.code,
            "detail": exc.detail,
            "retryable": bool(exc.retryable),
        }
    logger.warning("群聊流出现未预期异常: %s", exc)
    return {
        "type": "error",
        "error_code": ERR_INTERNAL,
        "detail": "刚才没接上，再试一次。",
        "retryable": False,
    }


def _sse_data(payload: dict[str, Any]) -> str:
    """事件字典原样序列化成一条 SSE ``data:`` 帧，字段不做任何增删改。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _extract_message_id(events: list[dict[str, Any]]) -> str:
    """从已落事件里取持久化消息 id：优先 ack.event_id，其次末条 speech_end.event_id。"""
    for ev in events:
        if ev.get("type") == "ack":
            return str(ev.get("event_id") or "")
    for ev in reversed(events):
        if ev.get("type") == "speech_end":
            return str(ev.get("event_id") or "")
    return ""


async def _run_stream(
    factory: Callable[[], AsyncIterator[dict[str, Any]]],
) -> AsyncIterator[str]:
    """消费 group_runtime 异步生成器：事件原样转 SSE。

    - 正常结束：生成器自行产出 ``done``，本层补一帧 ``[DONE]`` 收尾；
    - 异常：收束为一条 ``error`` 事件再发 ``[DONE]``；
    - 客户端取消：``CancelledError`` 向上抛，``finally`` 里 ``aclose`` 生成器。
    """
    generator: AsyncIterator[dict[str, Any]] | None = None
    try:
        generator = factory()
        async for ev in generator:
            yield _sse_data(ev)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 流内任何异常都不允许直接断连无声失败
        yield _sse_data(_error_event(exc))
        yield "data: [DONE]\n\n"
        return
    finally:
        if generator is not None:
            with contextlib.suppress(Exception):
                await generator.aclose()
    yield "data: [DONE]\n\n"


# ── 端点 ──────────────────────────────────────────────


@router.get("/groups")
async def list_groups(
    user: User = Depends(deps.current_user),
) -> dict[str, list[dict[str, Any]]]:
    """群列表：优先 group_runtime 权威索引；读异常时回退 BFF 本地建群索引。"""
    uid = int(user.id)
    try:
        await seeds.ensure_seed_groups(uid)
    except Exception as exc:  # noqa: BLE001 —— 种子补齐失败不拖垮冷启动，回退既有索引
        logger.warning("种子群 ensure 失败: %s", exc)
    svc = deps.group_service()
    try:
        rooms = await asyncio.to_thread(svc.list_rooms, uid)
    except Exception:  # noqa: BLE001 —— 群域读异常不拖垮冷启动，回退本地索引
        rooms = await asyncio.to_thread(store.list_groups, uid)
    unread = await asyncio.to_thread(store.unread_map, uid)
    groups: list[dict[str, Any]] = []
    for room in rooms:
        room_id = str(room.get("room_id") or "")
        room_unread = int(unread.get(_group_key(room_id), 0) or 0)
        groups.append(_group_summary(room, room_unread))
    return {"groups": groups}


@router.get("/groups/{room_id}")
async def group_detail(
    room_id: str,
    request: Request,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """群资料：群名 / 成员 / 群主 / 人数 / 创建时间；房间不属于该用户一律 404。"""
    svc = deps.group_service()
    uid = int(user.id)
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    if state is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return _project_detail(state, request)


@router.get("/groups/{room_id}/members")
async def group_members(
    room_id: str,
    request: Request,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """成员列表（与群资料解耦）；房间不属于该用户一律 404。"""
    svc = deps.group_service()
    uid = int(user.id)
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    if state is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    members = [_member_entry(cid, request) for cid in state.members]
    return {"members": members, "member_count": len(members)}


@router.patch("/groups/{room_id}")
async def rename_group(
    room_id: str,
    body: GroupRenameBody,
    request: Request,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """改群名：真实写回 group_runtime 房间并同步 BFF 本地索引；越权 / 不存在 404。"""
    svc = deps.group_service()
    uid = int(user.id)
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    if state is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    state.name = body.name.strip()
    await asyncio.to_thread(svc._store.upsert_room, state)  # noqa: SLF001
    await asyncio.to_thread(store.put_group, uid, room_id, state.name, list(state.members))
    return _project_detail(state, request)


@router.delete("/groups/{room_id}/members/me")
async def leave_group(
    room_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """退群：移出该用户名下房间及其事件 / 参与者行，清本地索引；之后拉群消息 404。"""
    svc = deps.group_service()
    uid = int(user.id)
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    if state is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    def _delete_runtime_room_rows() -> None:
        conn = svc._store._connect()  # noqa: SLF001
        try:
            conn.execute(
                "DELETE FROM participant WHERE user_id=? AND room_id=?", (uid, room_id)
            )
            conn.execute(
                "DELETE FROM event WHERE user_id=? AND room_id=?", (uid, room_id)
            )
            conn.execute(
                "DELETE FROM room WHERE user_id=? AND room_id=?", (uid, room_id)
            )
            conn.commit()
        finally:
            conn.close()

    def _delete_bff_group_index() -> None:
        with store.connect() as bff:
            bff.execute(
                "DELETE FROM app_group_meta WHERE user_id=? AND room_id=?", (uid, room_id)
            )

    await asyncio.to_thread(_delete_runtime_room_rows)
    await asyncio.to_thread(_delete_bff_group_index)
    return {"left": True}


@router.post("/groups")
async def create_group(
    body: GroupCreateBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """建房：2–6 个可见角色；成员非法 422，角色不可见 404。成功后写本地索引。"""
    uid = int(user.id)
    members = list(body.member_ids)
    if not (2 <= len(members) <= 6):
        raise deps.app_error(ERR_INPUT, "成员数量需在 2–6 之间", retryable=False)
    visible = set(deps.visible_character_ids(user))
    for cid in members:
        if cid not in visible:
            raise deps.app_error(ERR_CHARACTER, retryable=False)

    svc = deps.group_service()
    room = await svc.create_room(uid, body.name, members)

    room_id = str(room.get("room_id") or "")
    name = str(room.get("name") or body.name)
    room_members = list(room.get("member_ids") or members)
    await asyncio.to_thread(store.put_group, uid, room_id, name, room_members)
    return _group_summary(room)


@router.get("/groups/{room_id}/transcript")
async def group_transcript(
    room_id: str,
    before_id: str = Query("", max_length=128, description="只返回早于该事件 id 的历史"),
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """群历史：按时间倒序分页，返回 ``events`` 与 ``next_before_id``（无更多为 null）。"""
    svc = deps.group_service()
    uid = int(user.id)
    await asyncio.to_thread(_ensure_room, svc, uid, room_id)

    events = await asyncio.to_thread(svc.transcript, uid, room_id, before_id, limit)
    next_before_id: str | None = None
    if events and len(events) == limit:
        next_before_id = str(events[-1].get("id") or "") or None
    return {"events": events, "next_before_id": next_before_id}


# ── 记录导出 ──────────────────────────────────────────────

# 导出一次性拉取的事件上限（与单聊导出「取全部本人历史」口径对齐）。
_EXPORT_LIMIT = 1000


def _group_export_role(sender_id: str) -> str:
    """发言人角色：user / character / system / unknown。"""
    if sender_id == "system":
        return "system"
    if sender_id.startswith("user:"):
        return "user"
    if sender_id.startswith("character:"):
        return "character"
    return "unknown"


def _group_export_speaker(ev: dict[str, Any]) -> str:
    """发言人展示名：本人=我，角色=卡片名（卡缺失回落 id），系统=系统。"""
    sender_id = str(ev.get("sender_id") or "")
    if sender_id == "system":
        return "系统"
    if sender_id.startswith("user:"):
        return "我"
    if sender_id.startswith("character:"):
        cid = sender_id.split(":", 1)[1]
        try:
            card = deps.character_card(cid)
            return str(card.get("name") or cid)
        except AppError:
            return cid
    return sender_id or "未知"


def _group_export_row(ev: dict[str, Any]) -> dict[str, Any]:
    sender_id = str(ev.get("sender_id") or "")
    return {
        "message_id": str(ev.get("id") or ""),
        "sender_id": sender_id,
        "role": _group_export_role(sender_id),
        "speaker": _group_export_speaker(ev),
        "text": str(ev.get("text") or ""),
        "ts": int(ev.get("ts") or 0),
    }


def _render_group_markdown(rows: list[dict[str, Any]], room_name: str) -> str:
    if not rows:
        return ""
    lines = [f"# 群聊记录（{room_name}）", ""]
    for row in rows:
        ts = store_v18_chat._format_md_ts(int(row.get("ts") or 0))  # noqa: SLF001
        stamp = f"（{ts}）" if ts else ""
        lines.append(f"**{row['speaker']}**{stamp}：{row['text']}")
    return "\n".join(lines) + "\n"


@router.get("/groups/{room_id}/export")
async def export_group_transcript(
    room_id: str,
    format: str = Query("md", pattern="^(json|md)$"),
    user: User = Depends(deps.current_user),
) -> StreamingResponse:
    """导出群聊记录（md / json）。鉴权与归属校验同 transcript：非成员或不存在 → 404。"""
    svc = deps.group_service()
    uid = int(user.id)
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    if state is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)

    events = await asyncio.to_thread(svc.transcript, uid, room_id, "", _EXPORT_LIMIT)
    rows = [_group_export_row(ev) for ev in events]

    if format == "json":
        payload = json.dumps(rows, ensure_ascii=False, indent=2)
        media_type = "application/json; charset=utf-8"
        filename = f"group-{room_id}.json"
    else:
        payload = _render_group_markdown(rows, str(state.name or room_id))
        media_type = "text/markdown; charset=utf-8"
        filename = f"group-{room_id}.md"

    return StreamingResponse(
        iter([payload]),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/groups/{room_id}/messages/{message_id}/recall")
async def recall_group_message(
    room_id: str,
    message_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """撤回自己发的一条群消息：清正文、留墓碑（recalled_at），不物理删除。

    只认自己发的：别人的消息 / 角色说的话一律 404，不返回 403
    （不泄露「这条存在但不是你的」这个信息）。
    """
    svc = deps.group_service()
    uid = int(user.id)
    await asyncio.to_thread(_ensure_room, svc, uid, room_id)
    try:
        return await asyncio.to_thread(svc.recall, uid, room_id, message_id)
    except ValueError as exc:
        # 不是自己的 / 不存在 / 已撤回过 —— 统一 404，不泄露存在性
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc


@router.post("/groups/{room_id}/messages")
async def post_group_message(
    room_id: str,
    body: GroupMessageBody,
    user: User = Depends(deps.require_consent),
) -> StreamingResponse:
    """发群消息并持续吐出她们自己决定说的话（涌现流，SSE）。

    幂等：同一 ``client_msg_id`` 命中即回放既有 done 快照，不触发 LLM；
    收到 ``done`` 后把消息 id 与整段事件快照存入幂等表。
    """
    svc = deps.group_service()
    uid = int(user.id)
    await asyncio.to_thread(_ensure_room, svc, uid, room_id)

    # @ 解析：只保留群内成员；不存在的 id 剔除并在 ack 响应里标注。
    state = await asyncio.to_thread(_runtime_state, svc, uid, room_id)
    member_ids = list(dict.fromkeys(state.members))
    member_set = set(member_ids)
    ordered_mentions = list(dict.fromkeys(str(m) for m in body.mentions if str(m).strip()))
    valid_mentions = [m for m in ordered_mentions if m in member_set]
    dropped_mentions = [m for m in ordered_mentions if m not in member_set]

    scope = _group_key(room_id)
    client_msg_id = body.client_msg_id

    async def event_gen() -> AsyncIterator[str]:
        events: list[dict[str, Any]] = []
        generator: AsyncIterator[dict[str, Any]] | None = None
        try:
            cached = await asyncio.to_thread(deps.idem_lookup, uid, scope, client_msg_id)
            if cached is not None:
                events = list(cached.get("events") or [])
                for ev in events:
                    yield _sse_data(ev)
                yield "data: [DONE]\n\n"
                return

            generator = svc.stream_from_user(
                uid,
                room_id,
                body.text,
                client_msg_id=client_msg_id,
                mentions=list(valid_mentions),
                reply_to=str(body.reply_to or ""),
            )
            async for ev in generator:
                if ev.get("type") == "ack":
                    ev.setdefault("mentions", list(valid_mentions))
                    ev.setdefault("dropped_mentions", list(dropped_mentions))
                events.append(ev)
                yield _sse_data(ev)
                if ev.get("type") == "done":
                    snapshot = {
                        "message_id": _extract_message_id(events),
                        "events": events,
                    }
                    await asyncio.to_thread(
                        deps.idem_store, uid, scope, client_msg_id, snapshot
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 —— 异常收束为 error 事件再 [DONE]
            yield _sse_data(_error_event(exc))
            yield "data: [DONE]\n\n"
            return
        finally:
            if generator is not None:
                with contextlib.suppress(Exception):
                    await generator.aclose()
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.get("/groups/{room_id}/stream")
async def resume_group_stream(
    room_id: str,
    after_event_id: str = Query("", max_length=128, description="先回放该事件之后的群事件"),
    user: User = Depends(deps.current_user),
) -> StreamingResponse:
    """群重连订阅：带 ``after_event_id`` 先 sync 回放增量，之后每 15s 心跳，最长 10 分钟。"""
    svc = deps.group_service()
    uid = int(user.id)
    await asyncio.to_thread(_ensure_room, svc, uid, room_id)

    async def event_gen() -> AsyncIterator[str]:
        deadline = time.monotonic() + _STREAM_MAX_SECONDS
        try:
            events = await asyncio.to_thread(svc.transcript, uid, room_id, "", _SYNC_LIMIT)
            if after_event_id:
                anchor = next(
                    (i for i, ev in enumerate(events) if ev.get("id") == after_event_id),
                    -1,
                )
                if anchor >= 0:
                    events = events[anchor + 1:]
            if events:
                yield _sse_data({"type": "sync", "events": events})

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(_HEARTBEAT_SECONDS, remaining))
                if time.monotonic() >= deadline:
                    break
                yield ": ping\n\n"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 —— 订阅异常收束为 error 事件再 [DONE]
            yield _sse_data(_error_event(exc))
            yield "data: [DONE]\n\n"
            return
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.post("/groups/{room_id}/simulate")
async def simulate_group(
    room_id: str,
    body: SimulateBody,
    user: User = Depends(deps.require_consent),
) -> StreamingResponse:
    """无人说话时让她们自己聊几句；不做幂等，直接调 group_runtime.simulate。"""
    svc = deps.group_service()
    uid = int(user.id)
    await asyncio.to_thread(_ensure_room, svc, uid, room_id)

    def _factory() -> AsyncIterator[dict[str, Any]]:
        return svc.simulate(
            uid,
            room_id,
            rounds=body.rounds,
            seed_text=body.seed_text,
        )

    return StreamingResponse(
        _run_stream(_factory),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
