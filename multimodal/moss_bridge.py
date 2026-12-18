"""MOSS 业务桥接层：视觉/视频理解主链路、Live 通话引擎、Realtime 熔断。

本模块只做「开关判定 + 协议编排 + 结果校验 + 降级信号」，不直接持有密钥；
密钥读取沿用 `multimodal.moss_client.MossConfig`（环境变量）。

环境变量（仅服务端，禁止进客户端 / 仓库 / 日志）：
- `MOSS_VISION_PRIMARY`  默认 `1`；`0`/`false`/`off` 时图片/视频理解回退现行 Agnes 链。
- `MOSS_LIVE_PRIMARY`    默认 `1`；`0`/`false`/`off` 时通话回退现行 ASR→LLM→TTS 链。
- `MOSS_RT_COOLDOWN_SECONDS`  VL-Realtime 熔断冷却秒数，默认 60。
- `MOSS_LIVE_TIMEOUT_SECONDS` 单次 Live 话轮整体超时，默认 20。

降级口径（与任务裁决一致）：缺 key / 401 / 403 / 429 / 5xx / 超时 / 空结果 /
状态非 completed，一律返回 `None` 或抛 `MossError`，由路由层回退现行链；
错误日志只带 code / status_code，绝不带 key。
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import time
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from multimodal.moss_client import (
    MossConfig,
    MossError,
    MossMediaSource,
    MossVLClient,
    MossVLResult,
)
from multimodal.moss_live import MossLiveSession
from multimodal.moss_realtime import MossVLRealtimeClient, VLRealtimeResult

logger = logging.getLogger("multimodal.moss_bridge")

# ── 视觉提示词：只描述实际可见，不推测、不脑补动作，短句限长 ──────────────

IMAGE_PROMPT = (
    "列出你在这张图片里实际可见的事实要素：场景/地点、人物（外貌、动作、表情）、"
    "物品、文字内容、氛围。只描述看得见的画面，不推测意图、不脑补动作、不写剧情；"
    "用不超过120字的中文短句。"
)

VIDEO_PROMPT = (
    "按时间顺序简洁描述视频里实际可见的场景、人物动作和变化。只描述看得见的画面，"
    "不推测、不脑补没发生的动作、不写剧情；用不超过150字的中文短句。"
)

# VL-Realtime 熔断状态（进程内；服务端恢复后冷却结束自动放行重试）。
_RT_COOLDOWN_SECONDS = 60.0
_RT_LOCK = asyncio.Lock()
_RT_LAST_FAILURE = 0.0


def _flag_enabled(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "off", "no"}


def vision_primary_enabled() -> bool:
    """图片/视频理解是否优先走 MOSS-VL（开关关闭或未配 key 时由调用方降级）。"""
    return _flag_enabled("MOSS_VISION_PRIMARY", default=True)


def live_primary_enabled() -> bool:
    """通话是否优先走 MOSS-Live（开关关闭时回退现行 ASR→LLM→TTS 链）。"""
    return _flag_enabled("MOSS_LIVE_PRIMARY", default=True)


def _valid_vl_result(result: MossVLResult | None) -> bool:
    if result is None:
        return False
    if str(result.status or "").lower() not in {"completed", ""}:
        return False
    return bool(result.text.strip())


async def _run_vl(
    kind: str,
    data: bytes,
    filename: str,
    prompt: str,
    config: MossConfig | None,
) -> MossVLResult | None:
    """统一封装一次 MOSS-VL 调用；不可用 / 失败 / 空结果返回 None（由调用方降级）。"""
    cfg = config or MossConfig.from_env()
    if not cfg.configured:
        logger.debug("MOSS_API_KEY 未配置，%s 理解走现行链", kind)
        return None
    started = time.perf_counter()
    try:
        async with MossVLClient(cfg) as client:
            if kind == "image":
                result = await client.understand_image(
                    prompt, MossMediaSource.from_bytes(data, filename)
                )
            else:
                result = await client.understand_video(
                    prompt, MossMediaSource.from_bytes(data, filename)
                )
    except MossError as exc:
        logger.warning(
            "MOSS %s 理解失败降级: code=%s status=%s", kind, exc.code, exc.status_code
        )
        return None
    except Exception as exc:  # noqa: BLE001 —— 网络/解析异常一律降级，不崩主链
        logger.warning("MOSS %s 理解异常降级: %s", kind, type(exc).__name__)
        return None
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    if not _valid_vl_result(result):
        logger.info(
            "MOSS %s 结果为空或未完成，降级现行链 status=%s", kind, result.status
        )
        return None
    logger.info("moss vision provider=moss kind=%s elapsed_ms=%d", kind, elapsed_ms)
    return result


async def describe_image(
    data: bytes,
    filename: str,
    *,
    config: MossConfig | None = None,
) -> MossVLResult | None:
    """图片理解：成功返回非空 completed 结果；否则 None（调用方回退 Agnes 链）。"""
    return await _run_vl("image", data, filename, IMAGE_PROMPT, config)


async def describe_video(
    data: bytes,
    filename: str,
    *,
    config: MossConfig | None = None,
) -> MossVLResult | None:
    """视频理解：成功返回非空 completed 结果；否则 None（调用方回退 5–8 帧链）。"""
    return await _run_vl("video", data, filename, VIDEO_PROMPT, config)


# ── VL-Realtime 熔断（当前服务端 response_failed，短熔断直接降级，不阻塞通话）──


def _cooldown_seconds() -> float:
    raw = os.environ.get("MOSS_RT_COOLDOWN_SECONDS")
    try:
        return max(1.0, float(raw or _RT_COOLDOWN_SECONDS))
    except ValueError:
        return _RT_COOLDOWN_SECONDS


async def rt_available() -> bool:
    """熔断是否放行 VL-Realtime 尝试；冷却期内直接 False（降级现行画面理解链）。"""
    async with _RT_LOCK:
        if _RT_LAST_FAILURE <= 0:
            return True
        return (time.monotonic() - _RT_LAST_FAILURE) >= _cooldown_seconds()


async def rt_record_failure() -> None:
    """记录一次 VL-Realtime 失败，开启冷却熔断。"""
    async with _RT_LOCK:
        globals()["_RT_LAST_FAILURE"] = time.monotonic()


async def rt_reset() -> None:
    """手动解除熔断（健康探测成功后调用）。"""
    async with _RT_LOCK:
        globals()["_RT_LAST_FAILURE"] = 0.0


async def describe_frames_realtime(
    frames: Sequence[bytes],
    prompt: str,
    *,
    system_prompt: str | None = None,
    config: MossConfig | None = None,
    ws_factory: Any = None,
) -> VLRealtimeResult | None:
    """预留入口：连续帧走 VL-Realtime 理解。

    熔断冷却期内 / 未配 key / 连接失败 / 空结果一律返回 `None`，直接降级现行
    画面理解链，不阻塞通话、不刷错误日志；服务端恢复后冷却结束自动放行重试。
    """
    if not await rt_available():
        return None
    cfg = config or MossConfig.from_env()
    if not cfg.configured:
        return None
    try:
        client = MossVLRealtimeClient(cfg, ws_factory=ws_factory)
        result = await client.describe_frames(
            list(frames), prompt, system_prompt=system_prompt
        )
    except MossError:
        await rt_record_failure()
        return None
    except Exception:  # noqa: BLE001 —— 协议/网络异常同样熔断降级
        await rt_record_failure()
        return None
    if not str(result.text or "").strip():
        await rt_record_failure()
        return None
    return result


# ── MOSS-Live 通话引擎 ─────────────────────────────────────


@dataclass
class LiveTurnResult:
    """一次 Live 话轮的兼容产物。

    - reply：助手回复文本（来自 output.transcript.done）；
    - audio：拼接后的下行音频（mp3/pcm16 原始字节，按 media.configured 协商）；
    - mime：下行音频 MIME；
    - transcript：用户转写（优先 MOSS input.transcript.done，否则传入的 ASR 文本）；
    - elapsed_ms：本次 Live 链路耗时；
    - chunks：下行音频块数量；
    - session_id：MOSS 会话 id（排障用，不外泄给前端以外的地方）。
    """

    reply: str
    audio: bytes = b""
    mime: str = "audio/mpeg"
    transcript: str = ""
    elapsed_ms: int = 0
    chunks: int = 0
    session_id: str = ""
    provider: str = "moss"
    duration_ms: int = 0


def _wav_to_pcm16(wav_bytes: bytes) -> bytes:
    """把 16k 单声道 WAV 剥成 PCM16LE 裸字节；格式不符抛 ValueError。"""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        if wf.getnchannels() != 1:
            raise ValueError("Live 上行音频需单声道")
        if wf.getcomptype() != "NONE":
            raise ValueError("Live 上行音频需 PCM 编码")
        return wf.readframes(wf.getnframes())


def _live_timeout() -> float:
    raw = os.environ.get("MOSS_LIVE_TIMEOUT_SECONDS")
    try:
        return max(3.0, float(raw or 20.0))
    except ValueError:
        return 20.0


async def run_live_turn(
    *,
    audio_bytes: bytes,
    source_format: str,
    persona_name: str,
    persona_prompt: str,
    instructions: str,
    user: str,
    voice_id: str | None = None,
    scenario: dict[str, Any] | str | None = None,
    config: MossConfig | None = None,
    ws_factory: Any = None,
) -> LiveTurnResult:
    """用 MossLiveSession 跑完一次「语音入 → 文本 + 音频出」的话轮。

    失败 / 超时 / 状态非 completed / 回复为空时抛 `MossError`，由路由层回退现行链；
    不在本函数内做降级，保证降级判定集中、可测。
    """
    from voice.audio_converter import AudioFormatConverter

    cfg = config or MossConfig.from_env()
    if not cfg.configured:
        raise MossError("MOSS_API_KEY 未配置", code="missing_api_key")

    started = time.perf_counter()
    # 1) 录音文件 → 16k 单声道 WAV → PCM16LE 裸字节。
    wav = await asyncio.to_thread(
        AudioFormatConverter().to_wav,
        audio_bytes,
        source_format=source_format,
        sample_rate=16000,
    )
    if not wav:
        raise MossError("上行音频转码失败", code="audio_convert_failed")
    try:
        pcm = _wav_to_pcm16(wav)
    except ValueError as exc:
        raise MossError(f"上行音频格式不符: {exc}", code="audio_format_invalid") from exc
    if not pcm:
        raise MossError("上行音频为空", code="audio_empty")

    session = MossLiveSession(cfg, user=user, ws_factory=ws_factory)
    reply_text = ""
    user_transcript = ""
    audio_chunks: list[bytes] = []
    output_mime = "audio/mpeg"
    try:
        await session.connect()
        media = await session.configure(
            persona_name=persona_name,
            persona_prompt=persona_prompt,
            instructions=instructions,
            reply_language="zh",
            scenario=scenario or {"preset": "normal"},
            voice_id=voice_id,
            output_format="mp3",
            output_sample_rate=24000,
            input_format="pcm16",
            input_sample_rate=16000,
            playback="server",
        )
        await session.enable_mic(True)
        out_audio = (media.get("output_audio") or {}) if isinstance(media, dict) else {}
        out_fmt = str(out_audio.get("format") or "mp3")
        output_mime = "audio/wav" if out_fmt == "pcm16" else "audio/mpeg"

        # 2) 上行 PCM：20ms 一块（640 字节 @16k）依次送入；录音已在本地完成，
        #    这里快送（实测 MOSS Live 可正确识别），末尾补 1.2s 静音触发判停。
        chunk_size = 640
        for offset in range(0, len(pcm), chunk_size):
            await session.send_audio(pcm[offset : offset + chunk_size])
        silence = b"\x00" * chunk_size
        for _ in range(60):
            await session.send_audio(silence)

        # 3) 下行：收字幕快照 + 二进制音频块，直到 response.ended 终态。
        async def _receive_turn() -> str:
            nonlocal reply_text, user_transcript
            status = ""
            while True:
                raw = await session._ws.recv()  # noqa: SLF001
                if isinstance(raw, (bytes, bytearray)):
                    audio_chunks.append(bytes(raw))
                    continue
                try:
                    event = json.loads(raw)
                except (TypeError, ValueError) as exc:
                    raise MossError(
                        "MOSS Live 事件不是合法 JSON", code="protocol_error"
                    ) from exc
                if not isinstance(event, dict):
                    raise MossError(
                        "MOSS Live 事件结构异常", code="protocol_error"
                    )
                action = str(event.get("action") or "")
                data = event.get("data") if isinstance(event.get("data"), dict) else {}
                if action == "input.transcript.done":
                    user_transcript = str(data.get("text") or user_transcript)
                elif action == "output.transcript.updated":
                    snapshot = str(data.get("text") or "")
                    if snapshot:
                        reply_text = snapshot
                elif action == "output.transcript.done":
                    reply_text = str(data.get("text") or reply_text)
                elif action == "response.audio.done":
                    pass
                elif action == "response.ended":
                    status = str(data.get("status") or "")
                    return status
                elif action == "response.interrupted":
                    status = "interrupted"
                    return status
                elif action == "session.closed":
                    return status or "closed"
                # 其它回执（playback.* / response.created / audio.context 等）不阻塞。

        status = await asyncio.wait_for(_receive_turn(), timeout=_live_timeout())

        # 4) 终态校验：completed 才算成功；failed / aborted / 空回复一律回退。
        if status != "completed":
            raise MossError(
                f"MOSS Live 回复终态异常: {status or 'unknown'}",
                code="live_status_not_completed",
            )
        reply_text = reply_text.strip()
        if not reply_text:
            raise MossError("MOSS Live 回复文本为空", code="live_empty_reply")
        audio = b"".join(audio_chunks)
        duration_ms = 0
        if audio:
            if out_fmt == "pcm16":
                sample_rate = int(out_audio.get("sample_rate") or 24000)
                duration_ms = int(len(audio) / max(1, sample_rate * 2) * 1000)
            else:
                bitrate = int(out_audio.get("bitrate") or 32000)
                if bitrate > 0:
                    duration_ms = int(len(audio) * 8 / bitrate * 1000)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        logger.info(
            "moss live provider=moss elapsed_ms=%d chunks=%d",
            elapsed_ms,
            len(audio_chunks),
        )
        return LiveTurnResult(
            reply=reply_text,
            audio=audio,
            mime=output_mime,
            transcript=user_transcript,
            elapsed_ms=elapsed_ms,
            chunks=len(audio_chunks),
            session_id=session.session_id,
            duration_ms=duration_ms,
        )
    except MossError:
        raise
    except asyncio.TimeoutError as exc:
        raise MossError("MOSS Live 话轮超时", code="timeout") from exc
    except Exception as exc:  # noqa: BLE001 —— transport/协议异常统一转 MossError 供路由回退
        logger.warning("MOSS Live 异常降级: %s", type(exc).__name__)
        raise MossError(f"MOSS Live 异常: {type(exc).__name__}", code="live_exception") from exc
    finally:
        with contextlib.suppress(Exception):
            await session.close()


__all__ = [
    "IMAGE_PROMPT",
    "VIDEO_PROMPT",
    "LiveTurnResult",
    "VLRealtimeResult",
    "describe_frames_realtime",
    "describe_image",
    "describe_video",
    "live_primary_enabled",
    "rt_available",
    "rt_record_failure",
    "rt_reset",
    "run_live_turn",
    "vision_primary_enabled",
]
