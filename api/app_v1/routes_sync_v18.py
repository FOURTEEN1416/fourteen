"""多端同步 BFF（1.8.0 · P1-11 / wave9 一致性加固）。

把原先只存在客户端的会话偏好（置顶 / 免打扰 / 草稿 / 提醒 / 背景）与角色头像覆盖
上服务端：启动全量拉齐，写入走服务端权威版本号 + 字段级合并。持久化在
`store_v18_sync`，所有读写强制 `user_id` 过滤。路由前缀由 `install_app_v1` 统一加
`/api/app/v1`。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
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
    # 客户端本次编辑前读到的服务端版本号；落后于服务端当前版本时回执 stale=True。
    base_version: int | None = Field(None, ge=0)


class AvatarItem(BaseModel):
    character_id: str = Field(..., min_length=1, max_length=128)
    media_id: str = Field("", max_length=128)
    updated_at: int | None = Field(None, ge=0)
    base_version: int | None = Field(None, ge=0)


class AvatarPutBody(BaseModel):
    # 单条写入；批量写入走 `items`。
    character_id: str | None = Field(None, min_length=1, max_length=128)
    media_id: str | None = Field(None, max_length=128)
    items: list[AvatarItem] | None = None


# ── 会话偏好 ──────────────────────────────────────────


@router.get("/sync/threads")
async def list_thread_prefs(
    since_version: int | None = Query(None, ge=0, description="增量：只拉该版本之后的变化（含墓碑）"),
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """拉齐当前账号的会话偏好；无 `since_version` 为全量（不含墓碑）。"""
    return {"threads": await asyncio.to_thread(store_v18_sync.list_thread_prefs, user_id, since_version)}


@router.put("/sync/threads/{thread_id}")
async def put_thread_prefs(
    thread_id: str,
    body: ThreadPrefsBody,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """字段级合并写入单条会话偏好，返回合并后的最终值与权威版本号。"""
    thread_id = thread_id.strip()
    if not thread_id:
        raise deps.app_error(ERR_INPUT, "会话标识不能为空", retryable=False)
    merged = await asyncio.to_thread(
        store_v18_sync.upsert_thread_pref,
        user_id,
        thread_id,
        pinned=body.pinned,
        muted=body.muted,
        draft=body.draft,
        alert=body.alert,
        background=body.background,
        updated_at=body.updated_at,
        base_version=body.base_version,
    )
    return {"thread": merged}


@router.delete("/sync/threads/{thread_id}")
async def delete_thread_prefs(
    thread_id: str,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """软删除单条会话偏好记录（不删聊天记录）；墓碑随增量拉取下发给各端清缓存。"""
    removed = await asyncio.to_thread(store_v18_sync.delete_thread_pref, user_id, thread_id.strip())
    return {"deleted": removed}


# ── 头像覆盖 ──────────────────────────────────────────


@router.get("/sync/avatars")
async def list_avatars(
    since_version: int | None = Query(None, ge=0, description="增量：只拉该版本之后的变化"),
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """拉齐当前账号的角色头像覆盖。"""
    return {"avatars": await asyncio.to_thread(store_v18_sync.list_avatars, user_id, since_version)}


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

    saved = await asyncio.to_thread(
        store_v18_sync.put_avatars_bulk,
        user_id,
        [item.model_dump() for item in items],
    )
    return {"avatars": saved}
