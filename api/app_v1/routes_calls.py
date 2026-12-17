"""App 通话路由：轮次式语音通话（transport=sse-voice）。

诚实标注：本批**没有** WebRTC 媒体网关，也没有驱动的数字人。所以这里做的是
「一句一停」的轮次通话：App 侧发一句文字（通话页未接录音采集）→ 一轮编排
（message_type="voice"）→ 服务端用 TTS 回一段 MiMo 音频；webrtc 恒为 false。
`webrtc` 恒为 false，App 据此隐藏视频入口（02 §2.12）。
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid

from fastapi import APIRouter, Depends

from api.app_v1 import deps, store
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_OFFLINE,
    CallStartBody,
    CallTurnBody,
)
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

    orch = deps.orchestrator()
    try:
        result = await orch.process_message(
            body.text,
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

    audio_b64 = ""
    mime = "audio/wav"
    duration_ms = 0
    manager = deps.get_tts_manager_soft()
    if manager is not None and reply:
        try:
            audio = await manager.synthesize(reply, emotion=emotion)
            if audio is not None and getattr(audio, "data", None):
                data: bytes = audio.data
                audio_b64 = base64.b64encode(data).decode("ascii")
                mime = audio.mime
                duration_ms = int(len(data) / 16000 * 1000)
        except Exception as exc:  # noqa: BLE001
            # 语音失败但文字仍要送达：通话不因 TTS 挂掉而中断
            logger.warning("通话 TTS 失败 user=%s: %s", uid_id, exc)

    return {
        "reply": reply,
        "audio_base64": audio_b64,
        "mime": mime,
        "duration_ms": duration_ms,
        "emotion": emotion,
    }


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str, user: User = Depends(deps.current_user)):
    ended = await asyncio.to_thread(store.end_call, int(user.id), call_id)
    return {"ended": bool(ended)}
