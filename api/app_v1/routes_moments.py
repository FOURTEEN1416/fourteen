"""朋友圈：动态流 / 发布 / 点赞 / 评论（DTO §2.2，P0-4）。

1.2.0 的三层问题在这里一起收口：
* 数据层 —— 种子主键冲突（见 `store_v17`，已修）；
* 接口层 —— `GET /moments` 失败直接抛 500 且不可识别；现在把异常翻译成
  带 `error_code` 的 App 信封，前端能显示「她的日常暂时没加载出来 + 重试」；
* 产品层 —— 原来只有「她发的 4 条只读」，现在补：动态流分页、发文字、
  发无脸配图（只允许生活场景 key）、点赞、评论、AI 回复评论。

配图只走「无脸」策略：`image_key` 白名单里不允许任何真人脸 key，
默认 UI 里朋友圈封面/配图也不使用真人照片。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import assets, deps, store_v17
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT
from api.database import User, get_db

logger = logging.getLogger("api.app_v1.routes_moments")

router = APIRouter(tags=["app-v1"])

_MAX_LIMIT = 50
_DEFAULT_LIMIT = 20

# 允许出现在朋友圈的配图：只有无脸生活场景（不发真人脸）
_ALLOWED_IMAGE_KEYS = {"life-tomato", "life-desk", "life-dusk", ""}


class LikeBody(BaseModel):
    on: bool


class CommentIn(BaseModel):
    text: str
    reply_to: str = ""


# 点赞名单的兜底名字池：种子点赞数（1–5）没有逐条账号记录，按这个池子补足，
# 让「♡ 木木测试，阿岚，小满」这种微信朋友圈式名单有内容可显示。
_FALLBACK_LIKERS = ("阿岚", "小满", "林挽夏", "陈叔", "巷口阿姨")


def _display_name(user: User) -> str:
    return str(getattr(user, "display_name", "") or getattr(user, "username", "") or "我").strip() or "我"


def _visible_cards(user: User) -> dict[str, dict[str, Any]]:
    """一次性解析可见角色卡（cid → card），动态流内逐条复用，避免重复读卡。"""
    cards: dict[str, dict[str, Any]] = {}
    try:
        for cid in deps.visible_character_ids(user):
            try:
                cards[cid] = deps.character_card(cid)
            except Exception:  # noqa: BLE001 —— 坏卡跳过
                continue
    except Exception:  # noqa: BLE001 —— 角色目录不可用时不挡朋友圈
        pass
    return cards


def _liker_pool(cards: dict[str, dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for card in cards.values():
        name = str(card.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    for name in _FALLBACK_LIKERS:
        if name not in names:
            names.append(name)
    return names


def _attach_likers(
    user: User, items: list[dict[str, Any]], cards: dict[str, dict[str, Any]]
) -> None:
    """按点赞数补出点赞人名单（自己点过赞排第一），供微信式「♡ A，B，C」展示。"""
    me = _display_name(user)
    pool = _liker_pool(cards)
    for item in items:
        likes = max(0, int(item.get("likes") or 0))
        names: list[str] = []
        if item.get("liked") and likes > 0:
            names.append(me)
        author = ""
        if item.get("author_kind") != "user":
            card = cards.get(str(item.get("character_id") or ""))
            if card is not None:
                author = str(card.get("name") or "").strip()
        for name in pool:
            if len(names) >= likes:
                break
            if name in names or name == author:
                continue
            names.append(name)
        if len(names) < likes:
            names.append(f"等 {likes - len(names) + 1} 位朋友")
        item["likers"] = names[:likes] if likes else []


@router.get("/moments")
async def moments(
    request: Request,
    cid: str = Query("", description="角色 id；留空=跨角色聚合"),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    before_ts: int = Query(0, ge=0),
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """朋友圈动态流（倒序 + 游标分页）；首次查看幂等播种。"""
    user_id = int(user.id)
    character_id = str(cid or "").strip()
    if character_id:
        # 角色不可见 → 404 信封，不静默空列表
        deps.character_card(character_id)
    try:
        await store_v17.ensure_tables(db.bind)
        await store_v17.seed_moments(db, user_id, character_id or "default")
        items = await store_v17.list_moments(db, user_id, character_id, limit, before_ts)
    except Exception as exc:  # noqa: BLE001 —— 必须可识别，不能 500 一股脑吞掉
        logger.exception("朋友圈读取失败 user=%s cid=%s", user_id, character_id)
        raise deps.app_error(
            ERR_INPUT, "她的日常暂时没加载出来", retryable=True, retry_after_sec=3
        ) from exc
    for item in items:
        item["image_url"] = assets.media_url(request, item.get("character_id") or "", item.get("image_key"))
    _attach_likers(user, items, _visible_cards(user))
    next_before_ts = int(items[-1]["ts"]) if len(items) >= limit else None
    return {"items": items, "next_before_ts": next_before_ts}


@router.post("/moments")
async def create_moment(
    request: Request,
    body: dict[str, Any],
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """发一条动态（文字 + 可选无脸配图）。"""
    user_id = int(user.id)
    text = str(body.get("text") or "").strip()
    if not text:
        raise deps.app_error(ERR_INPUT, "写点什么再发", retryable=False)
    image_key = str(body.get("image_key") or "").strip()
    if image_key not in _ALLOWED_IMAGE_KEYS:
        raise deps.app_error(ERR_INPUT, "这张图不能发", retryable=False)
    character_id = str(body.get("character_id") or "").strip() or deps.active_character_id()
    await store_v17.ensure_tables(db.bind)
    item = await store_v17.create_moment(
        db,
        user_id,
        character_id,
        text,
        image_key or None,
        str(body.get("place") or ""),
        str(body.get("mood") or ""),
    )
    item["image_url"] = assets.media_url(request, character_id, item.get("image_key"))
    _attach_likers(user, [item], _visible_cards(user))
    return item


@router.delete("/moments/{moment_id}")
async def delete_moment(
    moment_id: str,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """删自己发的动态。"""
    await store_v17.ensure_tables(db.bind)
    ok = await store_v17.delete_moment(db, int(user.id), moment_id)
    if not ok:
        raise deps.app_error(ERR_INPUT, "这条删不掉", retryable=False)
    return {"deleted": True, "moment_id": moment_id}


@router.post("/moments/{moment_id}/like")
async def like_moment(
    moment_id: str,
    body: LikeBody,
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """点赞 / 取消点赞；返回最新点赞数与当前是否已赞。"""
    await store_v17.ensure_tables(db.bind)
    result = await store_v17.like_moment(db, int(user.id), moment_id, body.on)
    if result is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return result


@router.get("/moments/{moment_id}/comments")
async def list_comments(
    moment_id: str,
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """一条动态下的评论（按时间正序）。"""
    await store_v17.ensure_tables(db.bind)
    items = await store_v17.list_comments(db, int(user.id), moment_id, limit)
    return {"items": items}


@router.post("/moments/{moment_id}/comments")
async def add_comment(
    moment_id: str,
    body: CommentIn,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """发一条评论；`reply_to` 指向同一条动态下的另一条评论。"""
    text = str(body.text or "").strip()
    if not text:
        raise deps.app_error(ERR_INPUT, "说点什么再发", retryable=False)
    await store_v17.ensure_tables(db.bind)
    item = await store_v17.add_comment(
        db,
        int(user.id),
        moment_id,
        text,
        author_kind="user",
        author_name=_display_name(user),
        reply_to=body.reply_to,
    )
    if item is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return item


@router.post("/moments/{moment_id}/reply")
async def ai_reply(
    moment_id: str,
    body: CommentIn,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """让她回一条评论（不是模板话术：带角色人设与这条动态的上下文）。

    走同一个编排器，但用一个**独立**的 session，避免把朋友圈的互动写进单聊历史。
    """
    user_id = int(user.id)
    await store_v17.ensure_tables(db.bind)
    moment = await store_v17.get_moment(db, user_id, moment_id)
    if moment is None:
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    cid = str(moment.get("character_id") or "") or deps.active_character_id()
    card = deps.character_card(cid)
    name = str(card.get("name") or cid)

    comment_text = str(body.text or "").strip()
    if comment_text:
        await store_v17.add_comment(
            db, user_id, moment_id, comment_text, author_kind="user", author_name=_display_name(user)
        )

    orch = deps.orchestrator()
    deps.llm_of(orch)
    from api.app_v1 import style, threads

    session_id = await asyncio.to_thread(threads.get_or_create, user_id, "moment", moment_id)
    prompt = (
        f"（你在朋友圈发了这条：{moment.get('text')}）\n"
        f"（有人评论：{comment_text or '（只点了赞）'}）\n"
        "用你平时说话的方式回一句评论，短、口语、不要解释，不要带标点。"
    )
    result = await orch.process_message(
        prompt,
        session_id=session_id,
        message_type="text",
        character_id=cid,
        user_id=user_id,
        user_llm_config=getattr(user, "llm_config", None),
    )
    cfg = style.style_of(await asyncio.to_thread(threads.get_style, user_id, cid))
    bubbles = style.plan_bubbles(str(result.get("reply") or ""), style=cfg, multi=True)
    reply_text = " ".join(bubbles) if bubbles else "嗯"
    item = await store_v17.add_comment(
        db,
        user_id,
        moment_id,
        reply_text,
        author_kind="character",
        author_name=name,
        reply_to=body.reply_to or "",
    )
    return {"comment": item, "bubbles": bubbles}
