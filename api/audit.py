from __future__ import annotations

import contextlib
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import OperatorAudit, OperatorPref
from utils.local_time import to_api_utc

logger = logging.getLogger("api.audit")
async def record_operator_audit(
    db: AsyncSession,
    *,
    admin_id: int,
    action: str,
    target: str = "",
    detail: dict | None = None,
) -> None:
    try:
        db.add(
            OperatorAudit(
                admin_id=int(admin_id),
                action=str(action)[:64],
                target=str(target or "")[:255],
                detail=detail or {},
            )
        )
        await db.commit()
    except Exception as e:  # noqa: BLE001 — 审计失败不得阻断业务路径
        logger.warning("operator_audit 写入失败（忽略）: action=%s err=%s", action, e)
        with contextlib.suppress(Exception):
            await db.rollback()
async def is_global_view_enabled(db: AsyncSession, user_id: int) -> bool:
    result = await db.execute(
        select(OperatorPref.global_view_enabled).where(OperatorPref.user_id == int(user_id))
    )
    return bool(result.scalar_one_or_none() or False)
async def set_global_view_enabled(db: AsyncSession, user_id: int, enabled: bool) -> None:
    row = (
        await db.execute(select(OperatorPref).where(OperatorPref.user_id == int(user_id)))
    ).scalar_one_or_none()
    if row is None:
        db.add(OperatorPref(user_id=int(user_id), global_view_enabled=bool(enabled)))
    else:
        row.global_view_enabled = bool(enabled)
    await db.commit()
async def recent_operator_audit(db: AsyncSession, limit: int = 50) -> list[dict]:
    result = await db.execute(
        select(OperatorAudit).order_by(OperatorAudit.id.desc()).limit(max(1, min(limit, 200)))
    )
    rows = result.scalars().all()
    return [
        {
            "id": r.id,
            "admin_id": r.admin_id,
            "action": r.action,
            "target": r.target,
            "detail": r.detail or {},
            "created_at": to_api_utc(r.created_at),
        }
        for r in rows
    ]
