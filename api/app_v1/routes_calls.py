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
import base64
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from api.app_v1 import deps, store, store_v18_calls, style, threads
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_OFFLINE,
    CallStartBody,
    CallTurnBody,
)
from api.app_v1.routes_chat import (
    _bind_reply_meta,
    _estimate_voice_ms,
    _mime_to_format,
    _new_id,
    _sse,
    _synthesize_voice_segment,
    _synthesize_voice_segments,
    transcribe_voice_media,
)
from api.database import User
from multimodal import moss_bridge
from multimodal.moss_client import MossError
from utils.reply_sanitizer import ReasoningFilter, clean_reasoning

logger = logging.getLogger("api.app_v1.routes_calls")

router = APIRouter(tags=["app-v1"])

CALL_TTL_SECONDS = 3600
TURN_LIMIT = 60

# 进行态 call_id → 通话记录 id（进程内关联；结束时收尾落库）。
_ACTIVE_CALLS: dict[str, str] = {}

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


def _live_persona(card: dict[str, Any]) -> tuple[str, str, str]:
    """从角色卡取 Live 会话人设：name / prompt / 口语短句 instructions。"""
    name = str(card.get("name") or "").strip()
    persona = card.get("persona") if isinstance(card.get("persona"), dict) else {}
    prompt_parts: list[str] = []
    description = str(card.get("description") or "").strip()
    if description:
        prompt_parts.append(description)
    identity = str(persona.get("identity") or "").strip()
    if identity:
        prompt_parts.append(identity)
    traits = persona.get("traits") or []
    if isinstance(traits, list):
        prompt_parts.extend(str(t).strip() for t in traits if str(t).strip())
    boundaries = str(persona.get("boundaries") or "").strip()
    if boundaries:
        prompt_parts.append(boundaries)
    prompt = "。".join(prompt_parts)

    habits = str(persona.get("speaking_habits") or "").strip()
    speaking_style = card.get("speaking_style") if isinstance(card.get("speaking_style"), dict) else {}
    catchphrases = speaking_style.get("catchphrases") or []
    instruction_parts = [
        "用口语化的中文短句回答，一次只说一两句，不要旁白、不要列表、不要表情符号",
        habits,
    ] + [str(c).strip() for c in catchphrases if str(c).strip()]
    instructions = "；".join(p for p in instruction_parts if p)
    return name, prompt, instructions


def _memory_handle(orch: Any) -> Any:
    return getattr(orch, "components", {}).get("memory")


def _record_live_history(
    orch: Any,
    transcript: str,
    reply: str,
    session_id: str,
    character_id: str,
) -> None:
    """Live 成功路径写回用户/助手两行历史与工作记忆（与旧链同一 memory 管道）。"""
    memory = _memory_handle(orch)
    writer = getattr(memory, "write_chat_history_sync", None)
    if writer is None:
        return
    with contextlib.suppress(Exception):
        writer(
            user_msg=transcript,
            reply=reply,
            session_id=session_id,
            character_id=character_id,
            channel="app",
        )


def _save_live_voice(
    uid_id: int, result: moss_bridge.LiveTurnResult
) -> dict[str, Any] | None:
    """把 MOSS 下行音频落 app_media，返回兼容 voice payload（含单段 segments）。"""
    if not result.audio:
        return None
    duration_ms = int(result.duration_ms or 0) or _estimate_voice_ms(result.audio, result.mime)
    saved = threads.save_media(
        uid_id, "voice", result.mime, result.audio, duration_ms=duration_ms
    )
    segment = {
        "index": 0,
        "text": result.reply,
        "media_id": saved["media_id"],
        "mime": result.mime,
        "duration_ms": duration_ms,
        "audio_base64": base64.b64encode(result.audio).decode("ascii"),
    }
    return {
        "media_id": saved["media_id"],
        "mime": result.mime,
        "duration_ms": duration_ms,
        "audio_base64": base64.b64encode(result.audio).decode("ascii"),
        "segments": [segment],
    }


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
    kind = "video" if body.mode == "video" else "voice"
    await asyncio.to_thread(store.put_call, uid_id, call_id, body.character_id, body.mode, session_id)
    log_id = store_v18_calls.start_log(
        uid_id,
        character_id=body.character_id,
        kind=kind,
        direction="out",
        session_id=session_id,
    )
    _ACTIVE_CALLS[f"{uid_id}:{call_id}"] = log_id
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
    orch = deps.orchestrator()
    character_id = str(record["character_id"])
    session_id = str(record["session_id"])

    # 主链路：MOSS-Live 语音入 → 文本 + mp3 出；缺 key / 超时 / 错误 / 空结果 /
    # 状态非 completed 自动回退下方现行 ASR→LLM→TTS 链（不预跑 ASR 省延迟）。
    live_result = None
    provider = "fallback"
    if media_id and media_row is not None and moss_bridge.live_primary_enabled():
        card = deps.character_card(character_id)
        p_name, p_prompt, instructions = _live_persona(card)
        try:
            live_result = await moss_bridge.run_live_turn(
                audio_bytes=media_row["data"],
                source_format=_mime_to_format(media_row["mime"]),
                persona_name=p_name,
                persona_prompt=p_prompt,
                instructions=instructions,
                user=str(uid_id),
            )
            provider = "moss"
        except MossError as exc:
            logger.warning(
                "通话 MOSS Live 失败回退旧链 user=%s code=%s", uid_id, exc.code
            )
            live_result = None
        except Exception as exc:  # noqa: BLE001 —— 任何异常都不阻断通话，回退旧链
            logger.warning(
                "通话 MOSS Live 异常回退旧链 user=%s err=%s", uid_id, type(exc).__name__
            )
            live_result = None

    if live_result is not None:
        live_result.reply = clean_reasoning(live_result.reply)
        reply = live_result.reply
        live_transcript = live_result.transcript or text or "语音消息"
        voice_payload = _save_live_voice(uid_id, live_result) or {}
        await asyncio.to_thread(store.bump_call_turn, uid_id, call_id)
        _record_live_history(orch, live_transcript, reply, session_id, character_id)
        if voice_payload:
            _bind_reply_meta(
                uid_id, character_id, session_id, _new_id("m"),
                sticker_id="", voice=voice_payload,
            )
        media_duration_ms = int(body.duration_ms or (media_row or {}).get("duration_ms") or 0)
        elapsed_total = int((time.perf_counter() - t0) * 1000)
        timings = {
            "asr_ms": 0,
            "llm_first_token_ms": live_result.elapsed_ms,
            "tts_first_ms": live_result.elapsed_ms,
            "first_segment_ms": elapsed_total,
            "total_ms": elapsed_total,
            "live_elapsed_ms": live_result.elapsed_ms,
        }
        return {
            "reply": reply,
            "transcript": live_transcript,
            "media_id": media_id or None,
            "media_duration_ms": media_duration_ms,
            "audio_base64": str(voice_payload.get("audio_base64") or ""),
            "mime": str(voice_payload.get("mime") or "audio/mpeg"),
            "duration_ms": int(voice_payload.get("duration_ms") or 0),
            "emotion": "",
            "segments": voice_payload.get("segments") or [],
            "timings": timings,
            "provider": provider,
        }

    t_asr = time.perf_counter()
    transcript = text
    if media_id and media_row is not None:
        transcript = await transcribe_voice_media(media_row)
    asr_ms = int((time.perf_counter() - t_asr) * 1000)
    t_llm = time.perf_counter()
    try:
        if hasattr(orch, "process_message"):
            result = await orch.process_message(
                transcript,
                session_id,
                "voice",
                character_id,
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

    reply = clean_reasoning(str((result or {}).get("reply") or ""))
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
        "provider": provider,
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
        timings: dict[str, int] = {}
        segments_meta: list[dict[str, Any]] = []
        reply_final = ""
        emotion_label = ""
        try:
            transcript = text
            # 主链路：MOSS-Live 语音入 → 文本 + mp3 出；失败/超时/空结果回退下方旧链。
            live_result = None
            provider = "fallback"
            if media_id and media_row is not None and moss_bridge.live_primary_enabled():
                card = deps.character_card(character_id)
                p_name, p_prompt, instructions = _live_persona(card)
                try:
                    live_result = await moss_bridge.run_live_turn(
                        audio_bytes=media_row["data"],
                        source_format=_mime_to_format(media_row["mime"]),
                        persona_name=p_name,
                        persona_prompt=p_prompt,
                        instructions=instructions,
                        user=str(uid_id),
                    )
                    provider = "moss"
                except MossError as exc:
                    logger.warning(
                        "通话流 MOSS Live 失败回退旧链 user=%s code=%s", uid_id, exc.code
                    )
                    live_result = None
                except Exception as exc:  # noqa: BLE001 —— 任何异常都回退旧链
                    logger.warning(
                        "通话流 MOSS Live 异常回退旧链 user=%s err=%s",
                        uid_id, type(exc).__name__,
                    )
                    live_result = None

            if live_result is not None:
                live_result.reply = clean_reasoning(live_result.reply)
                reply_final = live_result.reply
                live_transcript = live_result.transcript or text or "语音消息"
                timings["asr_ms"] = 0
                timings["live_elapsed_ms"] = live_result.elapsed_ms
                yield _sse(
                    {
                        "type": "transcript",
                        "text": live_transcript,
                        "media_id": media_id or None,
                        "media_duration_ms": media_duration_ms,
                        "timings": {"live_elapsed_ms": live_result.elapsed_ms},
                    }
                )
                voice_payload = _save_live_voice(uid_id, live_result) or {}
                if voice_payload:
                    seg = voice_payload["segments"][0]
                    segments_meta.append(
                        {
                            "index": seg["index"],
                            "text": seg["text"],
                            "media_id": seg["media_id"],
                            "mime": seg["mime"],
                            "duration_ms": seg["duration_ms"],
                        }
                    )
                    timings["tts_first_ms"] = live_result.elapsed_ms
                    timings["first_segment_ms"] = int((time.perf_counter() - t0) * 1000)
                    yield _sse({"type": "segment", **seg, "timings": timings})
                await asyncio.to_thread(store.bump_call_turn, uid_id, call_id)
                _record_live_history(orch, live_transcript, reply_final, session_id, character_id)
                if voice_payload:
                    _bind_reply_meta(
                        uid_id, character_id, session_id, _new_id("m"),
                        sticker_id="", voice=voice_payload,
                    )
                timings["llm_first_token_ms"] = live_result.elapsed_ms
                timings["total_ms"] = int((time.perf_counter() - t0) * 1000)
                yield _sse(
                    {
                        "type": "done",
                        "reply": reply_final,
                        "emotion": emotion_label,
                        "segments": segments_meta,
                        "timings": timings,
                        "provider": provider,
                    }
                )
                yield "data: [DONE]\n\n"
                return

            # 回退旧链：ASR → LLM 流式 → 短句 TTS。
            t_asr = time.perf_counter()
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
            reply_flt = ReasoningFilter()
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
                        safe = reply_flt.feed(piece)
                        pending += safe
                        while True:
                            chunk, rest = _take_stream_piece(pending)
                            if not chunk:
                                break
                            pending = rest
                            for seg in await _speak(chunk):
                                yield _sse({"type": "segment", **seg, "timings": timings})
                    elif etype == "done":
                        reply_final = clean_reasoning(str(event.get("reply") or reply_final))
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
                reply_final = clean_reasoning(str((result or {}).get("reply") or ""))
                emotion_label = _emotion_label((result or {}).get("emotion"))
                timings["llm_first_token_ms"] = int((time.perf_counter() - t_llm) * 1000)
            tail = reply_flt.finish()
            if tail:
                pending += tail
            if not reply_final:
                reply_final = clean_reasoning(pending)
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
                    "provider": provider,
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
    uid_id = int(user.id)
    record = await asyncio.to_thread(store.get_call, uid_id, call_id)
    ended = await asyncio.to_thread(store.end_call, uid_id, call_id)
    if record and ended:
        started_ms = int(record["started_at"]) * 1000
        ended_ms = int(time.time() * 1000)
        duration_ms = max(0, ended_ms - started_ms)
        log_id = _ACTIVE_CALLS.pop(f"{uid_id}:{call_id}", "")
        if log_id:
            await asyncio.to_thread(
                store_v18_calls.finish_log,
                uid_id,
                log_id,
                ended_ms=ended_ms,
                duration_ms=duration_ms,
                result="completed",
            )
    return {"ended": bool(ended)}


# ── 通话记录（1.8.0 / P0-5）───────────────────────────────────────


def _log_item(row: dict[str, Any]) -> dict[str, Any]:
    """记录投影；角色名取不到时回落 character_id。"""
    character_id = str(row["character_id"])
    name = character_id
    try:
        card = deps.character_card(character_id)
        name = str(card.get("name") or name)
    except Exception:  # noqa: BLE001 —— 卡片缺失不拖垮记录列表
        pass
    return {
        "id": row["id"],
        "character_id": character_id,
        "name": name,
        "kind": row["kind"],
        "direction": row["direction"],
        "started_at": int(row["started_at"]),
        "duration_ms": int(row["duration_ms"]),
        "result": row["result"],
    }


@router.get("/calls")
async def list_calls(
    limit: int = Query(20, ge=1, le=100),
    cursor: str = Query(""),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """通话记录列表：按开始时间倒序 keyset 分页；强制本人过滤。"""
    uid = int(user.id)
    rows, next_cursor = await asyncio.to_thread(store_v18_calls.list_logs, uid, limit, cursor)
    return {"items": [_log_item(r) for r in rows], "next_cursor": next_cursor}


@router.get("/calls/{call_id}")
async def get_call_log(
    call_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """单条通话记录详情；不属于本人一律 404。"""
    uid = int(user.id)
    row = await asyncio.to_thread(store_v18_calls.get_log, uid, call_id)
    if row is None:
        raise deps.app_error(ERR_CHARACTER, "通话记录不存在", retryable=False)
    return {
        **_log_item(row),
        "ended_at": row["ended_at"],
        "direction": row["direction"],
        "session_id": row["session_id"],
        "room_id": row["room_id"],
    }


@router.delete("/calls/{call_id}")
async def delete_call_log(
    call_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """删除单条通话记录；不影响聊天与记忆。记录不存在 → 404。"""
    uid = int(user.id)
    ok = await asyncio.to_thread(store_v18_calls.delete_log, uid, call_id)
    if not ok:
        raise deps.app_error(ERR_CHARACTER, "通话记录不存在", retryable=False)
    return {"deleted": True}


@router.post("/calls/{call_id}/redial")
async def redial_call(
    call_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """按记录返回重拨参数：character_id / kind / mode（mode 对齐 /calls 启动端点）。"""
    uid = int(user.id)
    row = await asyncio.to_thread(store_v18_calls.get_log, uid, call_id)
    if row is None:
        raise deps.app_error(ERR_CHARACTER, "通话记录不存在", retryable=False)
    kind = str(row["kind"])
    return {
        "call_id": "",
        "character_id": str(row["character_id"]),
        "kind": kind,
        "mode": "video" if kind == "video" else "audio",
    }
