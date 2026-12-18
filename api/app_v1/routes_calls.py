"""App 通话路由：轮次式语音通话（transport=sse-voice）。

不做 WebRTC 媒体网关：App 录一句语音上传为 media_id（或文字兜底）→ 服务端
转写 → 一轮编排（message_type="voice"）→ 返回回复文字 + TTS 音频。
`webrtc` 恒为 false，App 据此隐藏视频入口（02 §2.12）。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends

from api.app_v1 import deps, store, threads
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_OFFLINE,
    CallStartBody,
    CallTurnBody,
)
from api.app_v1.routes_chat import _synthesize_voice, transcribe_voice_media
from api.database import User

logger = logging.getLogger("api.app_v1.routes_calls")

router = APIRouter(tags=["app-v1"])

CALL_TTL_SECONDS = 3600
TURN_LIMIT = 60


def _call_id() -> str:
    return f"call_{uuid.uuid4().hex[:12]}"


@router.post("/calls")
async def start_call(body: CallStartBody, user: User = Depends(deps.require_consent)):
    uid_id = int(user.id)
    if body.character_id not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER)
    deps.character_card(body.character_id)  # 不存在即抛 404
    session_id = await asyncio.to_thread(deps.ensure_session, uid_id, "", body.character_id)
    call_id = _call_id()
    await asyncio.to_thread(store.put_call, uid_id, call_id, body.character_id, body.mode, session_id)
    now = int(time.time())
    return {
        "call_id": call_id,
        "mode": body.mode,
        "transport": "sse-voice",
        "webrtc": False,
        "ice_servers": [],
        "expires_at": now + CALL_TTL_SECONDS,
        "turn_limit": TURN_LIMIT,
    }


@router.post("/calls/{call_id}/turn")
async def call_turn(call_id: str, body: CallTurnBody, user: User = Depends(deps.require_consent)):
    uid_id = int(user.id)
    record = await asyncio.to_thread(store.get_call, uid_id, call_id)
    if not record:
        raise deps.app_error(ERR_CHARACTER, "这通电话已经挂了")
    if record.get("ended_at"):
        raise deps.app_error(ERR_CHARACTER, "这通电话已经挂了")
    if int(record.get("turn_index") or 0) >= TURN_LIMIT:
        raise deps.app_error(ERR_OFFLINE, "这通电话说太久了，重新打一次吧", retryable=True, retry_after_sec=1)

    text = (body.text or "").strip()
    media_id = (body.media_id or "").strip()
    transcript = text
    media_row: dict[str, Any] | None = None
    if media_id:
        media_row = await asyncio.to_thread(threads.get_media, uid_id, media_id)
        if media_row is None or str(media_row.get("kind") or "") != "voice":
            raise deps.app_error(ERR_INPUT, "语音不存在或无权访问", retryable=False)
        transcript = await transcribe_voice_media(media_row)
    elif not text:
        raise deps.app_error(ERR_INPUT, "通话内容为空", retryable=False)

    orch = deps.orchestrator()
    try:
        result = await orch.process_message(
            transcript,
            str(record["session_id"]),
            "voice",
            str(record["character_id"]),
            user_id=uid_id,
        )
    except TimeoutError:
        raise deps.app_error(
            "APP_LLM_TIMEOUT", "她走神了一下", retryable=True, retry_after_sec=2
        ) from None
    except Exception as exc:  # noqa: BLE001
        logger.warning("通话一轮失败 user=%s: %s", uid_id, exc)
        raise deps.app_error(
            ERR_OFFLINE, "这通电话信号有点差", retryable=True, retry_after_sec=3
        ) from exc

    reply = str((result or {}).get("reply") or "").strip()
    emotion = str(((result or {}).get("emotion") or {}).get("label") or "")
    await asyncio.to_thread(store.bump_call_turn, uid_id, call_id)

    voice_payload = await _synthesize_voice(uid_id, reply, (result or {}).get("emotion"))
    audio_b64 = str((voice_payload or {}).get("audio_base64") or "")
    mime = str((voice_payload or {}).get("mime") or "audio/mpeg")
    duration_ms = int((voice_payload or {}).get("duration_ms") or 0)
    media_duration_ms = int(
        body.duration_ms
        or (media_row or {}).get("duration_ms")
        or 0
    )

    return {
        "reply": reply,
        "transcript": transcript,
        "media_id": media_id or None,
        "media_duration_ms": media_duration_ms,
        "audio_base64": audio_b64,
        "mime": mime,
        "duration_ms": duration_ms,
        "emotion": emotion,
    }


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str, user: User = Depends(deps.current_user)):
    ended = await asyncio.to_thread(store.end_call, int(user.id), call_id)
    return {"ended": bool(ended)}
