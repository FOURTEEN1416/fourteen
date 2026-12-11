from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal
from api.deps import deps
from api.routers.character_routes import require_character_access, require_character_write

logger = logging.getLogger("api.memory_routes")
router = APIRouter(prefix="/api/characters", tags=["memory"])
class ForwardRequest(BaseModel):
    to_character: str
    memory_id: str
    content: str = ""
@router.get("/{character_id}/favorites")
async def list_favorites(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    fav_mgr = getattr(deps.shisi_reg, "favorite_manager", None)
    if fav_mgr is None:
        raise HTTPException(status_code=503, detail="收藏管理器未初始化")
    try:
        favs = fav_mgr.list_favorites(character_id)
        return {"favorites": favs, "total": len(favs)}
    except Exception as e:
        logger.exception("获取收藏失败 %s", character_id)
        raise HTTPException(status_code=500, detail="内部错误") from e
@router.post("/{character_id}/favorites")
async def add_favorite(
    character_id: str,
    memory_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    fav_mgr = getattr(deps.shisi_reg, "favorite_manager", None)
    if fav_mgr is None:
        raise HTTPException(status_code=503, detail="收藏管理器未初始化")
    ok = fav_mgr.favorite(character_id, memory_id)
    if not ok:
        raise HTTPException(status_code=400, detail="收藏失败，可能已存在")
    return {"status": "favorited", "character_id": character_id, "memory_id": memory_id}
@router.post("/{character_id}/favorites/forward")
async def forward_favorite(
    character_id: str,
    req: ForwardRequest,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict = Depends(require_character_access),
):
    fwd_mgr = getattr(deps.shisi_reg, "forward_manager", None)
    if fwd_mgr is None:
        raise HTTPException(status_code=503, detail="转发管理器未初始化")
    await require_character_write(req.to_character, principal)
    receipt = fwd_mgr.forward_receipt(
        character_id, req.to_character, req.memory_id, req.content
    )
    if not receipt.get("ok"):
        raise HTTPException(status_code=400, detail=f"转发失败: {receipt.get('error')}")
    return {
        "status": "forwarded",
        "from": character_id,
        "to": req.to_character,
        "forward_id": receipt.get("forward_id"),
        "memory_id": req.memory_id,
        "target_side": "derived_note",
    }
@router.get("/{character_id}/forwards")
async def list_forwards(
    character_id: str,
    limit: int = 20,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    fwd_mgr = getattr(deps.shisi_reg, "forward_manager", None)
    if fwd_mgr is None:
        raise HTTPException(status_code=503, detail="转发管理器未初始化")
    items = fwd_mgr.get_forwards(character_id)[: max(1, min(int(limit), 100))]
    return {"forwards": items, "total": len(items)}
