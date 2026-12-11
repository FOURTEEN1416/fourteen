from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Security

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal, require_role
from api.database import get_db
from api.main_routes import TopicStateConfigRequest
from utils.local_time import to_api_utc

logger = logging.getLogger("api.routers.topic_routes")
router = APIRouter(tags=["topic-state"])
def _serialize_snapshot_times(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, str) and key.endswith("_at") and isinstance(item, str):
                if not item:
                    out[key] = item
                else:
                    converted = to_api_utc(item)
                    out[key] = converted if converted is not None else item
            else:
                out[key] = _serialize_snapshot_times(item)
        return out
    if isinstance(value, list):
        return [_serialize_snapshot_times(item) for item in value]
    return value
@router.get("/api/topic-state/config")
async def get_topic_state_config(
    _auth: bool = Security(verify_api_key_dep),
    _admin=Depends(require_role("admin")),
):
    from utils.topic_state import read_topic_config
    return {"status": "ok", "config": read_topic_config()}
@router.post("/api/topic-state/config")
async def update_topic_state_config(
    req: TopicStateConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin=Depends(require_role("admin")),
):
    from utils.topic_state import write_topic_config
    payload = req.model_dump(exclude_none=True)
    try:
        config = write_topic_config(**payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    logger.info("话题状态配置已更新: %s", payload)
    return {"status": "ok", "config": config}
async def _bound_session_keys(user_id: int, db) -> set[str]:
    from sqlalchemy import select

    from api.database import WechatBinding
    if db is None:
        return set()
    uid = int(user_id)
    try:
        result = await db.execute(
            select(WechatBinding.wxid).where(WechatBinding.user_id == uid)
        )
        wxids = list(result.scalars())
    except Exception as exc:  # noqa: BLE001 — 查询失败按收窄处理
        logger.debug("查询用户微信绑定失败 user=%s: %s", uid, exc)
        return set()
    return {
        f"{uid}:{wxid}"
        for wxid in (str(value or "").strip() for value in wxids)
        if wxid
    }
async def _owned_session_keys(user_id: int, db) -> set[str]:
    from api.deps import deps
    uid = int(user_id)
    keys = await _bound_session_keys(uid, db)
    sessions = deps.sessions
    if sessions is not None:
        try:
            active = sessions.get_active_sessions(str(uid))
        except Exception as exc:  # noqa: BLE001 — 读活跃会话失败按收窄处理
            logger.debug("读取用户活跃会话失败 user=%s: %s", uid, exc)
            active = []
        keys.update(str(sid).strip() for sid in active)
    keys.discard("")
    return keys
def _is_owned_session_key(session_key: str, user_id: int, owned: set[str]) -> bool:
    from utils.session_key import parse
    key = str(session_key or "").strip()
    if not key:
        return False
    if key in owned:
        return True
    parsed = parse(key)
    return parsed.owner == int(user_id) and parsed.segments >= 3
@router.get("/api/topic-state/{session_key}")
async def get_topic_state_snapshot(
    session_key: str = Path(..., min_length=1, max_length=200),
    character_id: str = Query("default", max_length=128),
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db=Depends(get_db),
):
    if principal is None:
        raise HTTPException(
            401, "Missing Authorization header (Bearer token)"
        )
    from api.routers.training_routes import _normalize_admin_target_key
    from utils.topic_state import get_topic_snapshot
    if principal.role == "admin":
        key = await _normalize_admin_target_key(session_key, db)
    else:
        key = str(session_key or "").strip()
        owned = await _owned_session_keys(principal.user_id, db)
        if not _is_owned_session_key(key, principal.user_id, owned):
            raise HTTPException(404, f"会话不存在: {key}")
    snapshot = get_topic_snapshot(key, character_id)
    snapshot.pop("text", None)
    return {
        "status": "ok",
        "session_key": key,
        "character_id": character_id,
        **_serialize_snapshot_times(snapshot),
    }
