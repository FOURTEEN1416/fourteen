"""1.8.0 公告 / 通知中心 / 免打扰偏好 BFF（P1-7、P2-3）。

数据源：
* 公告：`announcements` 真实表（`api.database.Announcement`），时间窗过滤与
  `api/routers/announcement_routes.py:45` 同口径；已读回执落 `app_v18_notice_read`；
* 通知中心聚合：系统通知 / 主动消息事件快照（`app_v18_notification`）+ 公告投影；
* 偏好（免打扰时段、角标）：`app_v18_prefs`，跨端读取同一份落库记录。

所有查询强制 `user_id` 过滤；无真实数据时返回空数组，不造假条目。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import deps, store_v18_notice
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT, AppError
from api.database import Announcement, User, get_db

logger = logging.getLogger("api.app_v1.routes_notice_v18")

router = APIRouter(tags=["app-v1"])

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ── 公告 ────────────────────────────────────────────────


def _in_window(row: Announcement, now: datetime) -> bool:
    if row.starts_at is not None and row.starts_at > now:
        return False
    return not (row.ends_at is not None and row.ends_at < now)


async def _active_notifications(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    result = await db.execute(
        select(Announcement).where(Announcement.enabled.is_(True)).order_by(
            Announcement.id.desc()
        ).limit(50)
    )
    rows = [r for r in result.scalars().all() if _in_window(r, now)]
    reads = store_v18_notice.notice_read_map(user_id, [r.id for r in rows])
    items: list[dict[str, Any]] = []
    for r in rows:
        item = r.to_dict()
        item["read"] = bool(reads.get(r.id, False))
        items.append(item)
    return items


@router.get("/notices")
async def list_notices(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前生效公告列表（带本人已读状态）。"""
    uid = int(user.id)
    items = await _active_notifications(db, uid)
    unread = sum(1 for item in items if not item["read"])
    return {"items": items, "unread_count": unread}


@router.post("/notices/{notice_id}/read")
async def mark_notice_read(
    notice_id: int,
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """公告已读回执落库；公告不存在 → 404 信封。"""
    exists = await db.get(Announcement, notice_id)
    if exists is None:
        raise AppError(ERR_CHARACTER, "公告不存在", retryable=False)
    store_v18_notice.mark_notice_read(int(user.id), notice_id)
    return {"status": "ok", "id": notice_id}


# ── 通知中心聚合 ────────────────────────────────────────


def _proactive_events(user_id: int) -> list[dict[str, Any]]:
    """主动消息事件（真实出站表）；按归属过滤，取不到时返回空列表。"""
    try:
        from proactive import runtime_plane
    except Exception:  # noqa: BLE001 —— 主动模块不可用不阻塞通知中心
        logger.debug("主动运行时不可用")
        return []
    try:
        rows = runtime_plane.recent_sends(limit=50)
    except Exception:  # noqa: BLE001
        logger.warning("读取主动消息事件失败", exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        owner = row.get("owner_id")
        session_key = str(row.get("session_key") or "")
        if owner is not None and int(owner) != user_id:
            continue
        if session_key and not session_key.startswith(f"{user_id}:"):
            continue
        message = str(row.get("message") or "").strip()
        if not message:
            continue
        out.append(
            {
                "id": f"proactive:{row.get('id')}",
                "kind": "proactive",
                "title": "她主动找你",
                "body": message,
                "ref_id": str(row.get("character_id") or ""),
                "created_at": int(row.get("created_at") or 0),
                "read": False,
            }
        )
    return out


def _merge_notifications(
    announcements: list[dict[str, Any]],
    stored: list[dict[str, Any]],
    proactive: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in stored:
        by_id[item["id"]] = item
    for item in proactive:
        existing = by_id.get(item["id"])
        by_id[item["id"]] = item if existing is None else existing
    for ann in announcements:
        by_id[f"notice:{ann['id']}"] = {
            "id": f"notice:{ann['id']}",
            "kind": "announcement",
            "title": ann["title"],
            "body": ann["content_md"],
            "ref_id": str(ann.get("link") or ""),
            "created_at": 0,
            "read": ann["read"],
        }
    items = list(by_id.values())
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items


@router.get("/notifications")
async def list_notifications(
    cursor: int = Query(0, ge=0, description="上一页末条 created_at（epoch 秒）"),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """通知中心：系统通知 + 公告 + 主动消息事件，按时间倒序分页。"""
    uid = int(user.id)
    announcements = await _active_notifications(db, uid)
    stored, _ = store_v18_notice.list_notifications(uid, cursor=0, limit=200)
    proactive = _proactive_events(uid)
    items = _merge_notifications(announcements, stored, proactive)

    if cursor > 0:
        items = [x for x in items if x["created_at"] < cursor]
    page = items[:limit]
    next_cursor: int | None = None
    if len(items) > limit and page:
        next_cursor = int(page[-1]["created_at"])
    return {"items": page, "next_cursor": next_cursor}


@router.get("/notifications/unread")
async def notifications_unread(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """未读计数：总数 + 按类型分组。"""
    uid = int(user.id)
    announcements = await _active_notifications(db, uid)
    stored = store_v18_notice.unread_counts(uid)
    by_kind = dict(stored["by_kind"])
    announcement_unread = sum(1 for a in announcements if not a["read"])
    by_kind["announcement"] = announcement_unread
    total = int(stored["total"]) + announcement_unread
    return {"total": total, "by_kind": by_kind}


class NotificationsReadBody(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/notifications/read")
async def mark_notifications_read(
    body: NotificationsReadBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """批量已读；id 形如 `notice:{公告id}` 或通知快照 id。"""
    uid = int(user.id)
    notice_ids: list[int] = []
    snapshot_ids: list[str] = []
    for raw in body.ids:
        nid = str(raw or "").strip()
        if nid.startswith("notice:"):
            digits = nid.split(":", 1)[1]
            if digits.isdigit():
                notice_ids.append(int(digits))
        elif nid:
            snapshot_ids.append(nid)
    marked = 0
    for nid in notice_ids:
        store_v18_notice.mark_notice_read(uid, nid)
        marked += 1
    marked += store_v18_notice.mark_notifications_read(uid, snapshot_ids)
    return {"marked": marked}


# ── 通知偏好（跨端同步）─────────────────────────────────


class PrefsBody(BaseModel):
    dnd_enabled: bool | None = None
    dnd_start: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    dnd_end: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    badge_enabled: bool | None = None


@router.get("/notifications/prefs")
async def get_notification_prefs(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return {"prefs": store_v18_notice.get_prefs(int(user.id))}


@router.put("/notifications/prefs")
async def put_notification_prefs(
    body: PrefsBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """更新免打扰时段 / 角标开关；落库后跨端读同一份记录。"""
    payload = body.model_dump(exclude_none=True)
    if body.dnd_start and not _HHMM.match(body.dnd_start):
        raise AppError(ERR_INPUT, "dnd_start 须为 HH:MM", retryable=False)
    if body.dnd_end and not _HHMM.match(body.dnd_end):
        raise AppError(ERR_INPUT, "dnd_end 须为 HH:MM", retryable=False)
    prefs = store_v18_notice.put_prefs(int(user.id), payload)
    return {"prefs": prefs}
