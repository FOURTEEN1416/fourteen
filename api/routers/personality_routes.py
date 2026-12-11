from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal
from api.database import get_db
from api.deps import deps
from api.main_routes import EmotionStateResponse
from persona_extractor.persona_bank import scope_owner_uid

logger = logging.getLogger("api.routers.personality_routes")
router = APIRouter(tags=["personality"])
@router.get("/api/emotion/state", response_model=EmotionStateResponse)
async def emotion_state(_auth: bool = Security(verify_api_key_dep)):
    orch = deps.orch
    if orch and orch._emotion:
        health_data = orch._emotion.health_check()
        return EmotionStateResponse(
            current_emotion=health_data.get("current_emotion", ""),
            intensity=health_data.get("intensity", 0.0),
            energy=health_data.get("energy", 0.0),
            affinity=health_data.get("affinity", 0.0),
        )
    return EmotionStateResponse()
@router.get("/api/emotion/trend")
async def emotion_trend(
    days: int = Query(default=7, ge=1, le=30),
    _auth: bool = Security(verify_api_key_dep),
):
    orch = deps.orch
    if not orch or not orch._emotion:
        return {"trend": [], "days": days}
    history = orch._emotion.get_history()
    return {"trend": history[-days * 20:], "days": days}
@router.get("/api/emotion/distribution")
async def emotion_distribution(
    days: int = Query(default=7, ge=1, le=30),
    _auth: bool = Security(verify_api_key_dep),
):
    orch = deps.orch
    if not orch or not orch._emotion:
        return {"distribution": [], "total": 0, "days": days}
    history = orch._emotion.get_history()
    cutoff = time.time() - days * 86400
    counts: dict[str, int] = {}
    for item in history:
        ts = item.get("timestamp", 0) or 0
        if ts and ts < cutoff:
            continue
        emotion = item.get("primary_emotion", "平常")
        counts[emotion] = counts.get(emotion, 0) + 1
    distribution = [
        {"emotion": emotion, "count": count}
        for emotion, count in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    ]
    return {"distribution": distribution, "total": sum(counts.values()), "days": days}
@router.get("/api/persona/profile")
async def persona_profile(_auth: bool = Security(verify_api_key_dep)):
    orch = deps.orch
    if orch and orch._persona:
        return {
            "core_character": orch._persona.profile.core_character,
            "speaking_style": orch._persona.profile.speaking_style,
            "emotional_preference": orch._persona.profile.emotional_preference,
        }
    return {}
@router.get("/api/persona/evolution-log")
async def persona_evolution_log(
    limit: int = Query(default=50, ge=1, le=500),
    _auth: bool = Security(verify_api_key_dep),
):
    orch = deps.orch
    if orch and orch._persona:
        return {"log": orch._persona.get_evolution_log(limit)}
    return {"log": []}
def _get_pe():
    orch = deps.orch
    if orch and hasattr(orch, "components"):
        return orch.components.get("persona_extractor")
    return None
def _scope_session_id(scope: str) -> str:
    _char, sep, session = str(scope or "").partition(":")
    return session if sep else ""
async def _declared_session_ids(user_id: int, db: AsyncSession | None) -> set[str]:
    ids: set[str] = set()
    if db is not None:
        from api.routers.training_routes import _user_session_key_for
        wx_key = await _user_session_key_for(int(user_id), db)
        if wx_key:
            ids.add(wx_key)
    sessions = deps.sessions
    if sessions is not None:
        try:
            ids.update(str(s) for s in sessions.get_active_sessions(str(user_id)))
        except Exception as exc:  # noqa: BLE001 — 会话登记读失败不得放宽归属
            logger.debug("读取本人活跃会话失败 user=%s: %s", user_id, exc)
    return ids
async def _owned_targets(
    pe,
    uid: int,
    db: AsyncSession | None,
    character_id: str | None,
    session_id: str | None,
) -> list[str]:
    cid = (character_id or "").strip()
    if ":" in cid:
        raise HTTPException(status_code=404, detail="画像不存在")
    owned = [
        scope
        for scope in pe.bank.list_persona_scopes()
        if scope_owner_uid(scope) == int(uid)
    ]
    allowed = await _declared_session_ids(int(uid), db)
    allowed.update(sid for sid in (_scope_session_id(s) for s in owned) if sid)
    sid = (session_id or "").strip()
    if sid and sid not in allowed:
        raise HTTPException(status_code=404, detail="画像不存在")
    targets: list[str] = []
    for scope in owned:
        if cid and not (scope == cid or scope.startswith(f"{cid}:")):
            continue
        if sid and _scope_session_id(scope) != sid:
            continue
        targets.append(scope)
    return targets
def _owned_scope(targets: list[str]) -> tuple[str, int]:
    return (targets[0], len(targets)) if targets else ("", 0)
async def _actor(
    principal: AuthPrincipal | None = Depends(get_optional_principal),
) -> tuple[int, bool]:
    if principal is None:
        raise HTTPException(
            status_code=401,
            detail="Missing Authorization header (Bearer token)",
        )
    return int(principal.user_id), principal.role == "admin"
@router.get("/api/psych/profile")
async def psych_profile(
    character_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    actor: tuple[int, bool] = Depends(_actor),
    db: AsyncSession = Depends(get_db),
):
    pe = _get_pe()
    if pe is None:
        return {
            "user_id": "default",
            "scope": "default",
            "scope_count": 0,
            "status": "unavailable",
            "snapshots": 0,
        }
    actor_id, is_admin = actor
    if is_admin:
        scope, scope_count = pe.resolve_profile_scope(character_id, session_id)
        return pe.profile_summary(scope, scope_count)
    targets = await _owned_targets(pe, actor_id, db, character_id, session_id)
    if not targets:
        return {
            "user_id": "",
            "scope": "",
            "scope_count": 0,
            "status": "insufficient_data",
            "snapshots": 0,
        }
    return pe.profile_summary(targets[0], len(targets))
@router.get("/api/psych/snapshots")
async def psych_snapshots(
    limit: int = Query(default=20, ge=1, le=200),
    character_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    actor: tuple[int, bool] = Depends(_actor),
    db: AsyncSession = Depends(get_db),
):
    pe = _get_pe()
    if pe is None:
        return {"snapshots": []}
    actor_id, is_admin = actor
    if is_admin:
        scope, _count = pe.resolve_profile_scope(character_id, session_id)
    else:
        targets = await _owned_targets(pe, actor_id, db, character_id, session_id)
        if not targets:
            return {"scope": "", "snapshots": []}
        scope, _count = _owned_scope(targets)
    snaps = pe.bank.get_recent_snapshots(user_id=scope, limit=limit)
    return {"scope": scope, "snapshots": [s.to_dict() for s in snaps]}
@router.delete("/api/psych/profile")
async def reset_psych_profile(
    character_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    actor: tuple[int, bool] = Depends(_actor),
    db: AsyncSession = Depends(get_db),
):
    pe = _get_pe()
    if pe is None:
        raise HTTPException(503, "PersonaExtractor未初始化")
    actor_id, is_admin = actor
    if is_admin:
        res = pe.clear_profiles(character_id, session_id)
        cleared = int(res["cleared"])
        targets = list(res["targets"])
    else:
        targets = await _owned_targets(pe, actor_id, db, character_id, session_id)
        cleared = pe.bank.clear_users(targets) if targets else 0
    if len(targets) - cleared > 0:
        raise HTTPException(
            500,
            f"心理画像未全部清除：{cleared}/{len(targets)}，请重试",
        )
    return {"status": "reset", "cleared": cleared, "scopes": targets}
@router.get("/api/psych/mental-health")
async def psych_mental_health(
    character_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    actor: tuple[int, bool] = Depends(_actor),
    db: AsyncSession = Depends(get_db),
):
    pe = _get_pe()
    if pe is None:
        return {"available": False}
    actor_id, is_admin = actor
    if is_admin:
        scope, _count = pe.resolve_profile_scope(character_id, session_id)
    else:
        targets = await _owned_targets(pe, actor_id, db, character_id, session_id)
        if not targets:
            return {"available": True, "scope": "", "data": None}
        scope, _count = _owned_scope(targets)
    persona = pe.bank.get_persona(scope)
    if persona is None:
        return {"available": True, "scope": scope, "data": None}
    return {
        "available": True,
        "scope": scope,
        "mental_health": persona.mental_health,
        "cognitive": persona.cognitive,
        "liwc": persona.liwc,
        "dark_triad": persona.dark_triad,
        "hexaco": persona.hexaco,
    }
@router.get("/api/psych/liwc")
async def psych_liwc(
    character_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    actor: tuple[int, bool] = Depends(_actor),
    db: AsyncSession = Depends(get_db),
):
    pe = _get_pe()
    if pe is None or not pe.liwc:
        return {"available": False}
    actor_id, is_admin = actor
    if is_admin:
        scope, _count = pe.resolve_profile_scope(character_id, session_id)
    else:
        targets = await _owned_targets(pe, actor_id, db, character_id, session_id)
        if not targets:
            return {"available": True, "scope": "", "data": None}
        scope, _count = _owned_scope(targets)
    persona = pe.bank.get_persona(scope)
    if persona is None or not persona.liwc:
        return {"available": True, "scope": scope, "data": None}
    return {"available": True, "scope": scope, "data": persona.liwc}
