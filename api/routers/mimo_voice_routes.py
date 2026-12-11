from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from starlette.datastructures import UploadFile as _StarletteUploadFile

from api.auth import verify_api_key_dep
from api.auth_jwt import AuthPrincipal, get_optional_principal, require_role
from api.database import User
from api.deps import get_tts_manager
from voice.mimo_tts_provider import MiMoTTSProvider
from voice.tts_manager import TTSManager
from voice.voice_catalog import VOICE_OWNER_DENIED, denied_voice_owner, get_voice_catalog

logger = logging.getLogger("api.mimo")
router = APIRouter(prefix="/api/mimo", tags=["mimo-tts"])
_MAX_SYNTH_TEXT_LEN = 600
_MAX_AUDIO_UPLOAD_BYTES = 50 * 1024 * 1024
_READ_CHUNK_SIZE = 1024 * 1024
_CLONE_BODY_FAST_LIMIT = _MAX_AUDIO_UPLOAD_BYTES + 5 * 1024 * 1024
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
_SYNTH_LIMITER = _RateLimiter(6)
_CLONE_LIMITER = _RateLimiter(2)
_DESIGN_LIMITER = _RateLimiter(2)
def _as_principal(candidate: Any) -> AuthPrincipal | None:
    return candidate if isinstance(candidate, AuthPrincipal) else None
def _limit_or_429(limiter: _RateLimiter, principal: AuthPrincipal | None) -> None:
    key = f"user:{principal.user_id}" if principal is not None else "machine"
    if not limiter.check(key):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
async def _read_upload_capped(audio: UploadFile) -> bytes:
    if not isinstance(audio, _StarletteUploadFile):
        return await audio.read()
    buf = bytearray()
    while True:
        chunk = await audio.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_AUDIO_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"参考音频过大（上限 {_MAX_AUDIO_UPLOAD_BYTES // (1024 * 1024)}MB）",
            )
    return bytes(buf)
def _reject_oversized_clone_body(request: Request) -> None:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _CLONE_BODY_FAST_LIMIT:
        raise HTTPException(
            status_code=413,
            detail=f"参考音频过大（整包超过 {_CLONE_BODY_FAST_LIMIT // (1024 * 1024)}MB 上限）",
        )
def _register_catalog(result: dict[str, Any], *, name: str, kind: str, model: str,
                      description: str = "", owner: str = "", **extra: str) -> bool:
    voice_id = result.get("voice_id", "")
    if not voice_id:
        return False
    if result.get("sample_path"):
        extra.setdefault("sample_path", str(result["sample_path"]))
    try:
        get_voice_catalog().register(
            voice_id=voice_id, name=name, kind=kind, model=model,
            description=description, owner=owner, **extra,
        )
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("音色 %s 登记catalog失败: %s", voice_id, e)
        return False
@router.post("/clone")
async def clone_voice(
    voice_name: str = Form(..., description="音色名称"),
    description: str = Form("", description="音色描述"),
    audio: UploadFile = File(..., description="参考音频文件(10-30秒)"),  # noqa: B008
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
    _principal: Any = Depends(get_optional_principal),  # noqa: B008
    _body_guard: Any = Depends(_reject_oversized_clone_body),  # noqa: B008
) -> dict[str, Any]:
    principal = _as_principal(_principal)
    _limit_or_429(_CLONE_LIMITER, principal)
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    provider = tts_manager.get_engine("mimo-tts")
    if not isinstance(provider, MiMoTTSProvider):
        raise HTTPException(status_code=400, detail="MiMo TTS未配置")
    health = provider.health_check()
    if health.get("model") != "mimo-v2.5-tts-voiceclone":
        raise HTTPException(
            status_code=400,
            detail="当前MiMo TTS模型不支持语音克隆，请在配置中切换至mimo-v2.5-tts-voiceclone",
        )
    try:
        audio_data = await _read_upload_capped(audio)
        result = await provider.clone_voice(
            audio_data=audio_data,
            voice_name=voice_name,
            description=description or f"克隆音色: {voice_name}",
        )
        if result["status"] == "error":
            raise HTTPException(status_code=500, detail=result["message"])
        catalog_saved = _register_catalog(
            result, name=voice_name, kind="clone",
            model="mimo-v2.5-tts-voiceclone",
            description=description or f"克隆音色: {voice_name}",
            owner=str(principal.user_id) if principal is not None else "",
        )
        result["catalog_saved"] = catalog_saved
        logger.info("语音克隆成功: %s -> %s (catalog_saved=%s)",
                    voice_name, result.get("voice_id"), catalog_saved)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error("语音克隆失败: %s", e)
        raise HTTPException(status_code=500, detail="语音克隆失败") from e
@router.post("/design")
async def design_voice(
    voice_name: str = Form(..., description="音色名称"),
    description: str = Form(..., description="音色描述（如：温柔的女声，带有一点磁性）"),
    gender: str | None = Form(None, description="性别（male/female）"),
    age_group: str | None = Form(None, description="年龄段（young/adult/elder）"),
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
    _principal: Any = Depends(get_optional_principal),  # noqa: B008
) -> dict[str, Any]:
    principal = _as_principal(_principal)
    _limit_or_429(_DESIGN_LIMITER, principal)
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    provider = tts_manager.get_engine("mimo-tts")
    if not isinstance(provider, MiMoTTSProvider):
        raise HTTPException(status_code=400, detail="MiMo TTS未配置")
    health = provider.health_check()
    if health.get("model") != "mimo-v2.5-tts-voicedesign":
        raise HTTPException(
            status_code=400,
            detail="当前MiMo TTS模型不支持音色设计，请在配置中切换至mimo-v2.5-tts-voicedesign",
        )
    try:
        kwargs = {}
        if gender:
            kwargs["gender"] = gender
        if age_group:
            kwargs["age_group"] = age_group
        result = await provider.design_voice(
            description=description,
            voice_name=voice_name,
            **kwargs,
        )
        if result["status"] == "error":
            raise HTTPException(status_code=500, detail=result["message"])
        catalog_saved = _register_catalog(
            result, name=voice_name, kind="design",
            model="mimo-v2.5-tts-voicedesign",
            description=description, owner=str(principal.user_id) if principal is not None else "",
            **kwargs,
        )
        result["catalog_saved"] = catalog_saved
        logger.info("音色设计成功: %s -> %s (catalog_saved=%s)",
                    voice_name, result.get("voice_id"), catalog_saved)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error("音色设计失败: %s", e)
        raise HTTPException(status_code=500, detail="音色设计失败") from e
@router.post("/switch-voice")
async def switch_voice(
    voice_id: str = Form(..., description="音色ID"),
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
    _admin: tuple[int, User] = Depends(require_role("admin")),  # noqa: B008
) -> dict[str, Any]:
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    provider = tts_manager.get_engine("mimo-tts")
    if not isinstance(provider, MiMoTTSProvider):
        raise HTTPException(status_code=400, detail="MiMo TTS未配置")
    if not get_voice_catalog().is_known(voice_id):
        raise HTTPException(
            status_code=404,
            detail=f"未知音色 voice_id: {voice_id}——请先克隆/设计音色或使用预设音色名",
        )
    try:
        provider.set_voice_id(voice_id)
        return {
            "status": "success",
            "voice_id": voice_id,
            "message": f"已切换到音色: {voice_id}",
        }
    except Exception as e:
        logger.error("切换音色失败: %s", e)
        raise HTTPException(status_code=500, detail="切换音色失败") from e
@router.get("/status")
async def mimo_status(
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
) -> dict[str, Any]:
    if tts_manager is None:
        return {
            "enabled": False,
            "message": "TTS管理器未初始化",
        }
    if not tts_manager.enabled:
        return {
            "enabled": False,
            "message": "TTS未启用或无可用引擎",
            "current_engine": tts_manager.current_engine,
            "available_engines": tts_manager.available_engines,
        }
    provider = tts_manager.get_engine(tts_manager.current_engine or "")
    if provider is None:
        available = tts_manager.available_engines
        provider = tts_manager.get_engine(available[0]) if available else None
    if provider is None:
        return {
            "enabled": False,
            "message": "TTS无可用引擎",
            "available_engines": tts_manager.available_engines,
        }
    return {
        "enabled": True,
        "health": provider.health_check(),
        "current_engine": tts_manager.current_engine,
        "available_engines": tts_manager.available_engines,
    }
@router.get("/engines")
async def list_voice_engines(
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
) -> dict[str, Any]:
    if tts_manager is None:
        return {"enabled": False, "current_engine": None, "engines": []}
    engines = []
    for name in tts_manager.available_engines:
        provider = tts_manager.get_engine(name)
        engines.append(
            {
                "name": name,
                "health": provider.health_check() if provider is not None else {},
            }
        )
    return {
        "enabled": tts_manager.enabled,
        "current_engine": tts_manager.current_engine,
        "engines": engines,
    }
@router.post("/switch-engine")
async def switch_voice_engine(
    engine: str = Form(..., description="引擎名：mimo-tts / openai-tts"),
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
    _admin: tuple[int, User] = Depends(require_role("admin")),  # noqa: B008
) -> dict[str, Any]:
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    if not await tts_manager.switch_engine(engine):
        raise HTTPException(
            status_code=400,
            detail=f"不可用的语音引擎: {engine}，当前可用: {tts_manager.available_engines}",
        )
    return {
        "status": "ok",
        "current_engine": tts_manager.current_engine,
        "available_engines": tts_manager.available_engines,
    }
@router.post("/set-engine")
async def set_mimo_engine(
    model: str = Form(..., description="模型名称"),
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),  # noqa: B008
    _admin: tuple[int, User] = Depends(require_role("admin")),  # noqa: B008
) -> dict[str, Any]:
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    from voice.mimo_tts_provider import MiMoTTSProvider
    provider = tts_manager.get_engine("mimo-tts")
    if not isinstance(provider, MiMoTTSProvider):
        raise HTTPException(status_code=400, detail="MiMo TTS未配置")
    if model not in MiMoTTSProvider.SUPPORTED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的模型: {model}，支持的模型: {MiMoTTSProvider.SUPPORTED_MODELS}",
        )
    try:
        api_key = provider._api_key
        voice_id = provider._voice_id
        new_provider = MiMoTTSProvider(
            api_key=api_key,
            model=model,
            voice_id=voice_id,
            timeout=provider._timeout,
            fallback_local=provider._fallback_local,
            base_url=getattr(provider, "_api_base", MiMoTTSProvider.API_BASE),
        )
        tts_manager._providers["mimo-tts"] = new_provider
        logger.info("MiMo TTS引擎切换: %s", model)
        return {
            "status": "success",
            "model": model,
            "message": f"已切换到模型: {model}",
        }
    except Exception as e:
        logger.error("切换MiMo引擎失败: %s", e)
        raise HTTPException(status_code=500, detail="切换引擎失败") from e
@router.post("/synthesize")
async def synthesize(
    text: str = Form(..., description="合成文本"),
    voice_id: str = Form("", description="音色ID/预设名（可选，试听指定音色）"),
    model: str = Form("", description="MiMo 模型名（可选，须在白名单内）"),
    emotion: str = Form("", description="情感（可选，如 开心/伤心）"),
    tts_manager: TTSManager | None = Depends(get_tts_manager),  # noqa: B008
    _auth: bool = Depends(verify_api_key_dep),
    _principal: Any = Depends(get_optional_principal),
):
    principal = _as_principal(_principal)
    if len(text) > _MAX_SYNTH_TEXT_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"合成文本过长（{len(text)} 字 > 上限 {_MAX_SYNTH_TEXT_LEN} 字）",
        )
    _limit_or_429(_SYNTH_LIMITER, principal)
    if principal is not None and denied_voice_owner(
        voice_id,
        user_id=str(principal.user_id),
        is_admin=principal.role == "admin",
    ):
        raise HTTPException(status_code=403, detail=VOICE_OWNER_DENIED)
    if tts_manager is None:
        raise HTTPException(status_code=400, detail="TTS管理器未初始化")
    provider = tts_manager.get_engine("mimo-tts")
    if not isinstance(provider, MiMoTTSProvider):
        raise HTTPException(status_code=400, detail="MiMo TTS未配置")
    if model and model not in MiMoTTSProvider.SUPPORTED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的模型: {model}，支持的模型: {MiMoTTSProvider.SUPPORTED_MODELS}",
        )
    if voice_id and not get_voice_catalog().is_known(voice_id):
        raise HTTPException(
            status_code=400,
            detail=f"未知音色 voice_id: {voice_id}——请先克隆/设计音色或使用预设音色名",
        )
    synth_kwargs: dict[str, Any] = {}
    if model:
        synth_kwargs["model"] = model
    if voice_id:
        synth_kwargs["voice_id"] = voice_id
    try:
        audio = await provider.synthesize(text, emotion=emotion, **synth_kwargs)
        if audio is None or len(audio) == 0:
            detail = getattr(provider, "_last_error", None) or "语音合成失败"
            raise HTTPException(status_code=502, detail=detail)
        return Response(content=audio.data, media_type=audio.mime)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("MiMo合成失败: %s", e)
        raise HTTPException(status_code=500, detail="语音合成失败") from e
