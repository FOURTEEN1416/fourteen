from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from pydantic import BaseModel, Field

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal
from api.database import get_db
from api.routers.character_routes import require_character_access

logger = logging.getLogger("api.character_settings")
router = APIRouter(prefix="/api/characters", tags=["character-settings"])
class CharacterSettingsPatch(BaseModel):
    config: dict[str, Any] = Field(
        default_factory=dict,
        description="要修改的字段（未知键/越界 → 400）；空对象 = 无操作",
    )
async def _user_key_for(user_id: int, db) -> str:
    from api.routers.training_routes import _user_session_key_for
    return await _user_session_key_for(user_id, db)
@router.get("/{character_id}/my-settings")
async def get_my_character_settings(
    character_id: str,
    request: Request,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db=Depends(get_db),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    if principal is None:
        raise HTTPException(status_code=401, detail="需要登录后查看角色设置")
    user_key = await _user_key_for(principal.user_id, db)
    if not user_key:
        raise HTTPException(
            status_code=409,
            detail="尚未绑定微信，无法确定你的会话键（不猜键）；请先在微信扫码绑定",
        )
    from utils import character_settings
    try:
        config = character_settings.read(user_key, character_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "ok",
        "character_id": character_id,
        "scope": "user_character",
        "config": config,
        "groups": {g: list(names) for g, names in character_settings.FIELDS_BY_GROUP.items()},
    }
@router.put("/{character_id}/my-settings")
async def update_my_character_settings(
    character_id: str,
    req: CharacterSettingsPatch,
    request: Request,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db=Depends(get_db),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    if principal is None:
        raise HTTPException(status_code=401, detail="需要登录后修改角色设置")
    user_key = await _user_key_for(principal.user_id, db)
    if not user_key:
        raise HTTPException(
            status_code=409,
            detail="尚未绑定微信，无法确定你的会话键（不猜键）；请先在微信扫码绑定",
        )
    if not req.config:
        raise HTTPException(status_code=400, detail="config 不能为空（没有要修改的字段）")
    from utils import character_settings
    try:
        config = character_settings.write(user_key, character_id, req.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info(
        "[character_settings] 保存 user=%s ch=%s keys=%s",
        user_key,
        character_id,
        sorted(req.config),
    )
    return {
        "status": "ok",
        "character_id": character_id,
        "scope": "user_character",
        "config": config,
    }
@router.delete("/{character_id}/my-settings")
async def reset_my_character_settings(
    character_id: str,
    request: Request,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db=Depends(get_db),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    if principal is None:
        raise HTTPException(status_code=401, detail="需要登录后重置角色设置")
    user_key = await _user_key_for(principal.user_id, db)
    if not user_key:
        raise HTTPException(status_code=409, detail="尚未绑定微信，无法确定你的会话键")
    from utils import character_settings
    try:
        deleted = character_settings.reset(user_key, character_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "ok",
        "character_id": character_id,
        "reset": True,
        "had_settings": bool(deleted),
    }
