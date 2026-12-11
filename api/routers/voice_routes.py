from __future__ import annotations

import copy
import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.responses import Response
from pydantic import BaseModel

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal
from api.deps import deps
from api.routers.character_routes import (
    require_character_access,
    require_character_write,
)
from shisi.voice.character_voice import effective_voice_ids
from voice.mimo_tts_provider import MiMoTTSProvider
from voice.voice_catalog import (
    VOICE_OWNER_DENIED,
    denied_voice_owner,
    get_voice_catalog,
    presets,
)

logger = logging.getLogger("api.voice_routes")
router = APIRouter(prefix="/api", tags=["voice"])
_MAX_SYNTH_TEXT_LEN = 600
class _RateLimiter:
    def __init__(self, max_events: int, window_seconds: float = 60.0):
        self._max = max_events
        self._window = window_seconds
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
    def check(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, ()) if now - t < self._window]
            if len(hits) >= self._max:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True
    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
_VOICE_TEST_LIMITER = _RateLimiter(6)
def _limit_or_429(limiter: _RateLimiter, principal: AuthPrincipal | None) -> None:
    key = f"user:{principal.user_id}" if principal is not None else "machine"
    if not limiter.check(key):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
PitchField = str | float
class VoiceBindRequest(BaseModel):
    engine: str = "mimo-tts"
    speaker_name: str = ""
    rate: str = "+0%"
    pitch: PitchField = "0Hz"
    volume: str = "+0%"
    mimo_model: str | None = None
    voice_id: str | None = None
    speed: float | None = None
    extra_params: dict = {}
class VoiceUpdateRequest(BaseModel):
    engine: str | None = None
    speaker_name: str | None = None
    rate: str | None = None
    pitch: PitchField | None = None
    volume: str | None = None
    mimo_model: str | None = None
    voice_id: str | None = None
    speed: float | None = None
    extra_params: dict | None = None
class VoiceTestRequest(BaseModel):
    text: str = "你好，我是你的专属语音助手"
def _as_principal(candidate: Any) -> AuthPrincipal | None:
    return candidate if isinstance(candidate, AuthPrincipal) else None
def _reject_conflicting_extra_keys(extra_params: dict[str, Any] | None) -> None:
    if not isinstance(extra_params, dict):
        return
    for key in ("engine", "speaker_name", "character_id"):
        if key in extra_params:
            raise HTTPException(
                status_code=400,
                detail=f"extra_params 不允许包含保留字段名: {key}（请使用同名顶层字段）",
            )
def _assert_voice_owner(voice_ids: list[str], principal: AuthPrincipal | None) -> None:
    if principal is None:
        return
    for voice_id in voice_ids:
        if denied_voice_owner(
            voice_id,
            user_id=str(principal.user_id),
            is_admin=principal.role == "admin",
        ):
            raise HTTPException(status_code=403, detail=VOICE_OWNER_DENIED)
def _validate_contract(
    engine: str,
    mimo_model: str | None,
    voice_id: str | None,
) -> None:
    if engine != "mimo-tts":
        raise HTTPException(
            status_code=400,
            detail=f"未知引擎 {engine!r}：唯一引擎为 mimo-tts；mimo_model 才是模型名字段"
            f"（可选值 {MiMoTTSProvider.SUPPORTED_MODELS}）",
        )
    if mimo_model and mimo_model not in MiMoTTSProvider.SUPPORTED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 MiMo 模型: {mimo_model}，支持的模型: {MiMoTTSProvider.SUPPORTED_MODELS}",
        )
    if voice_id and not get_voice_catalog().is_known(voice_id):
        raise HTTPException(
            status_code=400,
            detail=f"未知音色 voice_id: {voice_id}——请先在语音工作台克隆/设计音色，"
                "或使用预设音色名（见 /api/voice/speakers）",
        )
def _bind_fields(req: VoiceBindRequest) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "rate": req.rate,
        "volume": req.volume,
        **req.extra_params,
    }
    fields["pitch"] = float(req.pitch) if isinstance(req.pitch, (int, float)) else req.pitch
    if req.mimo_model is not None:
        fields["mimo_model"] = req.mimo_model
    if req.voice_id is not None:
        fields["voice_id"] = req.voice_id
    if req.speed is not None:
        fields["speed"] = req.speed
    return fields
_MIMO_VOICES = [
    {**preset, "kind": "preset"} for preset in presets()
]
@router.get("/characters/{character_id}/voice")
async def get_character_voice(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_access),
):
    voice_mgr = deps.get_character_voice_manager()
    config = voice_mgr.get_voice_config(character_id)
    if config is None:
        return {"configured": False, "voice": None}
    return {"configured": True, "voice": config}
@router.post("/characters/{character_id}/voice")
async def bind_character_voice(
    character_id: str,
    req: VoiceBindRequest,
    _auth: bool = Security(verify_api_key_dep),
    _principal: AuthPrincipal | None = Depends(get_optional_principal),
    _owned: dict = Depends(require_character_write),
):
    _validate_contract(req.engine, req.mimo_model, req.voice_id)
    _reject_conflicting_extra_keys(req.extra_params)
    fields = _bind_fields(req)
    binding = {"engine": req.engine, "speaker_name": req.speaker_name, **fields}
    _assert_voice_owner(effective_voice_ids(binding), _as_principal(_principal))
    voice_mgr = deps.get_character_voice_manager()
    try:
        voice_mgr.bind_voice(
            character_id=character_id,
            engine=req.engine,
            speaker_name=req.speaker_name,
            **fields,
        )
        logger.info(
            "角色 %s 绑定音色: model=%s voice_id=%s speaker=%s",
            character_id, req.mimo_model, req.voice_id, req.speaker_name,
        )
        return {"status": "bound", "character_id": character_id, "engine": req.engine}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
@router.put("/characters/{character_id}/voice")
async def update_character_voice(
    character_id: str,
    req: VoiceUpdateRequest,
    _auth: bool = Security(verify_api_key_dep),
    _principal: AuthPrincipal | None = Depends(get_optional_principal),
    _owned: dict = Depends(require_character_write),
):
    _validate_contract(req.engine or "mimo-tts", req.mimo_model, req.voice_id)
    _reject_conflicting_extra_keys(req.extra_params)
    voice_mgr = deps.get_character_voice_manager()
    current = voice_mgr.get_voice_config(character_id)
    if current is None:
        raise HTTPException(status_code=404, detail="角色未配置音色，请先绑定")
    updated = copy.deepcopy(current)
    if req.engine is not None:
        updated["engine"] = req.engine
    if req.speaker_name is not None:
        updated["speaker_name"] = req.speaker_name
    if req.rate is not None:
        updated["rate"] = req.rate
    if req.pitch is not None:
        updated["pitch"] = float(req.pitch) if isinstance(req.pitch, (int, float)) else req.pitch
    if req.volume is not None:
        updated["volume"] = req.volume
    if req.mimo_model is not None:
        updated["mimo_model"] = req.mimo_model
    if req.voice_id is not None:
        updated["voice_id"] = req.voice_id
    if req.speed is not None:
        updated["speed"] = req.speed
    if req.extra_params is not None:
        extra = updated.get("extra_params", {})
        extra.update(req.extra_params)
        updated["extra_params"] = extra
    _assert_voice_owner(effective_voice_ids(updated), _as_principal(_principal))
    voice_mgr.bind_voice(
        character_id=character_id,
        engine=updated.get("engine", "mimo-tts"),
        speaker_name=updated.get("speaker_name", ""),
        **{k: v for k, v in updated.items() if k not in ("engine", "speaker_name")},
    )
    return {"status": "updated", "character_id": character_id}
@router.delete("/characters/{character_id}/voice")
async def unbind_character_voice(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict = Depends(require_character_write),
):
    voice_mgr = deps.get_character_voice_manager()
    ok = voice_mgr.unbind_voice(character_id)
    if not ok:
        raise HTTPException(status_code=404, detail="角色未配置音色")
    return {"status": "unbound", "character_id": character_id}
@router.get("/voice/speakers")
async def list_speakers(
    _auth: bool = Security(verify_api_key_dep),
    _principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    principal = _as_principal(_principal)
    is_admin = principal is None or principal.role == "admin"
    my_key = str(principal.user_id) if principal is not None else ""
    custom = [
        {
            "name": entry["voice_id"],
            "display_name": entry.get("name") or entry["voice_id"],
            "description": entry.get("description", ""),
            "kind": entry.get("kind", "custom"),
            "model": entry.get("model", ""),
            "voice_id": entry["voice_id"],
        }
        for entry in get_voice_catalog().list()
        if is_admin or not entry.get("owner") or entry.get("owner") == my_key
    ]
    speakers = [dict(v) for v in _MIMO_VOICES] + custom
    return {
        "engine": "mimo-tts",
        "speakers": speakers,
        "total": len(speakers),
    }
@router.post("/characters/{character_id}/voice/test")
async def test_character_voice(
    character_id: str,
    req: VoiceTestRequest,
    _auth: bool = Security(verify_api_key_dep),
    _principal: Any = Depends(get_optional_principal),
    _owned: dict = Depends(require_character_access),
):
    principal = _as_principal(_principal)
    if len(req.text) > _MAX_SYNTH_TEXT_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"合成文本过长（{len(req.text)} 字 > 上限 {_MAX_SYNTH_TEXT_LEN} 字）",
        )
    _limit_or_429(_VOICE_TEST_LIMITER, principal)
    voice_mgr = deps.get_character_voice_manager()
    tts_mgr = deps.get_tts()
    if tts_mgr is None:
        raise HTTPException(status_code=503, detail="语音服务未初始化")
    voice_config = voice_mgr.get_voice_config(character_id)
    if voice_config is None:
        raise HTTPException(status_code=400, detail="角色未配置音色，请先绑定")
    spec = voice_mgr.resolve_voice_spec(character_id)
    synth_kwargs = spec.synth_kwargs() if spec else {}
    audio = await tts_mgr.synthesize(req.text, **synth_kwargs)
    if audio is None or len(audio) == 0:
        last_error = getattr(tts_mgr, "_last_error", None) or "未知原因"
        raise HTTPException(
            status_code=502, detail=f"语音合成失败: {last_error}",
        )
    logger.info(
        "角色 %s 试听成功: %d bytes fmt=%s kwargs=%s",
        character_id, len(audio), audio.fmt, synth_kwargs,
    )
    return Response(content=audio.data, media_type=audio.mime)
