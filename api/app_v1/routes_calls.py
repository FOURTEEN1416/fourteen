"""App 通话路由：微信式全双工体验的轮次通话（transport=sse-voice）。

链路：App 录音一句（本地 VAD 自动断句）→ uploadMedia(kind=voice) → call turn。
服务端异步转写（常驻 ASR worker）→ 编排器流式 LLM → 按真人短句分段 TTS →
SSE 逐段回传音频（App 边到边播）→ 播完自动重新监听。

* `/calls/{id}/turn/stream`：低延迟 SSE（transcript → segment×N → done）。
* `/calls/{id}/turn`：同步兼容接口（返回完整 segments + timings）。
* 不做 WebRTC 媒体网关（webrtc 恒 false）；视频通话是角色立绘 + 本机摄像头画中画，
  语音轮次链路与语音通话共用。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from api.app_v1 import deps, store, style, threads
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_OFFLINE,
    CallStartBody,
    CallTurnBody,
)
from api.app_v1.routes_chat import (
    _sse,
    _synthesize_voice_segment,
    _synthesize_voice_segments,
    transcribe_voice_media,
)
from api.database import User

logger = logging.getLogger("api.app_v1.routes_calls")

router = APIRouter(tags=["app-v1"])

CALL_TTL_SECONDS = 3600
TURN_LIMIT = 60

_HARD_BREAKS = set("。！？!?；;…\n")
_SOFT_BREAKS = set("，,、：:")
_CLOSERS = set("”’」』）)\"")
_OPEN_BRACKETS = set("（(【[「『《<")
_CLOSE_BRACKETS = set("）)】]」』》>")


def _call_id() -> str:
    return f"call_{uuid.uuid4().hex[:12]}"


def _emotion_label(emotion: Any) -> str:
    if isinstance(emotion, dict):
        return str(emotion.get("label") or emotion.get("primary_emotion") or "")
    return str(emotion or "")


async def _validated_call_body(
    user: User, call_id: str, body: CallTurnBody
) -> tuple[dict[str, Any], str, str, dict[str, Any] | None]:
    """校验通话会话 + 入站内容（/turn 与 /turn/stream 共用）。"""
    uid_id = int(user.id)
    record = await asyncio.to_thread(store.get_call, uid_id, call_id)
    if not record:
        raise deps.app_error(ERR_CHARACTER, "这通电话已经挂了")
    if record.get("ended_at"):
        raise deps.app_error(ERR_CHARACTER, "这通电话已经挂了")
    if int(record.get("turn_index") or 0) >= TURN_LIMIT:
        raise deps.app_error(
            ERR_OFFLINE, "这通电话说太久了，重新打一次吧", retryable=True, retry_after_sec=1
        )
    text = (body.text or "").strip()
    media_id = (body.media_id or "").strip()
    media_row: dict[str, Any] | None = None
    if media_id:
        media_row = await asyncio.to_thread(threads.get_media, uid_id, media_id)
        if media_row is None or str(media_row.get("kind") or "") != "voice":
            raise deps.app_error(ERR_INPUT, "语音不存在或无权访问", retryable=False)
    elif not text:
        raise deps.app_error(ERR_INPUT, "通话内容为空", retryable=False)
    return record, text, media_id, media_row


def _take_stream_piece(pending: str, *, force: bool = False) -> tuple[str, str]:
    """从流式 token 缓冲切出最早可朗读的一段（句末标点优先，其次逗号等口语停顿）。

    按完整小句切（不硬切 18 字），让首段 TTS 尽早开始且不把词拦腰截断；
    超长无标点缓冲才在 30 字处兜底硬切。
    """
    if not pending:
        return "", ""
    depth = 0
    for i, ch in enumerate(pending):
        if ch in _OPEN_BRACKETS:
            depth += 1
            continue
        if ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
            continue
        if depth > 0:
            continue
        if ch in _HARD_BREAKS or (ch in _SOFT_BREAKS and i >= 5):
            end = i + 1
            while end < len(pending) and pending[end] in _CLOSERS:
                end += 1
            return pending[:end], pending[end:]
    if force:
        return pending, ""
    if len(pending) >= 42:
        return pending[:30], pending[30:]
    return "", pending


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
        "video": body.mode == "video",
        "transport": "sse-voice",
        "webrtc": False,
        "ice_servers": [],
        "expires_at": now + CALL_TTL_SECONDS,
        "turn_limit": TURN_LIMIT,
    }


@router.post("/calls/{call_id}/turn")
async def call_turn(call_id: str, body: CallTurnBody, user: User = Depends(deps.require_consent)):
    t0 = time.perf_counter()
    record, text, media_id, media_row = await _validated_call_body(user, call_id, body)
    uid_id = int(user.id)
    t_asr = time.perf_counter()
    transcript = text
    if media_id and media_row is not None:
        transcript = await transcribe_voice_media(media_row)
    asr_ms = int((time.perf_counter() - t_asr) * 1000)

    orch = deps.orchestrator()
    t_llm = time.perf_counter()
    try:
        if hasattr(orch, "process_message"):
            result = await orch.process_message(
                transcript,
                str(record["session_id"]),
                "voice",
                str(record["character_id"]),
                user_id=uid_id,
            )
        else:
            result = {}
    except TimeoutError:
        raise deps.app_error(
            "APP_LLM_TIMEOUT", "她走神了一下", retryable=True, retry_after_sec=2
        ) from None
    except Exception as exc:  # noqa: BLE001
        logger.warning("通话一轮失败 user=%s: %s", uid_id, exc)
        raise deps.app_error(
            ERR_OFFLINE, "这通电话信号有点差", retryable=True, retry_after_sec=3
        ) from exc
    llm_ms = int((time.perf_counter() - t_llm) * 1000)

    reply = str((result or {}).get("reply") or "").strip()
    emotion = str(((result or {}).get("emotion") or {}).get("label") or "")
    await asyncio.to_thread(store.bump_call_turn, uid_id, call_id)

    t_tts = time.perf_counter()
    voice_payload = await _synthesize_voice_segments(uid_id, reply, (result or {}).get("emotion"))
    tts_ms = int((time.perf_counter() - t_tts) * 1000)
    voice_payload = voice_payload or {}
    audio_b64 = str(voice_payload.get("audio_base64") or "")
    mime = str(voice_payload.get("mime") or "audio/mpeg")
    duration_ms = int(voice_payload.get("duration_ms") or 0)
    media_duration_ms = int(body.duration_ms or (media_row or {}).get("duration_ms") or 0)
    timings = {
        "asr_ms": asr_ms,
        "llm_first_token_ms": llm_ms,
        "tts_first_ms": tts_ms,
        "first_segment_ms": int((time.perf_counter() - t0) * 1000),
        "total_ms": int((time.perf_counter() - t0) * 1000),
    }

    return {
        "reply": reply,
        "transcript": transcript,
        "media_id": media_id or None,
        "media_duration_ms": media_duration_ms,
        "audio_base64": audio_b64,
        "mime": mime,
        "duration_ms": duration_ms,
        "emotion": emotion,
        "segments": voice_payload.get("segments") or [],
        "timings": timings,
    }


@router.post("/calls/{call_id}/turn/stream")
async def call_turn_stream(
    call_id: str, body: CallTurnBody, user: User = Depends(deps.require_consent)
):
    """低延迟通话轮：ASR 完成即回 transcript；LLM token 按句切开逐段 TTS 并回 segment。"""
    record, text, media_id, media_row = await _validated_call_body(user, call_id, body)
    uid_id = int(user.id)
    session_id = str(record["session_id"])
    character_id = str(record["character_id"])
    media_duration_ms = int(body.duration_ms or (media_row or {}).get("duration_ms") or 0)
    orch = deps.orchestrator()

    async def _gen() -> AsyncIterator[str]:
        t0 = time.perf_counter()
        stream_gen: Any = None
        t_asr = time.perf_counter()
        timings: dict[str, int] = {}
        segments_meta: list[dict[str, Any]] = []
        reply_final = ""
        emotion_label = ""
        try:
            transcript = text
            if media_id and media_row is not None:
                transcript = await transcribe_voice_media(media_row)
            timings["asr_ms"] = int((time.perf_counter() - t_asr) * 1000)
            yield _sse(
                {
                    "type": "transcript",
                    "text": transcript,
                    "media_id": media_id or None,
                    "media_duration_ms": media_duration_ms,
                    "timings": {"asr_ms": timings["asr_ms"]},
                }
            )
            t_llm = time.perf_counter()
            pending = ""
            index = 0
            interrupted = False

            async def _speak(piece_text: str) -> list[dict[str, Any]]:
                nonlocal index
                out: list[dict[str, Any]] = []
                for spoken in style.plan_voice_segments(piece_text):
                    if not spoken:
                        continue
                    if "tts_first_ms" not in timings:
                        timings["tts_first_ms"] = int((time.perf_counter() - t0) * 1000)
                    one = await _synthesize_voice_segment(uid_id, spoken, emotion_label)
                    if one is None:
                        continue
                    seg = {"index": index, "text": spoken, **one}
                    index += 1
                    if "first_segment_ms" not in timings:
                        timings["first_segment_ms"] = int((time.perf_counter() - t0) * 1000)
                    segments_meta.append(
                        {
                            "index": seg["index"],
                            "text": seg["text"],
                            "media_id": seg["media_id"],
                            "mime": seg["mime"],
                            "duration_ms": seg["duration_ms"],
                        }
                    )
                    out.append(seg)
                return out

            if hasattr(orch, "process_message_stream"):
                stream_gen = orch.process_message_stream(
                    transcript,
                    session_id=session_id,
                    message_type="voice",
                    character_id=character_id,
                    user_id=uid_id,
                    voice_mode=True,
                )
            else:
                stream_gen = None
            if stream_gen is not None:
                async for event in stream_gen:
                    if not isinstance(event, dict):
                        continue
                    etype = event.get("type")
                    if etype == "token":
                        piece = str(event.get("content") or "")
                        if not piece:
                            continue
                        if "llm_first_token_ms" not in timings:
                            timings["llm_first_token_ms"] = int((time.perf_counter() - t_llm) * 1000)
                        pending += piece
                        while True:
                            chunk, rest = _take_stream_piece(pending)
                            if not chunk:
                                break
                            pending = rest
                            for seg in await _speak(chunk):
                                yield _sse({"type": "segment", **seg, "timings": timings})
                    elif etype == "done":
                        reply_final = str(event.get("reply") or reply_final)
                        emotion_label = _emotion_label(event.get("emotion")) or emotion_label
                        if "llm_first_token_ms" not in timings:
                            timings["llm_first_token_ms"] = int((time.perf_counter() - t_llm) * 1000)
                        break
                    elif etype == "error":
                        raise RuntimeError(str(event.get("error") or "stream failed"))
            else:
                result = await orch.process_message(
                    transcript,
                    session_id,
                    "voice",
                    character_id,
                    user_id=uid_id,
                    voice_mode=True,
                )
                reply_final = str((result or {}).get("reply") or "")
                emotion_label = _emotion_label((result or {}).get("emotion"))
                timings["llm_first_token_ms"] = int((time.perf_counter() - t_llm) * 1000)
            if pending and not interrupted:
                for seg in await _speak(pending):
                    yield _sse({"type": "segment", **seg, "timings": timings})
            await asyncio.to_thread(store.bump_call_turn, uid_id, call_id)
            timings["total_ms"] = int((time.perf_counter() - t0) * 1000)
            yield _sse(
                {
                    "type": "done",
                    "reply": reply_final,
                    "emotion": emotion_label,
                    "segments": segments_meta,
                    "timings": timings,
                }
            )
            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()
            raise
        except TimeoutError:
            yield _sse(
                {
                    "type": "error",
                    "error_code": "APP_LLM_TIMEOUT",
                    "detail": "她走神了一下",
                    "retryable": True,
                }
            )
            yield "data: [DONE]\n\n"
        except Exception:  # noqa: BLE001
            logger.exception("通话流失败 user=%s call=%s", uid_id, call_id)
            yield _sse(
                {
                    "type": "error",
                    "error_code": ERR_OFFLINE,
                    "detail": "这通电话信号有点差",
                    "retryable": True,
                }
            )
            yield "data: [DONE]\n\n"
        finally:
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str, user: User = Depends(deps.current_user)):
    ended = await asyncio.to_thread(store.end_call, int(user.id), call_id)
    return {"ended": bool(ended)}
