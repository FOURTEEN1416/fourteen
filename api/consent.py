from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Security
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth_jwt import get_current_user_id
from api.database import ConsentRecord, get_db

logger = logging.getLogger("api.consent")
CURRENT_AGREEMENT_VERSION = "1.0.0"
CONSENT_WITHDRAWN = "WITHDRAWN"
_OUTBOUND_CACHE_TTL = 5.0
_outbound_cache: dict[int, tuple[float, bool]] = {}
def outbound_owner_db():
    from api.database import _async_session
    return _async_session
async def _maybe_session(db_or_factory):
    if isinstance(db_or_factory, AsyncSession):
        return None, db_or_factory
    return db_or_factory(), None
async def latest_consent(db: AsyncSession, user_id: int) -> ConsentRecord | None:
    result = await db.execute(
        select(ConsentRecord)
        .where(ConsentRecord.user_id == user_id)
        .order_by(ConsentRecord.agreed_at.desc(), ConsentRecord.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
async def consent_state_of(db_or_factory, user_id: int) -> str:
    own, db = await _maybe_session(db_or_factory)
    if own is not None:
        async with own as db:
            return await consent_state_of(db, user_id)
    record = await latest_consent(db, user_id)
    if record is None:
        return "missing"
    if record.agreement_version == CONSENT_WITHDRAWN:
        return "withdrawn"
    if record.agreement_version != CURRENT_AGREEMENT_VERSION:
        return "outdated"
    return "granted"
async def has_consented(
    db: AsyncSession, user_id: int, version: str = CURRENT_AGREEMENT_VERSION
) -> bool:
    record = await latest_consent(db, user_id)
    if record is None:
        return False
    if record.agreement_version == CONSENT_WITHDRAWN:
        return False
    return bool(record.agreement_version == version)
async def withdraw_consent(
    db: AsyncSession, user_id: int
) -> ConsentRecord:
    record = ConsentRecord(
        user_id=user_id,
        agreement_version=CONSENT_WITHDRAWN,
        agreed_at=datetime.now(timezone.utc),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    _outbound_cache.pop(int(user_id), None)
    logger.info("用户 %s 撤回协议同意", user_id)
    return record
async def record_consent(
    db: AsyncSession, user_id: int, version: str = CURRENT_AGREEMENT_VERSION
) -> ConsentRecord:
    record = ConsentRecord(
        user_id=user_id,
        agreement_version=version,
        agreed_at=datetime.now(timezone.utc),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    _outbound_cache.pop(int(user_id), None)
    return record
async def consumption_allowed(db_or_factory, user_id: int) -> bool:
    try:
        state = await consent_state_of(db_or_factory, user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("同意状态读取失败 uid=%s（fail-closed）: %s", user_id, e)
        return False
    return state == "granted"
async def outbound_allowed_for_session(
    session_key: str, db_factory=None
) -> bool:
    from utils.session_key import owner_of
    owner = owner_of(session_key)
    if owner is None:
        return True
    factory = db_factory or outbound_owner_db()
    try:
        state = await consent_state_of(factory, int(owner))
    except Exception as e:  # noqa: BLE001
        logger.warning("外发同意判定读取失败 uid=%s（fail-closed）: %s", owner, e)
        state = "withdrawn"
    allowed = state in ("granted", "missing")
    _outbound_cache[int(owner)] = (time.monotonic(), allowed)
    return allowed
def outbound_allowed_for_session_sync(session_key: str) -> bool:
    from utils.session_key import owner_of
    owner = owner_of(session_key)
    if owner is None:
        return True
    cached = _outbound_cache.get(int(owner))
    if cached and time.monotonic() - cached[0] < _OUTBOUND_CACHE_TTL:
        return cached[1]
    try:
        from utils.async_utils import run_on_shared_loop
        allowed = run_on_shared_loop(outbound_allowed_for_session(session_key))
    except Exception as e:  # noqa: BLE001
        logger.warning("外发同意判定失败 session=%s（fail-closed）: %s", session_key, e)
        allowed = False
    _outbound_cache[int(owner)] = (time.monotonic(), allowed)
    return allowed
def invalidate_outbound_cache(user_id: int | None = None) -> None:
    if user_id is None:
        _outbound_cache.clear()
    else:
        _outbound_cache.pop(int(user_id), None)
async def require_current_consent(
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> int:
    state = await consent_state_of(db, user_id)
    if state != "granted":
        raise HTTPException(
            status_code=403,
            detail={
                "message": "CONSENT_REQUIRED",
                "needs_consent": True,
                "consent_state": state,
            },
        )
    return user_id
