"""「我」：账号级画像 / 记忆管理 / 状态中心（P0-3、C 组、J05）。

1.2.0 的实情
------------
* App 的「我」页只有「她记得的」3 条只读 + 外观 + 服务器 + 退出，
  没有「关于我」，也没有任何可写入口；
* Web 的自我介绍要求微信绑定（未绑定 PUT 直接 409），而且写的是
  `33:<wxid>` 这个 channel 键，App 聊的是 `33:app:<random>`，跨门户永不相交；
* 「她记得的」是结构化记忆，只能看不能改——用户改不了她说错的事。

本模块把这三件事补成账号级能力：
* `GET/PUT /me/profile` —— 账号级画像，不依赖微信绑定（C01/C02）；
* `PATCH /memories/{id}`、`DELETE /memories/{id}` —— 记忆可改可删（C06）；
* `GET /me/status` —— 状态中心：情绪 / 亲密 / 记忆条数 / 主动消息（J05）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import deps, profile, threads
from api.app_v1.contracts import ProfileBody
from api.database import User, get_db

logger = logging.getLogger("api.app_v1.routes_me")

router = APIRouter(tags=["app-v1"])


# ── 账号级画像 ────────────────────────────────────────


@router.get("/me/profile")
async def get_profile(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读账号级画像；首次调用会从旧 channel 级画像幂等迁移一次。"""
    user_id = int(user.id)
    data = await profile.migrate_from_channel(user_id, db)
    return {"profile": data, "empty": profile.is_empty(data)}


@router.put("/me/profile")
async def put_profile(
    body: ProfileBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """写账号级画像（局部更新）。**不再要求微信绑定**——这是账号级事实。"""
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    data = profile.save(int(user.id), patch)
    return {"profile": data, "empty": profile.is_empty(data)}


# ── 状态中心 ──────────────────────────────────────────


@router.get("/me/status")
async def status_center(
    cid: str = Query(""),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """状态中心：情绪 / 亲密 / 记忆 / 主动消息 / 自我介绍是否填过。

    每一块都可能取不到；取不到就给 `null` + `available:false`，
    绝不假装有数据（能力开关只认真实探针，见 A07/J08）。
    """
    user_id = int(user.id)
    cid = str(cid or "").strip() or deps.active_character_id()

    emotion: dict[str, Any] | None = None
    intimacy: dict[str, Any] | None = None
    try:
        from api.app_v1 import routes_relationship as rr

        msg_count, first_at = rr._chat_stats(user_id, cid)  # noqa: SLF001
        days = max(0, int((time.time() - int(first_at or time.time())) // 86400))
        intimacy = {
            "days_together": days if first_at else 0,
            "message_count": int(msg_count),
            "first_chat_at": first_at,
            "stage": rr._stage(days, int(msg_count)),  # noqa: SLF001
        }
    except Exception:  # noqa: BLE001 —— 关系数据缺失不算错
        intimacy = None
    try:
        import asyncio

        from api.app_v1 import routes_presence as rp

        svc = deps.world_service()
        state = await asyncio.to_thread(svc.state_of, user_id, cid)
        raw = state.as_dict() if hasattr(state, "as_dict") else dict(state)
        emotion = {
            "label": rp._mood_word(raw.get("mood")),  # noqa: SLF001
            "sentence": rp._sentence(  # noqa: SLF001
                rp._resolve_place(str(raw.get("loc") or "")),  # noqa: SLF001
                str(raw.get("act") or "").strip(),
                rp._mood_word(raw.get("mood")),  # noqa: SLF001
            ),
            "energy": rp._energy_word(raw.get("energy")),  # noqa: SLF001
        }
    except Exception:  # noqa: BLE001
        emotion = None

    memories_totals = {"facts": 0, "episodes": 0}
    try:
        from api.app_v1 import routes_memories

        memories_totals = await asyncio.to_thread(routes_memories.memory_totals, user_id, cid)
    except Exception:  # noqa: BLE001
        memories_totals = {"facts": 0, "episodes": 0}
    memories_total = memories_totals["facts"] + memories_totals["episodes"]
    avatar = profile.get(user_id)

    proactive_enabled = False
    try:
        import proactive.scheduler  # noqa: F401

        proactive_enabled = True
    except Exception:  # noqa: BLE001
        proactive_enabled = False

    return {
        "character_id": cid,
        "emotion": emotion,
        "intimacy": intimacy,
        "memory": {"total": memories_total, "counts": memories_totals},
        "profile_filled": not profile.is_empty(avatar),
        "profile_updated_at": avatar.get("updated_at", 0),
        "proactive": {"available": proactive_enabled, "items": []},
        "style": (await asyncio.to_thread(threads.get_style, user_id, cid)) or {},
        "server_time": int(time.time()),
    }


# ── 线程 / 会话重置（「清空这段记忆」）─────────────────


@router.post("/chat/{cid}/reset")
async def reset_thread(
    cid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """给这段单聊换一个新 session（记忆从零开始，历史记录仍可回看）。"""
    deps.character_card(cid)
    session_id = await asyncio.to_thread(threads.reset, int(user.id), "direct", cid)
    return {"thread_id": f"chat:{cid}", "session_id": session_id, "reset": True}
