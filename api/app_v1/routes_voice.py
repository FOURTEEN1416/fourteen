"""App 语音路由：音色目录 + 文本转语音（MiMo 唯一引擎）。

为什么返回 base64 而不是托管 URL：App 在手机上直接播，不引入对象存储，
也避免给音频开一条无鉴权的静态路径。
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.app_v1 import API_PREFIX, deps, store_v18_voice, threads
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT, ERR_OFFLINE, TtsBody
from api.database import User
from utils.character_helpers import card_owner_key
from utils.character_resolver import is_builtin
from voice.voice_catalog import get_voice_catalog, presets

logger = logging.getLogger("api.app_v1.routes_voice")

router = APIRouter(tags=["app-v1"])

# 音色目录以 MiMo 预设为准（引擎不可用时兜底目录）。
_FALLBACK_VOICES: list[dict[str, Any]] = [
    {"id": "mimo_female_soft", "name": "柔和女声", "gender": "female"},
    {"id": "mimo_female_warm", "name": "温软女声", "gender": "female"},
    {"id": "mimo_male_calm", "name": "平静男声", "gender": "male"},
]


def _catalog() -> list[dict[str, Any]]:
    try:
        from voice.voice_catalog import get_voice_catalog

        raw = get_voice_catalog()
        items = raw.get("voices") if isinstance(raw, dict) else raw
        out: list[dict[str, Any]] = []
        for it in items or []:
            if isinstance(it, dict) and it.get("id"):
                out.append(
                    {
                        "id": str(it["id"]),
                        "name": str(it.get("name") or it["id"]),
                        "gender": str(it.get("gender") or ""),
                        "preview_url": str(it.get("preview_url") or ""),
                    }
                )
        return out or _FALLBACK_VOICES
    except Exception:  # noqa: BLE001 —— 目录不可用不影响合成
        logger.debug("音色目录不可用，回退内置列表")
        return _FALLBACK_VOICES


def _estimate_ms(data: bytes, fmt: str) -> int:
    """粗略时长：wav 16k 单声道 16bit ≈ 32KB/s；mp3 按 128kbps≈16KB/s。"""
    if not data:
        return 0
    if fmt.lower().startswith("wav"):
        return int(len(data) / 32000 * 1000)
    return int(len(data) / 16000 * 1000)


@router.get("/voice/voices")
async def list_voices(user: User = Depends(deps.current_user)):
    return {"voices": await asyncio.to_thread(_catalog)}


@router.post("/voice/tts")
async def synthesize(body: TtsBody, user: User = Depends(deps.require_consent)):
    from api.app_v1 import style

    manager = deps.get_tts_manager_soft()
    if manager is None:
        raise deps.app_error(ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8)
    short = style.plan_voice_segments(body.text)
    if not short:
        short = [str(body.text or "").strip()][:1] if str(body.text or "").strip() else []
    if not short:
        raise deps.app_error(ERR_INPUT, "没有可读的内容", retryable=False)
    segments: list[dict[str, Any]] = []
    try:
        for text in short:
            audio = await manager.synthesize(text, emotion=body.emotion or "")
            if audio is None or not getattr(audio, "data", None):
                continue
            data: bytes = audio.data
            fmt = getattr(audio, "fmt", "") or ""
            segments.append(
                {
                    "index": len(segments),
                    "text": text,
                    "audio_base64": base64.b64encode(data).decode("ascii"),
                    "mime": audio.mime,
                    "duration_ms": _estimate_ms(data, fmt),
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("TTS 合成失败 user=%s: %s", user.id, exc)
        raise deps.app_error(
            ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8
        ) from exc
    if not segments:
        # L6：唯一云引擎不可用时告警，绝不静默切到其它引擎
        raise deps.app_error(ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8)
    first = segments[0]
    return {
        "audio_base64": first["audio_base64"],
        "mime": first["mime"],
        "duration_ms": sum(int(s.get("duration_ms") or 0) for s in segments),
        "engine": "mimo",
        "voice_id": "",
        "segments": segments,
    }


# ── 1.8.0：音色目录 / 试听 / 角色绑定（P1-1）───────────────────────────


def _engine_voice_manager() -> Any:
    """引擎侧角色音色管理器；未装配/异常返回 None（不抛 5xx）。"""
    try:
        from api.deps import deps as core_deps

        return core_deps.get_character_voice_manager()
    except Exception:  # noqa: BLE001
        logger.debug("引擎音色管理器不可用", exc_info=True)
        return None


def _voice_catalog_entries() -> list[dict[str, Any]]:
    """真实可用音色目录：MiMo 预设 + 已登记克隆/设计音色，去重后按目录顺序返回。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for preset in presets():
        vid = str(preset.get("name") or "").strip()
        if not vid or vid in seen:
            continue
        seen.add(vid)
        out.append(
            {
                "id": vid,
                "name": str(preset.get("description") or vid),
                "gender": "",
                "preview_url": None,
                "kind": "preset",
            }
        )
    for entry in get_voice_catalog().list():
        vid = str(entry.get("voice_id") or "").strip()
        if not vid or vid in seen:
            continue
        seen.add(vid)
        sample = entry.get("sample_path") or None
        out.append(
            {
                "id": vid,
                "name": str(entry.get("name") or vid),
                "gender": str(entry.get("gender") or ""),
                "preview_url": sample,
                "kind": str(entry.get("kind") or "custom"),
            }
        )
    return out


def _writable_card(cid: str, user: User) -> dict[str, Any]:
    """校验角色可见且属于当前账号；否则按 404 语义拒绝（不暴露他人角色）。"""
    if is_builtin(cid):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    card = deps.character_card(cid)
    owner = card_owner_key(card)
    if owner and owner != str(user.id):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return card


def _voice_card(cid: str, user: User) -> dict[str, Any]:
    """音色端点用的可见性校验。

    音色是「这个账号想让她用谁的声音」，不改角色卡内容，所以内置角色也允许；
    引擎侧绑定表是全局的（按 character_id 存），内置角色只在账号侧落库，不写引擎，
    避免内置角色把某个用户的选择扩散给所有人。
    """
    card = deps.character_card(cid)
    if is_builtin(cid):
        return card
    owner = card_owner_key(card)
    if owner and owner != str(user.id):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return card


def _resolve_voice_id(user_id: int, character_id: str) -> str | None:
    """解析当前应使用的音色 id：App 账号绑定优先，回落引擎角色绑定（含亲和门禁）。

    抽成内部函数供 `resolve_character_voice` 与绑定回显端点复用，避免两份口径。
    """
    app_choice = store_v18_voice.get_binding(int(user_id), str(character_id))
    if app_choice:
        return app_choice
    mgr = _engine_voice_manager()
    if mgr is None:
        return None
    try:
        spec = mgr.resolve_voice_spec(str(character_id), str(user_id))
    except Exception:  # noqa: BLE001
        logger.debug("引擎音色解析失败 user=%s cid=%s", user_id, character_id, exc_info=True)
        return None
    if spec is None:
        return None
    return spec.voice_id or spec.speaker_name or None


def _voice_name(voice_id: str) -> str:
    """按目录解析音色显示名；目录里没有就回原文，不编造名字。"""
    for entry in _voice_catalog_entries():
        if entry["id"] == voice_id:
            return str(entry["name"])
    return voice_id


def resolve_character_voice(user_id: int, character_id: str) -> str | None:
    """解析该用户在该角色上应使用的音色 id（供聊天合成链路传入）。"""
    return _resolve_voice_id(user_id, character_id)


@router.get("/voices")
async def list_app_voices(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """音色目录：id/name/gender/preview_url（无试听样本时 preview_url 为 null）。"""
    entries = _voice_catalog_entries()
    return {"voices": entries, "total": len(entries)}


class VoicePreviewBody(BaseModel):
    text: str = Field("你好呀，我是她", max_length=600)


@router.post("/voices/{voice_id}/preview")
async def preview_voice(
    voice_id: str,
    body: VoicePreviewBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """用指定音色真实合成一段试听音频，落 app_media 并回 media_id/url 与时长。"""
    catalog = get_voice_catalog()
    if not catalog.is_known(voice_id):
        raise deps.app_error(ERR_INPUT, "未知音色，请先从目录选择", retryable=False)
    manager = deps.get_tts_manager_soft()
    if manager is None:
        raise deps.app_error(ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8)
    text = str(body.text or "").strip()
    if not text:
        raise deps.app_error(ERR_INPUT, "没有可读的内容", retryable=False)
    try:
        audio = await manager.synthesize(text, emotion="", voice_id=voice_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("音色试听合成失败 user=%s voice=%s: %s", user.id, voice_id, exc)
        raise deps.app_error(ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8) from exc
    if audio is None or not getattr(audio, "data", None):
        raise deps.app_error(ERR_OFFLINE, "她这会儿说不出话", retryable=True, retry_after_sec=8)
    data: bytes = audio.data
    mime = getattr(audio, "mime", "audio/mpeg") or "audio/mpeg"
    fmt = getattr(audio, "fmt", "") or ""
    duration_ms = _estimate_ms(data, fmt)
    saved = threads.save_media(int(user.id), "voice", mime, data, duration_ms=duration_ms)
    return {
        "media_id": saved["media_id"],
        "url": f"{API_PREFIX}/media/{saved['media_id']}",
        "voice_id": voice_id,
        "mime": mime,
        "duration_ms": duration_ms,
        "audio_base64": base64.b64encode(data).decode("ascii"),
        "engine": "mimo-tts",
    }


class CharacterVoiceBindBody(BaseModel):
    voice_id: str = Field(..., min_length=1, max_length=128)


@router.put("/characters/{cid}/voice")
async def bind_character_voice(
    cid: str,
    body: CharacterVoiceBindBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """把所选音色绑定到该角色（App 账号隔离 + 引擎兼容双写；内置角色只写账号侧）。"""
    _voice_card(cid, user)
    catalog = get_voice_catalog()
    if not catalog.is_known(body.voice_id):
        raise deps.app_error(ERR_INPUT, "未知音色，请先从目录选择", retryable=False)
    if not is_builtin(cid):
        mgr = _engine_voice_manager()
        if mgr is not None:
            try:
                mgr.bind_voice(
                    character_id=cid, engine="mimo-tts", speaker_name="", voice_id=body.voice_id
                )
            except ValueError as exc:
                raise deps.app_error(ERR_INPUT, str(exc), retryable=False) from exc
    store_v18_voice.put_binding(int(user.id), cid, body.voice_id)
    return {"status": "bound", "character_id": cid, "voice_id": body.voice_id, "engine": "mimo-tts"}


@router.delete("/characters/{cid}/voice")
async def unbind_character_voice(
    cid: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """解绑该角色音色；引擎侧记录一并清除（内置角色只清账号侧）。"""
    _voice_card(cid, user)
    if not is_builtin(cid):
        mgr = _engine_voice_manager()
        if mgr is not None:
            mgr.unbind_voice(cid)
    store_v18_voice.clear_binding(int(user.id), cid)
    return {"status": "unbound", "character_id": cid}


@router.get("/characters/{cid}/voice")
async def get_character_voice(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """绑定回显：App 侧绑定优先，回落引擎角色绑定；未绑定回 bound=false。"""
    _voice_card(cid, user)
    voice_id = _resolve_voice_id(int(user.id), cid)
    if not voice_id:
        return {
            "character_id": cid,
            "voice_id": None,
            "voice_name": None,
            "engine": None,
            "bound": False,
        }
    return {
        "character_id": cid,
        "voice_id": voice_id,
        "voice_name": _voice_name(voice_id),
        "engine": "mimo-tts",
        "bound": True,
    }
