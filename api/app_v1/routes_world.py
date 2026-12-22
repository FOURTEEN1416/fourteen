"""世界：now / life / relations / replay / daily / settle

契约见 docs/app/contracts/02-app-v1-rest.md（§2.6–2.10）与 05-world.md §6。
本文件由该域 owner 实现，路由前缀在 api/app_v1/router.py 统一加 /api/app/v1，
此处不要再写前缀。

world 域为同步 sqlite3 实现（见 07-service-api.md §1），所有读/写调用一律经
`asyncio.to_thread` 投递到线程池，避免阻塞事件循环。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.app_v1 import deps, store_v18_storyline
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT
from api.database import User
from utils.local_time import now_local

logger = logging.getLogger("api.app_v1.routes_world")

router = APIRouter(tags=["app-v1"])


class BibleBody(BaseModel):
    title: str | None = Field(None, max_length=200)
    content: str | None = Field(None, max_length=4000)
    keys: list[str] | None = Field(None, max_length=50)
    enabled: bool | None = None
    priority: int | None = Field(None, ge=0)

# ReplayEvent（§2.9）权威字段：投影时只保留这些键，不额外包装。
_REPLAY_EVENT_KEYS: tuple[str, ...] = (
    "id",
    "ts",
    "day",
    "actors",
    "witnesses",
    "loc",
    "action",
    "cause",
    "effect",
    "salience",
    "visibility",
    "source",
)


def _world_service() -> Any:
    """取世界服务单例；模块未就绪时 deps 抛 APP_OFFLINE（503），不在此处静默降级。"""
    return deps.world_service()


def _ensure_visible(user: User, cid: str) -> None:
    """角色不存在或当前用户不可见 → 404 APP_CHARACTER_NOT_FOUND（绝不返回 403）。"""
    if cid not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)


def _not_found_exc(svc: Any) -> tuple[Any, ...]:
    """服务模块自定义的「角色不存在」异常类型；未定义时返回空元组。"""
    cls = getattr(svc, "UnknownCharacter", None)
    return (cls,) if cls is not None else ()


def _serialize_event(event: Any) -> dict[str, Any]:
    """把 WorldEvent 投影成 §2.9 字典；已是字典的事件按字段集裁剪。"""
    raw: dict[str, Any] = event.as_dict() if hasattr(event, "as_dict") else dict(event)
    return {key: raw.get(key) for key in _REPLAY_EVENT_KEYS}


async def _ensure_settled(svc: Any, user_id: int, cid: str, ensure: bool) -> None:
    """`ensure=true` 时先幂等结算离线事件；读路径本身仍只读。

    结算走 `asyncio.to_thread`，不阻塞事件循环；单对结算失败不影响后续读视图。
    """
    if not ensure:
        return
    try:
        await asyncio.to_thread(svc.settle, user_id, cid)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc
    except Exception:  # noqa: BLE001 —— 结算失败不阻断只读视图，投影给默认状态
        logger.warning("世界结算失败，按未结算读取: user=%s cid=%s", user_id, cid)


@router.get("/world/{cid}/now")
async def world_now(
    cid: str,
    ensure: bool = Query(False, description="进入前先幂等结算离线事件"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """此刻：地点/行动/心情/精力/因果卡/下一步/章节（DTO §2.6）。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    await _ensure_settled(svc, int(user.id), cid, ensure)
    try:
        return await asyncio.to_thread(svc.now_view, int(user.id), cid)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc


@router.get("/world/{cid}/life")
async def world_life(
    cid: str,
    ensure: bool = Query(False, description="进入前先幂等结算离线事件"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """生活线：章节 + 今天 + 明天（DTO §2.7）。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    await _ensure_settled(svc, int(user.id), cid, ensure)
    try:
        return await asyncio.to_thread(svc.life_view, int(user.id), cid)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc


@router.get("/world/{cid}/relations")
async def world_relations(
    cid: str,
    ensure: bool = Query(False, description="进入前先幂等结算离线事件"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """关系网：节点 + 双向有向边（DTO §2.8，A→B 与 B→A 各一条）。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    await _ensure_settled(svc, int(user.id), cid, ensure)
    try:
        return await asyncio.to_thread(svc.relation_web, int(user.id), cid)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc


@router.get("/world/{cid}/replay")
async def world_replay(
    cid: str,
    before_ts: int = Query(0, ge=0, description="只返回早于该 epoch 秒的事件"),
    limit: int = Query(30, ge=1, le=100, description="返回条数上限"),
    ensure: bool = Query(False, description="进入前先幂等结算离线事件"),
    user: User = Depends(deps.current_user),
) -> dict[str, list[dict[str, Any]]]:
    """事件回放（DTO §2.9），按时间倒序，不做 offset 分页。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    await _ensure_settled(svc, int(user.id), cid, ensure)
    try:
        events = await asyncio.to_thread(
            svc.recent_events,
            int(user.id),
            cid,
            limit,
            before_ts,
        )
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc
    return {"events": [_serialize_event(event) for event in events]}


@router.get("/world/{cid}/daily")
async def world_daily(
    cid: str,
    day: str | None = Query(None, description="YYYY-MM-DD，缺省取今天（Asia/Shanghai）"),
    ensure: bool = Query(False, description="进入前先幂等结算离线事件"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """世界日报（DTO §2.10）。day 缺省为当前上海日期。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    await _ensure_settled(svc, int(user.id), cid, ensure)
    day_value = day or now_local().strftime("%Y-%m-%d")
    try:
        return await asyncio.to_thread(svc.daily, int(user.id), cid, day_value)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc


@router.post("/world/settle-all")
async def world_settle_all(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """按当前用户可见角色名单批量结算（逐对幂等，单对失败不拖垮整批）。

    与调度器 `settle_all_active` 区别：只覆盖本账号可见角色，不跨用户扫账本。
    """
    svc = _world_service()
    ids = deps.visible_character_ids(user)
    report = await asyncio.to_thread(svc.settle_user_characters, int(user.id), ids)
    return report


@router.post("/world/{cid}/settle")
async def world_settle(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """离线结算（App 冷启动或回前台调用），幂等：重复调用不生成重复事件。"""
    svc = _world_service()
    _ensure_visible(user, cid)
    try:
        events = await asyncio.to_thread(svc.settle, int(user.id), cid)
    except _not_found_exc(svc) as exc:
        raise deps.app_error(ERR_CHARACTER, retryable=False) from exc
    return {"settled": len(events), "events": [_serialize_event(e) for e in events]}


# ── 世界书条目（P1-3）─────────────────────────────────────────────────
# 后端 world/ 域此前只有事件账本与状态投影，没有世界书写入能力；条目真实落库在
# `store_v18_storyline`（`app_v18_world_bible` 表，按 user_id + character_id 隔离）。


@router.get("/world/{cid}/bible/entries")
async def world_bible_list(
    cid: str,
    key: str = Query("", description="按激活关键词过滤；留空返回全部条目"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """世界书条目列表：id/title/content/keys/enabled/priority/created_at。"""
    _ensure_visible(user, cid)
    entries = await asyncio.to_thread(
        store_v18_storyline.list_bible, int(user.id), cid, key or None
    )
    return {"entries": entries}


@router.post("/world/{cid}/bible/entries")
async def world_bible_create(
    cid: str,
    body: BibleBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """新建一条世界书条目并落库。"""
    _ensure_visible(user, cid)
    title = (body.title or "").strip()
    if not title:
        raise deps.app_error(ERR_INPUT, "条目标题不能为空", retryable=False)
    entry = await asyncio.to_thread(
        store_v18_storyline.create_bible,
        int(user.id),
        cid,
        title=title,
        content=body.content or "",
        keys=body.keys or [],
        enabled=body.enabled if body.enabled is not None else True,
        priority=body.priority or 0,
    )
    return entry


@router.put("/world/{cid}/bible/entries/{entry_id}")
async def world_bible_update(
    cid: str,
    entry_id: str,
    body: BibleBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """更新世界书条目；不传的字段保持原值。"""
    _ensure_visible(user, cid)
    entry = await asyncio.to_thread(
        store_v18_storyline.update_bible,
        int(user.id),
        cid,
        entry_id,
        title=body.title,
        content=body.content,
        keys=body.keys,
        enabled=body.enabled,
        priority=body.priority,
    )
    if entry is None:
        raise deps.app_error(ERR_CHARACTER, "条目不存在", retryable=False)
    return entry


@router.delete("/world/{cid}/bible/entries/{entry_id}")
async def world_bible_delete(
    cid: str,
    entry_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """删除世界书条目（仅本账号本角色）。"""
    _ensure_visible(user, cid)
    ok = await asyncio.to_thread(
        store_v18_storyline.delete_bible, int(user.id), cid, entry_id
    )
    if not ok:
        raise deps.app_error(ERR_CHARACTER, "条目不存在", retryable=False)
    return {"deleted": True, "id": entry_id, "entry_id": entry_id}
