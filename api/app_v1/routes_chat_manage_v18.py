"""聊天记录管理 BFF（1.8.0 / P0-2）：线程内搜索 / 转发 / 批量 / 收藏 / 导出 / 清空 / 隐藏。

契约对齐 `docs/app/contracts/02-app-v1-rest.md`；路由前缀由
`api/app_v1/router.py` 统一加 `/api/app/v1`，此处不写前缀。

边界纪律：
* 全部读写走 `store_v18_chat` 持久层，强制 `user_id` 与线程归属过滤；
* 转发只落原消息快照（含来源标注），不触发 LLM 回复；
* 清空记录只删 `chat_history` 本人行与隐藏行，不碰记忆事实；
* 本文件只读引用 `routes_chat`，不修改历史读取链路；隐藏过滤的挂载点
  见交付报告 §5。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.app_v1 import deps, store_v18_chat
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    AppError,
)
from api.database import User

logger = logging.getLogger("api.app_v1.routes_chat_manage_v18")

router = APIRouter(tags=["app-v1"])


# ── 请求体 ──────────────────────────────────────────────


class ForwardBody(BaseModel):
    target_kind: str = Field(..., pattern="^(chat|group)$")
    target_id: str = Field(..., min_length=1, max_length=128)


class BatchBody(BaseModel):
    action: str = Field(..., pattern="^(forward|delete|favorite)$")
    ids: list[str] = Field(..., min_length=1, max_length=100)
    target_kind: str | None = Field(None, pattern="^(chat|group)$")
    target_id: str | None = Field(None, max_length=128)


# ── 内部工具 ──────────────────────────────────────────────


def _source_label(user: User, cid: str, source: dict[str, Any]) -> str:
    """转发来源标注：本人消息标「我」，她的消息标角色名。"""
    if str(source.get("role") or "") == "user":
        return "我"
    try:
        card = deps.character_card(cid)
        return str(card.get("name") or cid)
    except AppError:
        return cid


def _forward_one(
    user: User,
    cid: str,
    source: dict[str, Any],
    target_kind: str,
    target_id: str,
) -> dict[str, Any]:
    """把一条已解析消息转发到目标单聊 / 群；目标不存在抛 404。"""
    user_id = int(user.id)
    label = _source_label(user, cid, source)
    if target_kind == "group":
        result = store_v18_chat.forward_to_group(user_id, target_id, source, label)
        if result is None:
            raise AppError(ERR_CHARACTER, "目标群聊不存在", retryable=False)
        return result
    deps.character_card(target_id)
    return store_v18_chat.forward_to_direct(user_id, target_id, source, label)


# ── 1. 线程内搜索 ────────────────────────────────────────


@router.get("/chat/{cid}/messages/search")
async def search_messages(
    cid: str,
    q: str = Query("", max_length=200, description="搜索关键词（中文子串匹配）"),
    limit: int = Query(20, ge=1, le=100),
    cursor: str = Query("", max_length=64),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """单聊线程内正文搜索；按历史行 id 倒序游标分页。"""
    deps.character_card(cid)
    query = q.strip()
    if not query:
        raise AppError(ERR_INPUT, "搜索关键词不能为空", retryable=False)
    return await asyncio.to_thread(store_v18_chat.search_thread, int(user.id), cid, query, limit, cursor)


# ── 2. 单条转发 ──────────────────────────────────────────


@router.post("/chat/{cid}/messages/{mid}/forward")
async def forward_message(
    cid: str,
    mid: str,
    body: ForwardBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """把原消息写进目标线程 / 群，带来源标注；目标不存在 → 404。"""
    user_id = int(user.id)
    deps.character_card(cid)
    source = await asyncio.to_thread(store_v18_chat.resolve_message, user_id, cid, mid)
    if source is None:
        raise AppError(ERR_CHARACTER, "没找到这条消息", retryable=False)
    return await asyncio.to_thread(_forward_one, user, cid, source, body.target_kind, body.target_id)


# ── 3. 批量操作 ──────────────────────────────────────────


@router.post("/chat/{cid}/messages/batch")
async def batch_messages(
    cid: str,
    body: BatchBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """逐条执行 forward / delete / favorite，逐条回执；单条失败不阻断其余。"""
    user_id = int(user.id)
    deps.character_card(cid)

    if body.action == "forward" and (not body.target_kind or not body.target_id):
        raise AppError(ERR_INPUT, "转发需要目标会话", retryable=False)

    results: list[dict[str, Any]] = []
    for mid in body.ids:
        try:
            source = await asyncio.to_thread(store_v18_chat.resolve_message, user_id, cid, mid)
            if source is None:
                raise AppError(ERR_CHARACTER, "没找到这条消息", retryable=False)

            if body.action == "forward":
                result = await asyncio.to_thread(
                    _forward_one,
                    user,
                    cid,
                    source,
                    str(body.target_kind),
                    str(body.target_id),
                )
                results.append(
                    {
                        "id": mid,
                        "ok": True,
                        "message_id": result["message_id"],
                        "session_id": result["session_id"],
                    }
                )
            elif body.action == "delete":
                await asyncio.to_thread(
                    store_v18_chat.hide_message,
                    user_id,
                    str(source["id"]),
                    f"chat:{cid}",
                )
                results.append({"id": mid, "ok": True})
            else:  # favorite
                await asyncio.to_thread(
                    store_v18_chat.add_favorite,
                    user_id,
                    str(source["id"]),
                    cid,
                    str(source["content"] or ""),
                    str(source["role"] or ""),
                    store_v18_chat._ts_epoch(source.get("created_at")),  # noqa: SLF001
                )
                results.append({"id": mid, "ok": True})
        except AppError as exc:
            results.append({"id": mid, "ok": False, "error": exc.detail})

    ok_count = sum(1 for r in results if r["ok"])
    return {
        "results": results,
        "ok_count": ok_count,
        "fail_count": len(results) - ok_count,
    }


# ── 4. 收藏 ──────────────────────────────────────────────


@router.post("/chat/{cid}/messages/{mid}/favorite")
async def favorite_message(
    cid: str,
    mid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """收藏单条消息（快照正文 / 角色 / 时间）。"""
    user_id = int(user.id)
    deps.character_card(cid)
    source = await asyncio.to_thread(store_v18_chat.resolve_message, user_id, cid, mid)
    if source is None:
        raise AppError(ERR_CHARACTER, "没找到这条消息", retryable=False)
    await asyncio.to_thread(
        store_v18_chat.add_favorite,
        user_id,
        str(source["id"]),
        cid,
        str(source["content"] or ""),
        str(source["role"] or ""),
        store_v18_chat._ts_epoch(source.get("created_at")),  # noqa: SLF001
    )
    return {"message_id": str(source["id"]), "favorite": True}


@router.delete("/favorites/{mid}")
async def unfavorite_message(
    mid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """取消收藏；收藏不存在 → 404。"""
    ok = await asyncio.to_thread(store_v18_chat.remove_favorite, int(user.id), mid)
    if not ok:
        raise AppError(ERR_CHARACTER, "收藏不存在", retryable=False)
    return {"message_id": mid, "favorite": False}


@router.get("/favorites")
async def list_favorites(
    cursor: str = Query("", max_length=64),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """收藏列表（跨线程聚合，按收藏时间倒序）。"""
    return await asyncio.to_thread(store_v18_chat.list_favorites, int(user.id), limit, cursor)


# ── 5. 按线程导出 ────────────────────────────────────────


def _render_markdown(rows: list[dict[str, Any]], card_name: str) -> str:
    if not rows:
        return ""
    lines = [f"# 聊天记录（{card_name}）", ""]
    for row in rows:
        who = "我" if str(row["role"]) == "user" else card_name
        ts = store_v18_chat._format_md_ts(int(row.get("ts") or 0))  # noqa: SLF001
        stamp = f"（{ts}）" if ts else ""
        lines.append(f"**{who}**{stamp}：{row['text']}")
    return "\n".join(lines) + "\n"


@router.get("/chat/{cid}/export")
async def export_thread(
    cid: str,
    format: str = Query("md", pattern="^(json|md)$"),
    user: User = Depends(deps.current_user),
) -> StreamingResponse:
    """按线程导出聊天记录；空线程返回空文件，不报错。"""
    card = deps.character_card(cid)
    card_name = str(card.get("name") or cid)
    rows = await asyncio.to_thread(store_v18_chat.list_thread_for_export, int(user.id), cid)

    if format == "json":
        payload = json.dumps(rows, ensure_ascii=False, indent=2)
        media_type = "application/json; charset=utf-8"
        filename = f"chat-{cid}.json"
    else:
        payload = _render_markdown(rows, card_name)
        media_type = "text/markdown; charset=utf-8"
        filename = f"chat-{cid}.md"

    return StreamingResponse(
        iter([payload]),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── 6. 按线程清空记录 ────────────────────────────────────


@router.delete("/chat/{cid}/messages")
async def clear_thread_messages(
    cid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """清空该线程的聊天记录（不含记忆事实）；写一条审计。返回删除条数。"""
    user_id = int(user.id)
    deps.character_card(cid)
    deleted = await asyncio.to_thread(store_v18_chat.clear_thread, user_id, cid)
    await asyncio.to_thread(
        store_v18_chat.record_audit,
        user_id,
        f"chat:{cid}",
        "clear_thread",
        f"deleted={deleted}",
    )
    return {"deleted": deleted}


# ── 7. 删除单条（用户侧隐藏）─────────────────────────────


@router.delete("/chat/{cid}/messages/{mid}")
async def hide_thread_message(
    cid: str,
    mid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """单条隐藏：写隐藏表，不物理删上游历史；历史读取侧由主控挂载过滤。"""
    user_id = int(user.id)
    deps.character_card(cid)
    source = await asyncio.to_thread(store_v18_chat.resolve_message, user_id, cid, mid)
    if source is None:
        raise AppError(ERR_CHARACTER, "没找到这条消息", retryable=False)
    await asyncio.to_thread(
        store_v18_chat.hide_message,
        user_id,
        str(source["id"]),
        f"chat:{cid}",
    )
    return {"hidden": True}
