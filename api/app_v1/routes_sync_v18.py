"""多端同步 BFF（1.8.0 · P1-11）。

把原先只存在客户端的会话偏好（置顶 / 免打扰 / 草稿）与角色头像覆盖上服务端：
启动全量拉齐，写入走 LWW（按 `updated_at` 合并）。持久化在 `store_v18_sync`，
所有读写强制 `user_id` 过滤。路由前缀由 `install_app_v1` 统一加 `/api/app/v1`。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.app_v1 import deps, store_v18_sync
from api.app_v1.contracts import ERR_INPUT

logger = logging.getLogger("api.app_v1.routes_sync_v18")

router = APIRouter(tags=["app-v1"])


# ── 请求体 ────────────────────────────────────────────


class ThreadPrefsBody(BaseModel):
    pinned: bool | None = None
    muted: bool | None = None
    draft: str | None = Field(None, max_length=2000)
    # 线程级「提醒」开关（新消息要不要弹提醒）；不给则保留服务端现值，新建行默认开。
    alert: bool | None = None
    # 聊天背景预设 id（浅色纸感）；空串表示回到默认纸面。
    background: str | None = Field(None, max_length=32)
    # 客户端本地时间戳（秒）；不传则服务端按当前时间记。LWW 以它为准。
    updated_at: int | None = Field(None, ge=0)


class AvatarItem(BaseModel):
    character_id: str = Field(..., min_length=1, max_length=128)
    media_id: str = Field("", max_length=128)
    updated_at: int | None = Field(None, ge=0)


class AvatarPutBody(BaseModel):
    # 单条写入；批量写入走 `items`。
    character_id: str | None = Field(None, min_length=1, max_length=128)
    media_id: str | None = Field(None, max_length=128)
    items: list[AvatarItem] | None = None


# ── 会话偏好 ──────────────────────────────────────────


@router.get("/sync/threads")
async def list_thread_prefs(user_id: int = Depends(deps.uid)) -> dict[str, Any]:
    """全量拉齐当前账号的会话偏好。"""
    return {"threads": store_v18_sync.list_thread_prefs(user_id)}


@router.put("/sync/threads/{thread_id}")
async def put_thread_prefs(
    thread_id: str,
    body: ThreadPrefsBody,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """LWW 合并写入单条会话偏好，返回合并后的最终值。"""
    thread_id = thread_id.strip()
    if not thread_id:
        raise deps.app_error(ERR_INPUT, "会话标识不能为空", retryable=False)
    merged = store_v18_sync.upsert_thread_pref(
        user_id,
        thread_id,
        pinned=body.pinned,
        muted=body.muted,
        draft=body.draft,
        alert=body.alert,
        background=body.background,
        updated_at=body.updated_at,
    )
    return {"thread": merged}


@router.delete("/sync/threads/{thread_id}")
async def delete_thread_prefs(
    thread_id: str,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """删除单条会话偏好记录（不删聊天记录）。"""
    removed = store_v18_sync.delete_thread_pref(user_id, thread_id.strip())
    return {"deleted": removed}


# ── 头像覆盖 ──────────────────────────────────────────


@router.get("/sync/avatars")
async def list_avatars(user_id: int = Depends(deps.uid)) -> dict[str, Any]:
    """全量拉齐当前账号的角色头像覆盖。"""
    return {"avatars": store_v18_sync.list_avatars(user_id)}


@router.put("/sync/avatars")
async def put_avatars(
    body: AvatarPutBody,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """LWW 写入头像覆盖；支持单条（character_id/media_id）或批量（items）。"""
    items: list[AvatarItem]
    if body.items:
        items = body.items
    elif body.character_id:
        items = [AvatarItem(character_id=body.character_id, media_id=body.media_id or "")]
    else:
        raise deps.app_error(ERR_INPUT, "缺少角色标识", retryable=False)

    saved: list[dict[str, Any]] = []
    for item in items:
        saved.append(
            store_v18_sync.put_avatar(
                user_id,
                item.character_id,
                item.media_id,
                item.updated_at,
            )
        )
    return {"avatars": saved}
