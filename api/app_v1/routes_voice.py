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

from api.app_v1 import deps
from api.app_v1.contracts import ERR_INPUT, ERR_OFFLINE, TtsBody
from api.database import User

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
