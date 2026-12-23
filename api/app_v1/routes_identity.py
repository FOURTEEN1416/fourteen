"""身份：health / bootstrap / devices / me

契约见 docs/app/contracts/02-app-v1-rest.md。本文件由该域 owner 实现，
路由前缀在 api/app_v1/router.py 统一加 /api/app/v1，此处不要再写前缀。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import VERSION, deps, seeds, store
from api.app_v1.contracts import (
    ERR_INPUT,
    ConsentBody,
    DeviceRegisterRequest,
    SettingsBody,
)
from api.consent import CURRENT_AGREEMENT_VERSION, consent_state_of, record_consent
from api.database import User, get_db
from utils.local_time import now_local, parse_storage_ts
from utils.session_key import owner_of

router = APIRouter(tags=["app-v1"])
logger = logging.getLogger("api.app_v1.routes_identity")


# ── 投影小工具（只读，不触碰内核写路径）────────────────────────────


def _unread_of(unread: dict[str, int], thread_id: str) -> int:
    return int(unread.get(thread_id, 0) or 0)


# ── 文案投影：角色卡字段可能是实现说明，统一落成产品语言 ──────────────

# 命中即视为实现说明、不可外显的内部词汇。
_INTERNAL_TOKENS: tuple[str, ...] = (
    "内置",
    "默认",
    "配置",
    "字段",
    "Web",
    "API",
    "不激活",
    "角色卡",
)

# 各角色兜底一句话；未单列的角色共用默认兜底。
_TAGLINE_FALLBACKS: dict[str, str] = {
    "default": "话不多，但记得你说过的每件小事",
}
_TAGLINE_DEFAULT_FALLBACK = "话不多，但记得你说过的每件小事"
_RELATIONSHIP_EMPTY = "刚认识"


def _tagline_is_internal(text: str) -> bool:
    """判断一段文案是不是实现说明（命中内部词汇或为空即不可外显）。"""
    candidate = (text or "").strip()
    if not candidate:
        return True
    return any(token in candidate for token in _INTERNAL_TOKENS)


def _resolve_tagline(card: dict[str, Any], character_id: str) -> str:
    """tagline 优先取卡片自我介绍；像实现说明时回落到产品兜底。"""
    raw = card.get("tagline") or card.get("description")
    raw = str(raw or "").strip()
    if not _tagline_is_internal(raw):
        return raw
    return _TAGLINE_FALLBACKS.get(character_id) or _TAGLINE_DEFAULT_FALLBACK


def _resolve_relationship(card: dict[str, Any]) -> str:
    """关系为空时给产品词，不外露空串。"""
    rel = str(card.get("relationship") or card.get("relation") or "").strip()
    return rel or _RELATIONSHIP_EMPTY


def _resolve_chapter(card: dict[str, Any]) -> str:
    """章节名只取产品字段；缺失回空串，绝不回 chapter_id 这类标识。"""
    chapter = str(card.get("chapter") or card.get("chapter_title") or "").strip()
    return chapter


def _character_summary(
    card: dict[str, Any],
    character_id: str,
    active_id: str,
    unread: dict[str, int],
    last: dict[str, Any] | None,
    chat_ready: bool = False,
) -> dict[str, Any]:
    """角色库条目（CharacterSummary，DTO §2.2）。

    ``chat_ready/activated`` 与 ``/characters`` 同口径：该用户是否已有这个角色的
    可聊会话（``app_thread`` direct 绑定）。bootstrap 启动时也会补齐会话绑定，
    因此冷启动返回的列表必须和随后调用 ``/characters`` 的结果一致，不能缺字段。
    """
    name = str(card.get("name") or character_id)
    avatar = str(card.get("avatar_url") or card.get("avatar") or "")
    return {
        "id": character_id,
        "name": name,
        "avatar_url": avatar,
        "relationship": _resolve_relationship(card),
        "tagline": _resolve_tagline(card, character_id),
        "chapter": _resolve_chapter(card),
        "active": character_id == active_id,
        "current_character_id": active_id,
        "chat_ready": chat_ready,
        "activated": chat_ready,
        "unread": _unread_of(unread, f"chat:{character_id}"),
        "last_message": last,
    }


def _conversation_summary(
    card: dict[str, Any],
    character_id: str,
    unread: dict[str, int],
    last: dict[str, Any] | None,
) -> dict[str, Any]:
    """单聊会话条目（ConversationSummary，DTO §2.3）。"""
    return {
        "thread_id": f"chat:{character_id}",
        "kind": "direct",
        "character_id": character_id,
        "title": str(card.get("name") or character_id),
        "avatar_url": str(card.get("avatar_url") or card.get("avatar") or ""),
        "unread": _unread_of(unread, f"chat:{character_id}"),
        "pinned": False,
        "last_message": last,
        "typing": False,
    }


def _group_summary(group: dict[str, Any], unread: dict[str, int]) -> dict[str, Any]:
    """群会话条目（GroupSummary，DTO §2.4）。"""
    room_id = str(group.get("room_id") or "")
    members = list(group.get("member_ids") or [])
    name = str(group.get("name") or "").strip() or "几个人的群"
    return {
        "room_id": room_id,
        "name": name,
        "member_ids": members,
        "member_count": int(group.get("member_count") or len(members)),
        "last_event_ts": int(group.get("created_at") or 0),
        "unread": _unread_of(unread, f"group:{room_id}"),
        "avatar_stack": list(members),
        "created_at": int(group.get("created_at") or 0),
    }


def _last_message_row(row: Any, card: dict[str, Any]) -> dict[str, Any]:
    """chat_history 行 → 会话列表最后一条摘要（不泄露对方的私有字段）。"""
    role = str(row["role"] or "")
    sender = "我" if role == "user" else str(card.get("name") or "")
    parsed = parse_storage_ts(row["created_at"])
    ts = int(parsed.replace(tzinfo=timezone.utc).timestamp()) if parsed else 0
    return {"text": str(row["content"] or ""), "ts": ts, "sender": sender}


def _last_messages_sync(
    user_id: int,
    character_ids: list[str],
    cards: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """批量取每个角色最近一条属于当前用户的 chat_history（列表预览用）。

    与 routes_chat 的游标查询同源同表、同 owner 判定；任何异常都降级为空，
    绝不让「最后一条消息」拖垮冷启动。
    """
    try:
        orch = deps.orchestrator()
        memory = getattr(orch, "_memory", None) or orch.components.get("memory")
        sm = getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)
    except Exception:  # noqa: BLE001 —— 编排器/记忆未就绪
        return {}
    if sm is None:
        return {}

    out: dict[str, dict[str, Any]] = {}
    try:
        with sm.get_connection() as conn:
            for cid in character_ids:
                rows = conn.execute(
                    "SELECT role,content,created_at,session_id FROM chat_history "
                    "WHERE character_id=? AND session_id LIKE ? ORDER BY id DESC LIMIT 1",
                    (cid, f"{int(user_id)}:%"),
                ).fetchall()
                for row in rows:
                    if owner_of(str(row["session_id"] or "")) != user_id:
                        continue
                    out[cid] = _last_message_row(row, cards.get(cid) or {})
                    break
    except Exception:  # noqa: BLE001 —— 旧库缺表/句柄失效
        return {}
    return out


def _bind_threads_sync(
    user_id: int,
    cards: dict[str, dict[str, Any]],
    group_rows: list[dict[str, Any]],
) -> tuple[set[str], list[dict[str, Any]]]:
    """同步辅助：一次性在后台线程完成单聊 / 群聊会话幂等绑定，减少 N 次线程切换。

    只做幂等绑定与回读，返回成功绑定的角色集合与会话列表；单条失败不拖垮冷启动。
    """
    from api.app_v1 import threads as _threads

    ready: set[str] = set()
    thread_sessions: list[dict[str, Any]] = []
    for cid in list(cards):
        try:
            session_id = _threads.get_or_create(user_id, "direct", cid)
            ready.add(cid)
            thread_sessions.append(
                {
                    "thread_id": f"chat:{cid}",
                    "kind": "direct",
                    "target": cid,
                    "character_id": cid,
                    "room_id": None,
                    "session_id": session_id,
                }
            )
        except Exception:  # noqa: BLE001 —— 单个会话建失败不影响角色列表
            logger.warning("角色会话预绑定失败 cid=%s", cid, exc_info=True)
    for g in group_rows:
        room_id = str(g.get("room_id") or "")
        if not room_id:
            continue
        try:
            session_id = _threads.get_or_create(user_id, "group", room_id)
            thread_sessions.append(
                {
                    "thread_id": f"group:{room_id}",
                    "kind": "group",
                    "target": room_id,
                    "character_id": None,
                    "room_id": room_id,
                    "session_id": session_id,
                }
            )
        except Exception:  # noqa: BLE001
            continue
    return ready, thread_sessions


def _world_entry(state: Any) -> dict[str, Any]:
    """把 CharacterState 投影成 bootstrap 里的一行世界快照。"""
    if hasattr(state, "as_dict"):
        data = state.as_dict()
    elif isinstance(state, dict):
        data = state
    else:
        data = {
            "character_id": getattr(state, "character_id", ""),
            "loc": getattr(state, "loc", ""),
            "act": getattr(state, "act", ""),
            "mood": getattr(state, "mood", 0),
            "energy": getattr(state, "energy", 0),
        }
    return {
        "character_id": str(data.get("character_id") or ""),
        "place": str(data.get("loc") or data.get("place") or ""),
        "action": str(data.get("act") or data.get("action") or ""),
        "mood": int(data.get("mood") or 0),
        "energy": int(data.get("energy") or 0),
    }


async def _world_snapshot(user_id: int, character_ids: list[str]) -> dict[str, Any] | None:
    """世界快照；服务不可用或单角色读失败时降级，绝不 500。"""
    try:
        svc = deps.world_service()
    except Exception:  # noqa: BLE001 —— 世界域未就绪/离线 → 整块 null
        return None

    def _read(cid: str) -> Any:
        return svc.state_of(user_id, cid)

    results = await asyncio.gather(
        *(asyncio.to_thread(_read, cid) for cid in character_ids),
        return_exceptions=True,
    )
    entries: list[dict[str, Any]] = []
    for result in results:
        if isinstance(result, BaseException):
            continue
        entries.append(_world_entry(result))
    return {"day": now_local().date().isoformat(), "characters": entries}


def _features() -> dict[str, Any]:
    """能力开关：只认真实探针，不拿「模块 import 成功」当能力可用（A07/J08）。

    * `group` —— 群聊服务真能取到实例；
    * `voice` —— TTS 管理器真装配了；
    * `moments` —— 朋友圈库真能建表；
    * `modules` —— 能力模块表真能读；
    * 探针失败一律 false，前端据此隐藏入口而不是点进去报错。
    """
    group_available = False
    try:
        import group_runtime.service  # noqa: F401
        from group_runtime import service as _gs

        group_available = hasattr(_gs, "create_room") or hasattr(_gs, "list_rooms")
    except Exception:  # noqa: BLE001
        group_available = False

    voice_available = deps.get_tts_manager_soft() is not None

    moments_available = False
    try:
        from api.app_v1 import store_v17

        store_v17._ensure()  # noqa: SLF001 —— 探针：建表成功才算可用
        moments_available = True
    except Exception:  # noqa: BLE001
        moments_available = False

    modules_available = False
    try:
        from api.app_v1 import routes_modules  # noqa: F401

        modules_available = bool(getattr(routes_modules, "router", None))
    except Exception:  # noqa: BLE001
        modules_available = False

    push_configured = bool(os.environ.get("EXPO_ACCESS_TOKEN", "").strip())
    return {
        "voice": voice_available,
        "group": group_available,
        "push": push_configured,
        "calls": True,
        "webrtc": False,
        "moments": moments_available,
        "modules": modules_available,
        "create_character": True,
    }


# ── 端点 ──────────────────────────────────────────────


@router.get("/health")
async def health() -> dict[str, Any]:
    """探活（无认证）。"""
    return {"ok": True, "version": VERSION, "server_time": int(time.time())}


@router.get("/bootstrap")
async def bootstrap(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """冷启动一次拉齐：身份 + 角色 + 会话 + 群 + 世界 + 能力 + 未读。

    未同意协议时仍返回 200，只置 ``needs_consent=True``，不把用户踢出。
    """
    user_id = int(user.id)
    server_time = int(time.time())

    # 协议状态：读取失败不阻塞冷启动，按已同意对待（由后续写操作再拦）。
    try:
        consent_state = await consent_state_of(db, user_id)
        needs_consent = consent_state != "granted"
    except Exception:  # noqa: BLE001
        needs_consent = False

    active_id = deps.active_character_id()
    try:
        from api.routers.character_routes import _personal_active_character_id

        personal_active = await _personal_active_character_id(db, user_id)
        if personal_active:
            active_id = str(personal_active)
    except Exception:  # noqa: BLE001 —— 个人选择读取失败时回落到全局默认
        pass
    character_ids = deps.visible_character_ids(user)
    if active_id not in character_ids:
        active_id = character_ids[0] if character_ids else "default"
    try:
        await seeds.ensure_seed_groups(user_id)
    except Exception as exc:  # noqa: BLE001 —— 种子补齐失败不拖垮冷启动
        logger.warning("种子群 ensure 失败 (bootstrap): %s", exc)
    unread = await asyncio.to_thread(store.unread_map, user_id)

    cards: dict[str, dict[str, Any]] = {}
    for cid in character_ids:
        try:
            cards[cid] = deps.character_card(cid)
        except Exception:  # noqa: BLE001 —— 卡文件损坏/丢失则跳过，不崩列表
            continue

    last_by_character = await asyncio.to_thread(
        _last_messages_sync, user_id, list(cards), cards
    )

    group_rows = await asyncio.to_thread(store.list_groups, user_id)
    groups = [_group_summary(g, unread) for g in group_rows]
    world = await _world_snapshot(user_id, character_ids)

    # 与 /characters 同口径：本用户能为这些角色建立可聊会话，activated/chat_ready 即 True。
    # 单聊 / 群聊的幂等绑定合并到一个同步辅助函数，一次 to_thread 完成，避免 N 次线程切换。
    ready_cids, thread_sessions = await asyncio.to_thread(
        _bind_threads_sync, user_id, cards, group_rows
    )

    characters: list[dict[str, Any]] = []
    conversations: list[dict[str, Any]] = []
    for cid, card in cards.items():
        last = last_by_character.get(cid)
        characters.append(
            _character_summary(
                card, cid, active_id, unread, last, chat_ready=cid in ready_cids
            )
        )
        conversations.append(_conversation_summary(card, cid, unread, last))

    # 会话连续性（P0-1/B02）：把每个单聊线程的 session 一起发下去，App 落本地，
    # 发消息时带上，服务端就不再每轮新建会话。
    from api.app_v1 import profile as _profile

    try:
        user_profile = _profile.get(user_id)
        profile_filled = not _profile.is_empty(user_profile)
    except Exception:  # noqa: BLE001
        user_profile = {}
        profile_filled = False

    return {
        "server_time": server_time,
        "user": {
            "id": user_id,
            "username": str(user.username or ""),
            "display_name": str(user.display_name or ""),
            "avatar_url": str(user.avatar_url or ""),
        },
        "needs_consent": needs_consent,
        "agreement_version": CURRENT_AGREEMENT_VERSION,
        "active_character_id": active_id,
        "characters": characters,
        "conversations": conversations,
        "groups": groups,
        "world": world,
        "features": _features(),
        "threads": thread_sessions,
        "profile": user_profile,
        "profile_filled": profile_filled,
        "unread": {"total": int(sum(unread.values())), "by_thread": dict(unread)},
    }


@router.post("/devices")
async def register_device(
    body: DeviceRegisterRequest,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """注册/更新当前设备（含 push token）。"""
    device_count = store.upsert_device(user_id, body.model_dump())
    return {
        "registered": True,
        "server_time": int(time.time()),
        "device_count": device_count,
    }


@router.get("/devices")
async def list_devices(
    request: Request,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """当前账号已注册设备列表（按最近在线倒序）。

    当前设备由可选 `X-Device-Id` 请求头标识；命中本账号设备时回传 `current_device_id`，
    便于 App 区分「这台手机」与其他已登录设备。条目字段保持既有契约不变。
    """
    devices = store.list_devices(user_id)
    candidate = str(request.headers.get("X-Device-Id", "")).strip()
    current_device_id = candidate if candidate in {d["device_id"] for d in devices} else None
    items = [
        {
            "device_id": str(d["device_id"]),
            "platform": str(d["platform"]),
            "last_seen": int(d["last_seen"]),
            "app_version": str(d["app_version"]),
        }
        for d in devices
    ]
    return {"items": items, "current_device_id": current_device_id}


@router.delete("/devices/{device_id}")
async def delete_device(
    device_id: str,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """注销一台设备（登出前调用）。"""
    removed = store.delete_device(user_id, device_id)
    return {"deleted": removed, "server_time": int(time.time())}


@router.get("/me/settings")
async def get_settings(user_id: int = Depends(deps.uid)) -> dict[str, Any]:
    """读取应用级偏好（主题/通知等）。"""
    return store.get_settings(user_id)


@router.put("/me/settings")
async def put_settings(
    body: SettingsBody,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """更新应用级偏好。"""
    from utils.tavern_mode import normalize_mode

    if body.roleplay_mode is not None:
        body.roleplay_mode = normalize_mode(body.roleplay_mode)
    payload = body.model_dump()
    return store.put_settings(user_id, payload)


@router.post("/me/consent")
async def post_consent(
    body: ConsentBody,
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """转记用户协议同意记录（上游 api.consent.record_consent）。"""
    if body.agreement_version != CURRENT_AGREEMENT_VERSION:
        raise deps.app_error(ERR_INPUT, "协议版本不匹配", retryable=False)
    record = await record_consent(db, int(user.id), body.agreement_version)
    return {
        "ok": True,
        "server_time": int(time.time()),
        "agreement_version": record.agreement_version,
    }
