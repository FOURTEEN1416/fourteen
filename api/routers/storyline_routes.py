from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel

from api.auth import verify_api_key_dep
from api.routers.character_routes import (
    _load_character,
    _save_character,
    require_character_access,
)
from shisi.storyline.config import StorylineConfig
from shisi.storyline.detector import StorylineDetector
from shisi.storyline.engine import get_storyline_engine
from utils.character_resolver import is_builtin

logger = logging.getLogger("api.storyline_routes")
router = APIRouter(prefix="/api/characters", tags=["storyline"])
def _ensure_not_builtin(character_id: str) -> None:
    if is_builtin(character_id):
        raise HTTPException(
            status_code=400,
            detail="内置默认人设（十四）没有独立剧情线配置；先激活一个角色卡再试",
        )
CHAT_AFFECTING = False
class StorylineConfigRequest(BaseModel):
    enabled: bool = False
    time_per_turn: int = 10
    max_duration_minutes: int = 10080
    stages: list[dict[str, Any]] = []
    ending: dict[str, Any] = {}
@router.get("/{character_id}/storyline")
async def get_storyline_config(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    _ensure_not_builtin(character_id)
    data = _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    config_data = data.get("storyline_config")
    if not config_data:
        return {"enabled": False, "configured": False, "affects_chat": CHAT_AFFECTING}
    state_data = data.get("storyline_state")
    if state_data:
        engine = get_storyline_engine()
        engine.set_state_from_dict(character_id, state_data)
    return {
        "enabled": config_data.get("enabled", False),
        "configured": True,
        "config": config_data,
        "affects_chat": CHAT_AFFECTING,
    }
@router.put("/{character_id}/storyline")
async def update_storyline_config(
    character_id: str,
    req: StorylineConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    _ensure_not_builtin(character_id)
    data = _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    stages = []
    for s in req.stages:
        timing = s.get("timing", {})
        stages.append({
            "name": s.get("name", ""),
            "display_name": s.get("display_name", ""),
            "timing": {
                "start_minutes": timing.get("start_minutes", 0),
                "end_minutes": timing.get("end_minutes", 1440),
            },
            "style_rules": s.get("style_rules", []),
            "behavior_rules": s.get("behavior_rules", []),
            "dialogue_notes": s.get("dialogue_notes", ""),
            "transition_message": s.get("transition_message", ""),
        })
    config_data = {
        "enabled": req.enabled,
        "time_per_turn": req.time_per_turn,
        "time_unit_label": "分钟",
        "max_duration_minutes": req.max_duration_minutes,
        "start_day": 1,
        "start_hour": 0,
        "start_minute": 0,
        "stages": stages,
        "ending": {
            "type": req.ending.get("type", "memory_cabinet"),
            "final_dialogue": req.ending.get("final_dialogue", ""),
            "narrative": req.ending.get("narrative", ""),
            "memorial_items": req.ending.get("memorial_items", []),
            "blank_after_end": req.ending.get("blank_after_end", True),
        },
        "auto_detected": False,
        "detection_confidence": 0.0,
    }
    data["storyline_config"] = config_data
    data["updated_at"] = datetime.now(tz=timezone.utc).isoformat()
    if not _save_character(character_id, data):
        raise HTTPException(status_code=500, detail="保存剧情线配置失败")
    config = StorylineConfig.from_dict(config_data)
    engine = get_storyline_engine()
    engine.set_config(character_id, config)
    existing_state = data.get("storyline_state")
    if existing_state and not req.enabled:
        data.pop("storyline_state", None)
        _save_character(character_id, data)
    elif existing_state:
        engine.set_state_from_dict(character_id, existing_state)
    return {
        "status": "updated",
        "character_id": character_id,
        "affects_chat": CHAT_AFFECTING,
    }
@router.delete("/{character_id}/storyline")
async def delete_storyline_config(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    _ensure_not_builtin(character_id)
    data = _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    data.pop("storyline_config", None)
    data.pop("storyline_state", None)
    _save_character(character_id, data)
    engine = get_storyline_engine()
    engine.remove_config(character_id)
    return {"status": "deleted", "character_id": character_id}
@router.post("/{character_id}/storyline/detect")
async def detect_storyline(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    _ensure_not_builtin(character_id)
    data = _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    search_text = " ".join([
        data.get("description", ""),
        str(data.get("personality", "")),
        str(data.get("core_anchors", "")),
    ])
    result = StorylineDetector.detect_from_text(search_text)
    return {
        "has_storyline": result.has_storyline,
        "confidence": result.confidence,
        "matched_patterns": result.matched_patterns,
        "suggested": result.suggested_config.to_dict() if result.suggested_config else None,
    }
