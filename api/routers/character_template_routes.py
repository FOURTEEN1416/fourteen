from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Security
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth_jwt import AuthPrincipal, get_optional_principal
from api.database import UserActiveCharacter
from api.routers.character_routes import (
    _delete_character_file,
    _list_all_characters,
    _load_character,
    _save_character,
    card_owner_key,
)
from utils.project_paths import project_path

logger = logging.getLogger("api.character_template_routes")
router = APIRouter(prefix="/api/character-templates", tags=["character-templates"])
_CONFIG_PATH: Path = project_path("config", "character_templates.yaml")
_DESCRIPTION_MAX_CHARS = 500
def _load_template_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "enabled": False,
        "visible_ids": [],
        "hidden_ids": [],
        "seed_on_register": [],
    }
    try:
        raw = yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return cfg
    if not isinstance(raw, dict):
        return cfg
    cfg["enabled"] = bool(raw.get("enabled", False))
    for key in ("visible_ids", "hidden_ids", "seed_on_register"):
        values = raw.get(key)
        cfg[key] = (
            [str(v) for v in values if str(v).strip()]
            if isinstance(values, list)
            else []
        )
    return cfg
def _card_tags(card: dict[str, Any]) -> list[str]:
    tags = card.get("tags")
    if not tags and isinstance(card.get("data"), dict):
        tags = card["data"].get("tags")
    if not isinstance(tags, list):
        return []
    return [str(t) for t in tags if str(t).strip()]
def _is_curated_template(
    template_id: str, card: dict[str, Any], cfg: dict[str, Any]
) -> bool:
    if not template_id or card_owner_key(card) != "":
        return False
    if template_id in cfg["hidden_ids"]:
        return False
    visible = cfg["visible_ids"]
    return not visible or template_id in visible
def _template_summary(card: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(card.get("id") or ""),
        "name": str(card.get("name") or ""),
        "description": str(card.get("description") or "")[:_DESCRIPTION_MAX_CHARS],
        "tags": _card_tags(card),
    }
class TemplateNotAvailableError(Exception):
    pass
class TemplateSaveError(Exception):
    pass
def _new_clone_id() -> str:
    candidate = str(uuid.uuid4())[:8]
    while _load_character(candidate) is not None:
        candidate = str(uuid.uuid4())[:8]
    return candidate
def clone_template_for_user(template_id: str, user_id: int) -> dict[str, str]:
    cfg = _load_template_config()
    template = _load_character(template_id) if cfg["enabled"] else None
    resolved_id = str((template or {}).get("id") or "").strip()
    if template is None or not _is_curated_template(resolved_id, template, cfg):
        raise TemplateNotAvailableError(f"模板不可用: {template_id}")
    new_id = _new_clone_id()
    now = datetime.now(tz=timezone.utc).isoformat()
    clone = dict(template)
    clone["id"] = new_id
    clone["user_id"] = str(user_id)
    clone["is_active"] = False
    clone["created_at"] = now
    clone["updated_at"] = now
    clone["version"] = 1
    if not _save_character(new_id, clone):
        raise TemplateSaveError(f"模板 {resolved_id} 克隆写盘失败")
    logger.info("模板已克隆: %s → %s (owner=%s)", resolved_id, new_id, user_id)
    return {"id": new_id, "name": str(clone.get("name") or "")}
async def bind_active_character(
    db: AsyncSession, user_id: int, character_id: str
) -> None:
    result = await db.execute(
        select(UserActiveCharacter).where(UserActiveCharacter.user_id == user_id)
    )
    row = result.scalar_one_or_none()
    if row is None:
        db.add(UserActiveCharacter(user_id=user_id, character_id=character_id))
    else:
        row.character_id = character_id
    await db.commit()
def _registration_candidates(cfg: dict[str, Any]) -> list[str]:
    face = list(cfg["visible_ids"]) or [
        str(card.get("id") or "").strip() for card in _list_all_characters()
    ]
    ordered: list[str] = []
    for cid in [*cfg["seed_on_register"], *face]:
        if cid and cid not in ordered:
            ordered.append(cid)
    return ordered
async def provision_initial_character(
    db: AsyncSession, user_id: int
) -> dict[str, str] | None:
    uid = int(user_id)
    try:
        cfg = _load_template_config()
        if not cfg["enabled"]:
            return None
        for candidate in _registration_candidates(cfg):
            try:
                created = clone_template_for_user(candidate, uid)
            except TemplateNotAvailableError:
                continue
            except TemplateSaveError as exc:
                logger.warning("注册分发写卡失败（user=%s，模板=%s）: %s", uid, candidate, exc)
                return None
            try:
                await bind_active_character(db, uid, created["id"])
            except Exception as exc:  # noqa: BLE001 —— 绑定失败要回收副本，不能让注册陪葬
                logger.warning(
                    "注册分发激活绑定失败（user=%s，卡=%s）: %s", uid, created["id"], exc
                )
                if not _delete_character_file(created["id"]):
                    logger.warning(
                        "回收克隆卡失败，孤儿副本留存: %s (user=%s)", created["id"], uid
                    )
                return None
            logger.info(
                "注册分发初始角色: user=%s 模板=%s → 卡=%s", uid, candidate, created["id"]
            )
            return created
        logger.warning(
            "注册分发无可用模板（user=%s，seed=%s）", uid, cfg["seed_on_register"]
        )
        return None
    except Exception as exc:  # noqa: BLE001 —— 硬承诺：分发环节任何异常都不得阻断注册
        logger.warning("注册分发异常降级（user=%s）: %s", uid, exc, exc_info=True)
        return None
@router.get("")
async def list_character_templates(
    principal: AuthPrincipal | None = Security(get_optional_principal),
) -> dict[str, Any]:
    if principal is None:
        raise HTTPException(status_code=401, detail="需要登录主体")
    cfg = _load_template_config()
    if not cfg["enabled"]:
        return {"templates": [], "total": 0}
    templates: list[dict[str, Any]] = []
    for card in _list_all_characters():
        template_id = str(card.get("id") or "").strip()
        if _is_curated_template(template_id, card, cfg):
            templates.append(_template_summary(card))
    return {"templates": templates, "total": len(templates)}
@router.post("/{template_id}/clone", status_code=201)
async def clone_character_template(
    template_id: str,
    principal: AuthPrincipal | None = Security(get_optional_principal),
) -> dict[str, Any]:
    if principal is None:
        raise HTTPException(status_code=401, detail="需要登录主体")
    try:
        created = clone_template_for_user(template_id, int(principal.user_id))
    except TemplateNotAvailableError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except TemplateSaveError as exc:
        raise HTTPException(status_code=500, detail="克隆模板失败") from exc
    return {**created, "status": "created"}
