from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Security, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal, verify_token
from api.database import UserActiveCharacter, WechatBinding, get_db
from api.deps import deps
from api.path_security import sanitize_id
from my_character.persona_card import PersonaCardV3
from shisi.knowledge.character_knowledge_service import get_knowledge_service
from shisi.knowledge.crawler_adapter import get_crawler_adapter
from shisi.voice.character_voice import CharacterVoiceManager
from utils.character_helpers import (
    card_owner_key,
    normalize_behavior_patterns,
    normalize_character_card,
    sanitize_character_name,
    sanitize_honesty_boundary,
)
from utils.character_resolver import BUILTIN_CHARACTER_ID, is_builtin
from utils.local_time import to_api_utc
from utils.project_paths import project_path

PRESETS_DIR = project_path("data", "presets")
logger = logging.getLogger("api.character_routes")
router = APIRouter(prefix="/api", tags=["character"])
CHARACTERS_DIR = project_path("config", "characters")
def card_access_allowed(card: dict[str, Any], principal: AuthPrincipal | None) -> bool:
    if principal is None:
        return True
    if principal.role == "admin":
        return True
    owner = card_owner_key(card)
    if not owner:
        return True
    return owner == str(principal.user_id)
def card_write_allowed(card: dict[str, Any], principal: AuthPrincipal | None) -> bool:
    if principal is None:
        return True
    if principal.role == "admin":
        return True
    owner = card_owner_key(card)
    return bool(owner) and owner == str(principal.user_id)
async def require_character_access(
    character_id: str,
    principal: AuthPrincipal | None = Security(get_optional_principal),
) -> dict[str, Any]:
    if is_builtin(character_id):
        return _builtin_default_card()
    if principal is None:
        return {}
    data = _load_character(character_id)
    if data is None or not card_access_allowed(data, principal):
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    return data
async def require_character_write(
    character_id: str,
    principal: AuthPrincipal | None = Security(get_optional_principal),
) -> dict[str, Any]:
    if principal is None:
        return {}
    data = _load_character(character_id)
    if data is None or not card_write_allowed(data, principal):
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    return data
def _owner_for_write(principal: AuthPrincipal | None, declared: str | None) -> str:
    if principal is not None and principal.role != "admin":
        return str(principal.user_id)
    declared = str(declared or "").strip()
    return declared or "default"
async def _personal_active_character_id(db: AsyncSession, user_id: int) -> str | None:
    result = await db.execute(
        select(UserActiveCharacter).where(UserActiveCharacter.user_id == user_id)
    )
    row = result.scalar_one_or_none()
    return row.character_id if row else None
def _overlay_personal_activation(
    characters: list[dict[str, Any]], active_id: str | None
) -> list[dict[str, Any]]:
    from utils.character_resolver import BUILTIN_CHARACTER_ID
    effective = str(active_id).strip() if active_id else BUILTIN_CHARACTER_ID
    for card in characters:
        card["is_active"] = str(card.get("id")) == effective
    return characters
def _builtin_default_card() -> dict[str, Any]:
    from utils.character_resolver import BUILTIN_CHARACTER_ID, display_name
    try:
        mtime = project_path("config", "persona.yaml").stat().st_mtime
        stamp = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
    except OSError:
        stamp = "1970-01-01T00:00:00+00:00"
    return {
        "id": BUILTIN_CHARACTER_ID,
        "name": display_name(BUILTIN_CHARACTER_ID) or "十四",
        "description": "内置默认人设——不激活任何角色卡时与你聊天的就是她；可以像普通角色一样调「我 × 这个角色」设置。",
        "personality": {},
        "speaking_style": {},
        "core_anchors": [],
        "tags": ["内置"],
        "user_id": "system",
        "schema_version": 1,
        "is_active": False,
        "builtin": True,
        "created_at": stamp,
        "updated_at": stamp,
        "version": 1,
    }
class UnifiedCharacterCreate(BaseModel):
    name: str
    description: str = ""
    personality: dict = {}
    speaking_style: dict = {}
    catchphrases: list[str] = []
    core_anchors: list[str] = []
    user_id: str = "default"
class UnifiedCharacterUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    personality: dict | None = None
    speaking_style: dict | None = None
    catchphrases: list[str] | None = None
    core_anchors: list[str] | None = None
class PersonaUpdate(BaseModel):
    personality: dict | None = None
    speaking_style: dict | None = None
    catchphrases: list[str] | None = None
    core_anchors: list[str] | None = None
class CharacterGenerateRequest(BaseModel):
    description: str
    archetype: str = "温柔"
    user_id: str = "default"
class CharacterPreviewResponse(BaseModel):
    reply: str
    persona: dict[str, Any]
_ACTIVE_ID_FP: str = ""
_ACTIVE_ID_VALUE: str = ""
def get_active_character_id() -> str:
    global _ACTIVE_ID_FP, _ACTIVE_ID_VALUE
    chars_dir = _get_characters_dir()
    try:
        parts: list[str] = []
        for f in sorted(chars_dir.glob("*.json")):
            st = f.stat()
            parts.append(f"{f.name}:{st.st_mtime_ns}:{st.st_size}")
        fp = "|".join(parts)
    except OSError:
        fp = ""
    source_id = id(_list_all_characters)
    cache_key = f"{fp}#{source_id}"
    if cache_key == _ACTIVE_ID_FP and _ACTIVE_ID_VALUE:
        return _ACTIVE_ID_VALUE
    active = "default"
    for character in _list_all_characters(normalize=False):
        if character.get("is_active"):
            active = str(character.get("id") or "default")
            break
    _ACTIVE_ID_FP, _ACTIVE_ID_VALUE = cache_key, active
    return active
class MemoryFactCreate(BaseModel):
    content: str
    category: str = "general"
    tags: list[str] = []
def _get_characters_dir() -> Path:
    CHARACTERS_DIR.mkdir(parents=True, exist_ok=True)
    return CHARACTERS_DIR
def _character_path(character_id: str) -> Path:
    safe_id = sanitize_id(character_id)
    if not safe_id:
        raise HTTPException(status_code=400, detail="Invalid character ID")
    return _get_characters_dir() / f"{safe_id}.json"
def _load_character(character_id: str) -> dict[str, Any] | None:
    path = _character_path(character_id)
    if path.exists():
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (json.JSONDecodeError, OSError) as e:
            logger.error("加载角色 %s 失败: %s", character_id, e)
            return None
    try:
        for f in _get_characters_dir().glob("*.json"):
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
                if data.get("id") == character_id:
                    return data
            except (json.JSONDecodeError, OSError):
                continue
    except OSError as e:
        logger.error("遍历角色目录失败: %s", e)
    return None
def _find_character_file_by_id(character_id: str) -> Path | None:
    try:
        for f in _get_characters_dir().glob("*.json"):
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
                if data.get("id") == character_id:
                    return f
            except (json.JSONDecodeError, OSError):
                continue
    except OSError:
        return None
    return None
def _save_character(character_id: str, data: dict[str, Any]) -> bool:
    path = _character_path(character_id)
    if not path.exists():
        found = _find_character_file_by_id(character_id)
        if found is not None:
            path = found
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except OSError as e:
        logger.error("保存角色 %s 失败: %s", character_id, e)
        return False
def _delete_character_file(character_id: str) -> bool:
    path = _character_path(character_id)
    if not path.exists():
        found = _find_character_file_by_id(character_id)
        if found is not None:
            path = found
    if path.exists():
        try:
            path.unlink()
            return True
        except OSError as e:
            logger.error("删除角色 %s 失败: %s", character_id, e)
            return False
    return False
def _list_all_characters(normalize: bool = True) -> list[dict[str, Any]]:
    chars_dir = _get_characters_dir()
    characters: list[dict[str, Any]] = []
    for f in sorted(chars_dir.glob("*.json")):
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            characters.append(normalize_character_card(data) if normalize else data)
        except (json.JSONDecodeError, OSError) as e:
            logger.error("读取角色文件 %s 失败: %s", f.name, e)
    return characters
def _schedule_character_crawl(character_id: str, name: str, card: dict[str, Any]) -> None:
    async def _run() -> None:
        try:
            await asyncio.to_thread(get_crawler_adapter().crawl_and_index, character_id, name, card)
        except Exception:  # noqa: BLE001
            logger.warning("角色 %s 后台爬虫/索引失败（非阻塞）", character_id, exc_info=True)
    try:
        asyncio.create_task(_run())
    except RuntimeError:
        import threading
        threading.Thread(target=get_crawler_adapter().crawl_and_index,
                         args=(character_id, name, card), daemon=True).start()
def _build_character_data(
    name: str,
    description: str = "",
    personality: dict[str, Any] | None = None,
    speaking_style: dict[str, Any] | None = None,
    catchphrases: list[str] | None = None,
    core_anchors: list[str] | None = None,
    user_id: str = "default",
    behavior_patterns: Any = None,
    honesty_boundary: Any = None,
) -> dict[str, Any]:
    now = datetime.now(tz=timezone.utc).isoformat()
    character_id = str(uuid.uuid4())[:8]
    style = dict(speaking_style or {})
    if catchphrases:
        style["catchphrases"] = catchphrases
    data: dict[str, Any] = {
        "id": character_id,
        "name": sanitize_character_name(name),
        "description": description,
        "schema_version": 1,
        "personality": personality or {},
        "speaking_style": style,
        "core_anchors": core_anchors or [],
        "user_id": user_id,
        "is_active": False,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }
    patterns = normalize_behavior_patterns(behavior_patterns)
    if patterns:
        data["behavior_patterns"] = patterns
    boundary = sanitize_honesty_boundary(honesty_boundary)
    if boundary:
        data["honesty_boundary"] = boundary
    return data
def _to_validatable_card(char_data: dict[str, Any]) -> Any:
    from shisi.character.models import CharaCardV2, CharacterData
    nested = char_data.get("data") if isinstance(char_data.get("data"), dict) else {}
    def _field(key: str) -> str:
        value = char_data.get(key)
        if value in (None, "", {}, []):
            value = nested.get(key)
        if isinstance(value, dict):
            return "，".join(f"{k}：{v}" for k, v in value.items() if str(v).strip())
        return str(value or "")
    return CharaCardV2(
        spec="chara_card_v2",
        data=CharacterData(
            name=_field("name") or "未命名",
            description=_field("description"),
            personality=_field("personality"),
            scenario=_field("scenario"),
            first_mes=_field("first_mes"),
            mes_example=_field("mes_example"),
            system_prompt=_field("system_prompt"),
            creator_notes=_field("creator_notes"),
        ),
    )
def _validate_card_or_400(char_data: dict[str, Any]) -> None:
    from shisi.character.validator import ValidationError, validate_card_strict
    try:
        validate_card_strict(_to_validatable_card(char_data))
    except ValidationError as e:
        raise HTTPException(
            status_code=400,
            detail="角色卡未通过安全校验: " + "；".join(e.errors),
        ) from e
def _enforce_byok_for_generation(principal: AuthPrincipal | None) -> None:
    from api.byok import ensure_user_has_key
    orch = deps.orch
    component = (
        (getattr(orch, "components", None) or {}).get("config") if orch is not None else None
    )
    llm_cfg = getattr(getattr(component, "config", None), "llm", None)
    user = principal.user if isinstance(principal, AuthPrincipal) else None
    ensure_user_has_key(user, llm_cfg)
@router.get("/characters")
async def list_characters(
    user_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db: AsyncSession = Depends(get_db),
):
    characters = [
        _builtin_default_card(),
        *(c for c in _list_all_characters() if card_access_allowed(c, principal)),
    ]
    if user_id:
        characters = [c for c in characters if c.get("user_id") == user_id]
    if search:
        search_lower = search.lower()
        characters = [
            c
            for c in characters
            if search_lower in c.get("name", "").lower()
            or search_lower in c.get("description", "").lower()
        ]
    if isinstance(principal, AuthPrincipal):
        active_id = await _personal_active_character_id(db, principal.user_id)
        characters = _overlay_personal_activation(characters, active_id)
        from utils import character_overrides
        characters = [
            character_overrides.apply(principal.user_id, str(c.get("id") or ""), c) or c
            for c in characters
        ]
    return {"characters": characters, "total": len(characters)}
@router.post("/characters", status_code=201)
async def create_character(
    req: UnifiedCharacterCreate,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
):
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="角色名称不能为空")
    data = _build_character_data(
        name=req.name,
        description=req.description,
        personality=req.personality,
        speaking_style=req.speaking_style,
        catchphrases=req.catchphrases,
        core_anchors=req.core_anchors,
        user_id=_owner_for_write(principal, req.user_id),
    )
    _validate_card_or_400(data)
    if not _save_character(data["id"], data):
        raise HTTPException(status_code=500, detail="保存角色失败")
    _schedule_character_crawl(data["id"], data["name"], data)
    logger.info("角色已创建: %s (%s) owner=%s", data["name"], data["id"], data["user_id"])
    return {"id": data["id"], "name": data["name"], "status": "created"}
@router.get("/characters/{character_id}")
async def get_character(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict[str, Any] = Depends(require_character_access),
    db: AsyncSession = Depends(get_db),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if data.get("schema_version", 0) < 1:
        data["schema_version"] = 1
        if "personality" not in data:
            data["personality"] = {}
        if "speaking_style" not in data:
            data["speaking_style"] = {}
        if "core_anchors" not in data:
            data["core_anchors"] = []
        _save_character(character_id, data)
    if isinstance(principal, AuthPrincipal):
        from utils import character_overrides
        data = character_overrides.apply(principal.user_id, character_id, data) or data
        active_id = await _personal_active_character_id(db, principal.user_id)
        _overlay_personal_activation([data], active_id)
    try:
        voice_mgr = CharacterVoiceManager()
        voice_config = voice_mgr.get_voice_config(character_id)
        if voice_config:
            data["voice_config"] = voice_config
    except Exception as e:
        logger.debug("获取角色音色配置失败: %s", e)
    return data
def _invalidate_knowledge_index(character_id: str) -> None:
    try:
        svc = get_knowledge_service()
        raw = _load_character(character_id)
        if raw is None:
            svc.forget(character_id)
            logger.info("角色卡已不存在，知识索引与源存储已清理: %s", character_id)
            return
        count, changed = svc.refresh_card_source(character_id, raw=raw)
        logger.info("知识 card 来源已刷新（%d 块, changed=%s），外部来源保留: %s",
                    count, changed, character_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("知识索引刷新失败（非阻塞）: %s", e)
@router.put("/characters/{character_id}")
async def update_character(
    character_id: str,
    req: UnifiedCharacterUpdate,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if isinstance(principal, AuthPrincipal) and not card_write_allowed(data, principal):
        from utils import character_overrides
        patch: dict[str, Any] = {}
        for key in ("name", "description", "personality", "speaking_style", "core_anchors"):
            value = getattr(req, key, None)
            if value is not None:
                patch[key] = value
        if req.catchphrases is not None:
            patch["speaking_style"] = {
                **(patch.get("speaking_style") or {}),
                "catchphrases": req.catchphrases,
            }
        try:
            character_overrides.write(principal.user_id, character_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "updated", "character_id": character_id, "scope": "personal"}
    if req.name is not None:
        data["name"] = req.name
    if req.description is not None:
        data["description"] = req.description
    if req.personality is not None:
        existing = data.get("personality", {})
        existing.update(req.personality)
        data["personality"] = existing
    if req.speaking_style is not None:
        existing = data.get("speaking_style", {})
        existing.update(req.speaking_style)
        data["speaking_style"] = existing
    if req.catchphrases is not None:
        style = data.get("speaking_style", {})
        style["catchphrases"] = req.catchphrases
        data["speaking_style"] = style
    if req.core_anchors is not None:
        data["core_anchors"] = req.core_anchors
    data["updated_at"] = datetime.now(tz=timezone.utc).isoformat()
    data["version"] = data.get("version", 1) + 1
    _validate_card_or_400(data)
    if not _save_character(character_id, data):
        raise HTTPException(status_code=500, detail="保存角色失败")
    if deps.orch and hasattr(deps.orch, "invalidate_character_persona_cache"):
        deps.orch.invalidate_character_persona_cache(character_id)
    _invalidate_knowledge_index(character_id)
    return {"status": "updated", "character_id": character_id}
@router.delete("/characters/{character_id}")
async def delete_character(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_write),
    db: AsyncSession = Depends(get_db),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if not _delete_character_file(character_id):
        raise HTTPException(status_code=500, detail="删除角色失败")
    _invalidate_knowledge_index(character_id)
    from sqlalchemy import delete as _delete
    from sqlalchemy import update as _update

    from api.database import (
        CharacterAchievement,
        UserActiveCharacter,
        WechatBinding,
        WechatPeerPreference,
    )
    receipt: dict[str, int] = {}
    receipt["achievements"] = int((await db.execute(
        _delete(CharacterAchievement).where(
            CharacterAchievement.character_id == character_id
        )
    )).rowcount or 0)
    receipt["active_rows_reset"] = int((await db.execute(
        _update(UserActiveCharacter)
        .where(UserActiveCharacter.character_id == character_id)
        .values(character_id="default")
    )).rowcount or 0)
    receipt["binding_refs_reset"] = int((await db.execute(
        _update(WechatBinding)
        .where(WechatBinding.character_card_id == character_id)
        .values(character_card_id="default")
    )).rowcount or 0)
    receipt["peer_pref_refs_reset"] = int((await db.execute(
        _update(WechatPeerPreference)
        .where(WechatPeerPreference.character_card_id == character_id)
        .values(character_card_id="default")
    )).rowcount or 0)
    await db.commit()
    try:
        from shisi.memory.legacy.vector_memory import VectorMemory
        vm = VectorMemory()
        removed = vm.purge_owner_data([], [], character_ids=[character_id])
        receipt["vector_docs"] = int(sum(removed.values()))
    except Exception as e:  # noqa: BLE001
        logger.warning("向量 character_id 派生清理失败（非阻塞）: %s", e)
    try:
        if CharacterVoiceManager().unbind_voice(character_id):
            receipt["voice_unbound"] = 1
    except Exception as e:  # noqa: BLE001
        logger.warning("音色绑定解绑失败（非阻塞）: %s", e)
    if deps.orch and hasattr(deps.orch, "invalidate_character_persona_cache"):
        deps.orch.invalidate_character_persona_cache(character_id)
    logger.info("角色已删除: %s (%s) receipt=%s", data.get("name", ""), character_id, receipt)
    return {"status": "deleted", "character_id": character_id, "receipt": receipt}
async def _optional_user_id(request: Request) -> int | None:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        payload = verify_token(auth[len("Bearer "):], expected_type="access")
        sub = payload.get("sub")
        return int(sub) if sub is not None else None
    except Exception:  # noqa: BLE001
        return None
@router.post("/characters/{character_id}/activate")
async def activate_character(
    character_id: str,
    request: Request,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict[str, Any] = Depends(require_character_access),
    db: AsyncSession = Depends(get_db),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if principal is not None:
        result = await db.execute(
            select(UserActiveCharacter).where(
                UserActiveCharacter.user_id == principal.user_id
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            db.add(
                UserActiveCharacter(
                    user_id=principal.user_id, character_id=character_id
                )
            )
        else:
            row.character_id = character_id
        await db.commit()
        active_owner_id = str(principal.user_id)
        logger.info(
            "用户 %s 激活角色 %s（个人选择，未改动卡片全局 is_active）",
            principal.user_id, character_id,
        )
    else:
        for c in _list_all_characters(normalize=False):
            if c.get("id") != character_id and c.get("is_active"):
                c["is_active"] = False
                _save_character(c["id"], c)
        data["is_active"] = True
        data["updated_at"] = datetime.now(tz=timezone.utc).isoformat()
        if not _save_character(character_id, data):
            raise HTTPException(status_code=500, detail="激活角色失败")
        active_owner_id = str(data.get("user_id") or "default")
    if deps.gf and hasattr(deps.gf, "set_user_character"):
        deps.gf.set_user_character(active_owner_id, character_id)
        logger.info("角色激活已同步到女友管理器: %s → %s", active_owner_id, character_id)
    _invalidate_knowledge_index(character_id)
    web_user_id = principal.user_id if principal is not None else await _optional_user_id(request)
    if web_user_id is not None:
        result = await db.execute(
            select(WechatBinding).where(WechatBinding.user_id == web_user_id)
        )
        bindings = result.scalars().all()
        if bindings:
            for b in bindings:
                b.character_card_id = character_id
            await db.commit()
            gf = deps.gf
            if gf:
                for b in bindings:
                    await gf.upsert_binding(b.wxid, {
                        "wxid": b.wxid,
                        "character_card_id": character_id,
                    })
            logger.info(
                "角色激活已同步 %d 条微信绑定（user=%s → 角色 %s）",
                len(bindings), web_user_id, character_id,
            )
        try:
            from wechat_direct.channel_paths import scanner_ids_for_user
            scanner_ids = scanner_ids_for_user(int(web_user_id))
        except Exception as e:  # noqa: BLE001
            logger.warning("读取通道扫码人失败（忽略）user=%s: %s", web_user_id, e)
            scanner_ids = []
        for wxid in scanner_ids:
            srow = await db.execute(
                select(WechatBinding).where(
                    WechatBinding.user_id == web_user_id,
                    WechatBinding.wxid == wxid,
                )
            )
            sb = srow.scalar_one_or_none()
            if sb is None:
                db.add(
                    WechatBinding(
                        user_id=web_user_id, wxid=wxid,
                        character_card_id=character_id,
                    )
                )
            else:
                sb.character_card_id = character_id
        if scanner_ids:
            await db.commit()
            gf2 = deps.gf
            if gf2:
                for wxid in scanner_ids:
                    await gf2.upsert_binding(wxid, {
                        "wxid": wxid,
                        "character_card_id": character_id,
                    })
                    with contextlib.suppress(Exception):
                        gf2.set_user_character(f"{int(web_user_id)}:{wxid}", character_id)
            logger.info(
                "角色激活已同步 %d 个通道扫码人绑定（user=%s → 角色 %s）",
                len(scanner_ids), web_user_id, character_id,
            )
    return {"status": "activated", "character_id": character_id}
@router.post("/characters/deactivate")
async def deactivate_character(
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    db: AsyncSession = Depends(get_db),
):
    if principal is not None:
        user_id = int(principal.user_id)
        rows = await db.execute(
            select(WechatBinding.wxid).where(WechatBinding.user_id == user_id)
        )
        wxids = [str(r[0]) for r in rows.all() if r[0]]
        await db.execute(
            delete(UserActiveCharacter).where(UserActiveCharacter.user_id == user_id)
        )
        if wxids:
            await db.execute(
                update(WechatBinding)
                .where(WechatBinding.user_id == user_id)
                .values(character_card_id=BUILTIN_CHARACTER_ID)
            )
        await db.commit()
        gf = deps.gf
        if gf is not None:
            with contextlib.suppress(Exception):
                gf.set_user_character(str(user_id), BUILTIN_CHARACTER_ID)
            if hasattr(gf, "upsert_binding"):
                for wxid in wxids:
                    with contextlib.suppress(Exception):
                        await gf.upsert_binding(
                            wxid,
                            {"wxid": wxid, "character_card_id": BUILTIN_CHARACTER_ID},
                        )
                    with contextlib.suppress(Exception):
                        gf.set_user_character(f"{user_id}:{wxid}", BUILTIN_CHARACTER_ID)
        logger.info(
            "用户 %s 恢复默认人设（内置 %s）；复位绑定 %d 条",
            user_id, BUILTIN_CHARACTER_ID, len(wxids),
        )
        return {"status": "reset", "character_id": BUILTIN_CHARACTER_ID}
    reset_ids: list[str] = []
    for card in _list_all_characters(normalize=False):
        if card.get("is_active"):
            card["is_active"] = False
            if _save_character(card["id"], card):
                reset_ids.append(str(card.get("id")))
    logger.info("机器面恢复默认人设：已清除 %d 张卡的全局 is_active", len(reset_ids))
    return {
        "status": "reset",
        "character_id": BUILTIN_CHARACTER_ID,
        "reset_cards": reset_ids,
    }
@router.get("/characters/{character_id}/persona")
async def get_character_persona(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if isinstance(principal, AuthPrincipal):
        from utils import character_overrides
        data = character_overrides.apply(principal.user_id, character_id, data) or data
    try:
        card = PersonaCardV3.from_dict(data)
        persona_data = {
            "name": card.name,
            "personality": card.personality.to_dict(),
            "speaking_style": card.speaking_style.to_dict(),
            "core_anchors": card.get_default_anchors(),
        }
    except Exception:
        persona_data = {
            "name": data.get("name", ""),
            "personality": data.get("personality", {}),
            "speaking_style": data.get("speaking_style", {}),
            "core_anchors": data.get("core_anchors", []),
        }
    return persona_data
@router.put("/characters/{character_id}/persona")
async def update_character_persona(
    character_id: str,
    req: PersonaUpdate,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if isinstance(principal, AuthPrincipal) and not card_write_allowed(data, principal):
        from utils import character_overrides
        patch: dict[str, Any] = {}
        if req.personality is not None:
            patch["personality"] = req.personality
        if req.speaking_style is not None:
            patch["speaking_style"] = req.speaking_style
        if req.catchphrases is not None:
            patch["speaking_style"] = {
                **(patch.get("speaking_style") or {}),
                "catchphrases": req.catchphrases,
            }
        if req.core_anchors is not None:
            patch["core_anchors"] = req.core_anchors
        try:
            character_overrides.write(principal.user_id, character_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "updated", "character_id": character_id, "scope": "personal"}
    if req.personality is not None:
        existing = data.get("personality", {})
        existing.update(req.personality)
        data["personality"] = existing
    if req.speaking_style is not None:
        existing = data.get("speaking_style", {})
        existing.update(req.speaking_style)
        data["speaking_style"] = existing
    if req.catchphrases is not None:
        style = data.get("speaking_style", {})
        style["catchphrases"] = req.catchphrases
        data["speaking_style"] = style
    if req.core_anchors is not None:
        data["core_anchors"] = req.core_anchors
    data["updated_at"] = datetime.now(tz=timezone.utc).isoformat()
    if not _save_character(character_id, data):
        raise HTTPException(status_code=500, detail="保存人设失败")
    if deps.orch and hasattr(deps.orch, "invalidate_character_persona_cache"):
        deps.orch.invalidate_character_persona_cache(character_id)
    _invalidate_knowledge_index(character_id)
    return {"status": "updated", "character_id": character_id}
@router.post("/characters/import", status_code=201)
async def import_character(
    file: UploadFile = File(...),  # noqa: B008
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="缺少文件名")
    suffix = file.filename.lower().rsplit(".", 1)[-1] if "." in file.filename else ""
    if suffix not in ("json", "png"):
        raise HTTPException(status_code=400, detail="仅支持 .json 或 .png 文件")
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件大小超过 10MB 限制")
    if suffix == "png":
        try:
            from shisi.character.png_codec import PNGCodecError, extract_card_from_png
        except ImportError as e:
            raise HTTPException(status_code=500, detail=f"Pillow 未安装: {e}") from e
        try:
            data = extract_card_from_png(content)
        except PNGCodecError as e:
            raise HTTPException(status_code=400, detail=f"PNG 角色卡解析失败: {e}") from e
    else:
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="无效的 JSON 文件") from None
    normalized = normalize_character_card(data)
    name = str(normalized.get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=400, detail="角色名称不能为空")
    character_id = sanitize_id(str(data.get("id", ""))) or str(uuid.uuid4())[:8]
    if _load_character(character_id) is not None:
        character_id = str(uuid.uuid4())[:8]
    now = datetime.now(tz=timezone.utc).isoformat()
    char_data = {
        **normalized,
        "id": character_id,
        "name": name,
        "description": normalized.get("description", ""),
        "schema_version": normalized.get("schema_version", 1),
        "personality": normalized.get("personality", {}),
        "speaking_style": normalized.get("speaking_style", {}),
        "core_anchors": normalized.get("core_anchors", []),
        "user_id": _owner_for_write(principal, normalized.get("user_id")),
        "is_active": False,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }
    _validate_card_or_400(char_data)
    if not _save_character(character_id, char_data):
        raise HTTPException(status_code=500, detail="保存角色失败")
    _schedule_character_crawl(character_id, name, char_data)
    logger.info("角色已导入: %s (%s)", name, character_id)
    return {"id": character_id, "name": name, "status": "imported"}
@router.get("/characters/{character_id}/export")
async def export_character(
    character_id: str,
    format: str = Query("json", pattern="^(json|png)$", description="导出格式: json 或 png"),
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if format == "png":
        try:
            from shisi.character.png_codec import PNGCodecError, embed_card_to_png
        except ImportError as e:
            raise HTTPException(status_code=500, detail=f"Pillow 未安装: {e}") from e
        try:
            png_bytes = embed_card_to_png(data)
        except PNGCodecError as e:
            raise HTTPException(status_code=500, detail=f"PNG 生成失败: {e}") from e
        safe_name = re.sub(r'[^\w\u4e00-\u9fff]', '_', data.get("name", character_id)).strip('_')[:50]
        filename = f"{safe_name or character_id}.png"
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return JSONResponse(content=data, media_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="character-{character_id}.json"',
    })
@router.get("/presets")
async def list_presets(
    _auth: bool = Security(verify_api_key_dep),
):
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    index_path = PRESETS_DIR / "_index.json"
    if index_path.exists():
        try:
            with open(index_path, encoding="utf-8") as fh:
                index_data = json.load(fh)
            return {"presets": index_data, "total": len(index_data)}
        except Exception as e:
            logger.debug("index file read failed: %s", e)
    presets = []
    for f in sorted(PRESETS_DIR.glob("*.json")):
        if f.name.startswith("_"):
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            d = data.get("data", {})
            presets.append({
                "id": f.stem,
                "name": d.get("name", ""),
                "description": (d.get("description", "") or "")[:500],
                "tags": d.get("tags", []),
                "has_first_mes": bool(d.get("first_mes")),
            })
        except Exception as e:
            logger.debug("读取预设失败 %s: %s", f.name, e)
    return {"presets": presets, "total": len(presets)}
@router.get("/presets/{preset_id}")
async def get_preset(
    preset_id: str,
    _auth: bool = Security(verify_api_key_dep),
):
    safe_id = re.sub(r'[^\w\u4e00-\u9fff\-]', '', preset_id)
    preset_path = PRESETS_DIR / f"{safe_id}.json"
    if not preset_path.exists():
        raise HTTPException(status_code=404, detail=f"预设不存在: {preset_id}")
    try:
        with open(preset_path, encoding="utf-8") as f:
            card = json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail="读取预设失败") from e
    d = card.get("data", {})
    tags = d.get("tags", [])
    personality_text = d.get("personality", "") or ""
    extracted_anchors = []
    if personality_text and not tags:
        for sep in ["、", "，", ",", "；", ";", " "]:
            if sep in personality_text:
                parts = [p.strip() for p in personality_text.split(sep) if len(p.strip()) > 1]
                if len(parts) >= 2:
                    extracted_anchors = parts[:8]
                    break
    preset_response = {
        "preset_id": safe_id,
        "name": d.get("name", ""),
        "description": d.get("description", "") or "",
        "personality_text": personality_text,
        "scenario": d.get("scenario", "") or "",
        "first_mes": d.get("first_mes", "") or "",
        "alternate_greetings": d.get("alternate_greetings", []),
        "tags": tags,
        "anchors": tags[:8] if tags else (extracted_anchors if extracted_anchors else []),
        "personality": {
            "warmth": 0.6,
            "playfulness": 0.5,
            "independence": 0.5,
            "jealousy": 0.3,
            "stubbornness": 0.4,
        },
        "speakingStyle": {
            "formality": 0.5,
            "expressiveness": 0.5,
            "humor": 0.5,
            "directness": 0.5,
        },
    }
    return preset_response
MEMORY_FACTS_DIR = project_path("data", "character_memory")
@router.get("/characters/{character_id}/memory/facts")
async def list_memory_facts(
    request: Request,
    character_id: str,
    category: str | None = Query(default=None),
    limit: int = Query(default=500, le=500),
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    from api.routers import misc_routes
    orch = deps.orch
    mem = getattr(orch, "_memory", None) if orch is not None else None
    if mem is None:
        return {"facts": [], "total": 0}
    prefix = misc_routes._memory_scope_prefix(request)
    if prefix is None:
        rows = mem.semantic.get_facts(category, limit=limit)
    else:
        sm = getattr(mem, "structured_memory", None)
        rows = sm.get_facts(category, limit=limit, owner_prefix=prefix) if sm else []
    facts = []
    for row in rows:
        item = dict(row)
        for key in ("created_at", "updated_at", "last_seen_at"):
            if item.get(key):
                item[key] = to_api_utc(item[key])
        facts.append(item)
    return {"facts": facts, "total": len(facts)}
_FACT_SURFACE_GONE = (
    "角色维度的事实读写面已作废：旧实现只写 data/character_memory 的 JSON，"
    "生成侧从不读取它——返回「created/deleted」即谎报，写入的事实下一轮"
    "对话不会出现，删除也拦不住真记忆的复现。事实唯一写权威：会话内 "
    "remember_facts / forget_facts → ShisiMemoryService 统一入口"
    "（fact_id/action/来源水位真实回执，迟到重放不复活、新一轮重述可重记）。"
)
@router.post("/characters/{character_id}/memory/facts", status_code=201)
async def add_memory_fact(
    character_id: str,
    req: MemoryFactCreate,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    raise HTTPException(status_code=410, detail=_FACT_SURFACE_GONE)
@router.delete("/characters/{character_id}/memory/facts/{fact_id}")
async def delete_memory_fact(
    character_id: str,
    fact_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    raise HTTPException(status_code=410, detail=_FACT_SURFACE_GONE)
@router.delete("/characters/{character_id}/memory")
async def clear_memory(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    raise HTTPException(status_code=410, detail=_FACT_SURFACE_GONE)
def _character_generation_prompt(description: str, archetype: str) -> str:
    return (
        "根据以下角色描述，生成一份完整的人设卡 JSON。\n\n"
        f"角色描述：{description}\n"
        f"性格类型：{archetype}\n\n"
        "请按以下 JSON 格式回复（仅返回 JSON，不要额外文字）：\n"
        '{"name":"角色名","description":"角色概述","personality":{"warmth":0.0,'
        '"playfulness":0.0,"independence":0.0,"jealousy":0.0,"stubbornness":0.0,'
        '"creativity":0.0},"speaking_style":{"formality":0.0,"expressiveness":0.0,'
        '"humor":0.0,"directness":0.0,"emoji_freq":0.0,"catchphrases":["..."]},'
        '"core_anchors":["..."],"catchphrases":["..."],'
        '"behavior_patterns":[{"trigger":"触发情境","behavior":"这个角色的做法",'
        '"why":"动机"}],"honesty_boundary":"不知道的事怎么处理"}\n\n'
        "behavior_patterns / honesty_boundary 的硬要求（与渲染侧共用同一套上限，"
        "超出会被截断）：\n"
        "1. behavior_patterns 写 3–7 条，至少覆盖 3 个不同场景"
        "（如被夸奖、被追问私事、被要求做不想做的事）；\n"
        "2. 每条三字段都要有：trigger ≤12 字、behavior ≤16 字、why ≤6 字；\n"
        "3. behavior 写「怎么做」（动作/态度），不写台词原文，"
        "不写其他角色的名字或口头禅；\n"
        "4. 禁止括号、星号与舞台指示（如「（沉默）」「*叹气*」）；\n"
        "5. honesty_boundary ≤60 字，写遇到不知道、不记得、没做过的事时怎么办"
        "（不编造、不假装记得，用自然的话带过）。"
    )
def _normalize_distilled_persona_fields(persona_data: dict[str, Any]) -> dict[str, Any]:
    raw_patterns = persona_data.get("behavior_patterns")
    patterns = normalize_behavior_patterns(raw_patterns)
    if patterns:
        persona_data["behavior_patterns"] = patterns
    else:
        persona_data.pop("behavior_patterns", None)
    boundary = sanitize_honesty_boundary(persona_data.get("honesty_boundary"))
    if boundary:
        persona_data["honesty_boundary"] = boundary
    else:
        persona_data.pop("honesty_boundary", None)
    raw_count = (
        len(raw_patterns) if isinstance(raw_patterns, (list, tuple))
        else 1 if raw_patterns else 0
    )
    if raw_count != len(patterns):
        logger.info("行为蒸馏条目已规范化: %d → %d 条", raw_count, len(patterns))
    return persona_data
async def _generate_persona_preview(req: CharacterGenerateRequest) -> dict[str, Any]:
    if not req.description.strip():
        raise HTTPException(status_code=400, detail="描述不能为空")
    try:
        from llm_provider import get_llm
        llm = get_llm()
    except Exception:
        raise HTTPException(status_code=503, detail="LLM 不可用，无法生成人设") from None
    prompt = _character_generation_prompt(req.description, req.archetype)
    try:
        if hasattr(llm, "chat"):
            response = await llm.chat(query=prompt, max_tokens=1536, temperature=0.7)
        elif hasattr(llm, "chat_sync"):
            response = await asyncio.to_thread(
                llm.chat_sync,
                query=prompt,
                max_tokens=1536,
                temperature=0.7,
            )
        else:
            raise RuntimeError("LLM 未提供 chat 接口")
        json_match = re.search(r"\{.*\}", str(response), re.DOTALL)
        if not json_match:
            raise ValueError("LLM 返回中没有 JSON 对象")
        persona_data = json.loads(json_match.group())
        if not isinstance(persona_data, dict):
            raise ValueError("LLM 返回的人设不是对象")
        return persona_data
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("AI 人设预览生成失败")
        raise HTTPException(status_code=502, detail="LLM 返回格式异常，无法解析人设") from e
@router.post("/characters/preview-from-description", response_model=CharacterPreviewResponse)
async def preview_character_from_description(
    req: CharacterGenerateRequest,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
):
    _enforce_byok_for_generation(principal)
    persona_data = await _generate_persona_preview(req)
    name = sanitize_character_name(str(persona_data.get("name") or "新角色"))
    persona_data["name"] = name
    _normalize_distilled_persona_fields(persona_data)
    return {
        "reply": f"我整理出了「{name}」的人设草案，你可以继续描述来覆盖这份预览。",
        "persona": persona_data,
    }
@router.post("/characters/generate-from-description", status_code=201)
async def generate_character_from_description(
    req: CharacterGenerateRequest,
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Security(get_optional_principal),
):
    _enforce_byok_for_generation(principal)
    persona_data = await _generate_persona_preview(req)
    _normalize_distilled_persona_fields(persona_data)
    catchphrases = persona_data.pop("catchphrases", [])
    data = _build_character_data(
        name=persona_data.get("name", "新角色"),
        description=persona_data.get("description", req.description),
        personality=persona_data.get("personality", {}),
        speaking_style=persona_data.get("speaking_style", {}),
        catchphrases=catchphrases,
        core_anchors=persona_data.get("core_anchors", []),
        user_id=_owner_for_write(principal, req.user_id),
        behavior_patterns=persona_data.get("behavior_patterns"),
        honesty_boundary=persona_data.get("honesty_boundary"),
    )
    if not _save_character(data["id"], data):
        raise HTTPException(status_code=500, detail="保存角色失败")
    _schedule_character_crawl(data["id"], data["name"], data)
    logger.info("AI 角色已生成: %s (%s)", data["name"], data["id"])
    return {
        "id": data["id"],
        "name": data["name"],
        "status": "created",
        "persona": persona_data,
    }
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t")
def _csv_safe_cell(value: Any) -> str:
    text = str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text
@router.get("/characters/{character_id}/chat/export")
async def export_chat(
    character_id: str,
    format: str = Query(default="json", pattern=r"^(json|csv)$"),
    limit: int = Query(default=200, ge=1, le=1000),
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    data = _owned or _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    session_id = data.get("user_id", "default")
    orch = deps.orch
    messages = []
    if orch and orch._memory:
        sm = getattr(orch._memory, "structured_memory", None) or getattr(orch._memory, "_sm", None)
        if sm and hasattr(sm, "get_connection"):
            try:
                with sm.get_connection() as conn:
                    rows = conn.execute(
                        "SELECT role, content, emotion_tag, created_at FROM chat_history "
                        "WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
                        (session_id, limit),
                    ).fetchall()
                    messages = [dict(r) for r in rows][::-1]
            except Exception as e:
                logger.warning("查询聊天记录失败: %s", e)
    for _m in messages:
        _m["created_at"] = to_api_utc(_m.get("created_at")) or _m.get("created_at")
    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["role", "content", "emotion", "created_at"])
        for m in messages:
            writer.writerow([
                _csv_safe_cell(m.get("role", "")),
                _csv_safe_cell(m.get("content", "")),
                _csv_safe_cell(m.get("emotion_tag", "")),
                _csv_safe_cell(m.get("created_at", "")),
            ])
        output.seek(0)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="chat-{character_id}.csv"'},
        )
    return JSONResponse(
        content={"character_id": character_id, "character_name": data.get("name", ""),
                 "total": len(messages), "messages": messages},
        headers={"Content-Disposition": f'attachment; filename="chat-{character_id}.json"'},
    )
@router.get("/characters/{character_id}/achievements")
async def list_achievements(
    character_id: str,
    db: AsyncSession = Depends(get_db),
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_access),
):
    from api.achievement_engine import recalculate_achievements
    items = await recalculate_achievements(db, sanitize_id(character_id))
    unlocked = sum(1 for i in items if i["unlocked"])
    return {"character_id": character_id, "achievements": items, "unlocked_count": unlocked, "total": len(items)}
@router.post("/characters/{character_id}/achievements/recalculate")
async def recalculate_achievements_endpoint(
    character_id: str,
    db: AsyncSession = Depends(get_db),
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict[str, Any] = Depends(require_character_write),
):
    from api.achievement_engine import recalculate_achievements
    items = await recalculate_achievements(db, sanitize_id(character_id))
    unlocked = sum(1 for i in items if i["unlocked"])
    return {"character_id": character_id, "recalculated": True, "unlocked_count": unlocked, "total": len(items)}
