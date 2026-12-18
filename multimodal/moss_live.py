"""MOSS-Live-1.1 实时音视频对话协议脚手架。

官方文档：https://platform.moss.cn/docs/reference/moss-live
端点：wss://api.mosi.cn/v1/realtime?model=moss-live-1.1&user=<stable_user>
鉴权：握手请求头 Authorization: Bearer <MOSS_API_KEY>（只在服务端建连）。

本模块先提供：
- 协议事件 / 二进制包构造器（audio 0x00 前缀、video 0x05/0x06 + 10 字节头）
- `MossLiveSession` 连接握手 / 会话配置 / 基本事件收发（供后续 A/B 与通话桥接复用）
- `probe_live()` 连通性探针（拿到 Key 后跑 `python -m multimodal.moss_ab live-probe`）

完整双工音频/视频采集与播放回执环路由通话页 / BFF 桥接层接入。
"""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any, Literal

from multimodal.moss_client import MossConfig, MossError

AUDIO_TAG = 0x00
CAMERA_TAG = 0x05
SCREEN_TAG = 0x06
VIDEO_HEADER = struct.Struct("<BQB")  # tag(1) + capture_samples(uint64 LE) + flags(1)

WsConnectFactory = Any  # Callable[[url, headers], async context manager]


def build_audio_packet(pcm_s16le: bytes) -> bytes:
    """tagged-v1 音频包：0x00 前缀 + 16 kHz 单声道 PCM16LE。"""
    if not pcm_s16le:
        raise ValueError("PCM 音频不能为空")
    return bytes([AUDIO_TAG]) + pcm_s16le


def build_video_packet(
    source: Literal["camera", "screen"],
    capture_samples: int,
    encoded_frame: bytes,
    *,
    keyframe: bool = False,
) -> bytes:
    """tagged-v1 视频包：10 字节头（tag + 采集采样计数 + 标志位）+ 编码帧。"""
    if source not in ("camera", "screen"):
        raise ValueError("source 只能是 camera / screen")
    if not encoded_frame:
        raise ValueError("视频帧不能为空")
    if not 0 <= int(capture_samples) < 2**64:
        raise ValueError("capture_samples 超出 uint64 范围")
    tag = CAMERA_TAG if source == "camera" else SCREEN_TAG
    header = VIDEO_HEADER.pack(tag, int(capture_samples), 1 if keyframe else 0)
    return header + encoded_frame


def build_attach_session(
    *,
    session_id: str | None = None,
    memory_scope: str | None = None,
    delegation: str | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"action": "attach_session"}
    if session_id:
        msg["session_id"] = session_id
    else:
        msg["session_id"] = None
    if memory_scope:
        msg["memory_scope"] = memory_scope
    if delegation:
        msg["delegation"] = {"type": delegation}
    return msg


def build_change_voice(voice_name: str) -> dict[str, Any]:
    if not voice_name.strip():
        raise ValueError("voice_name 不能为空")
    return {"action": "change_voice", "voice_name": voice_name}


def build_session_update(
    *,
    persona_name: str | None = None,
    persona_prompt: str | None = None,
    instructions: str | None = None,
    reply_language: str = "zh",
    scenario: str | dict[str, Any] | None = None,
    idle_timeout_s: int | None = None,
    wake_policy: str | dict[str, Any] | None = None,
) -> dict[str, Any]:
    session: dict[str, Any] = {"reply_language": reply_language}
    if persona_name or persona_prompt:
        persona: dict[str, Any] = {}
        if persona_name:
            persona["name"] = persona_name
        if persona_prompt:
            persona["prompt"] = persona_prompt
        session["persona"] = persona
    if instructions is not None:
        session["instructions"] = instructions
    if scenario is not None:
        session["scenario"] = scenario
    if idle_timeout_s is not None:
        if not 0 <= int(idle_timeout_s) <= 60:
            raise ValueError("idle_timeout_s 需在 0..60")
        session["idle_timeout_s"] = int(idle_timeout_s)
    if wake_policy is not None:
        session["wake_policy"] = wake_policy
    return {"action": "session.update", "session": session}


def build_media_mode() -> dict[str, Any]:
    return {"action": "media.mode", "binary_protocol": "tagged-v1"}


def build_media_configure(
    *,
    input_format: str = "pcm16",
    input_sample_rate: int = 16000,
    output_format: str = "mp3",
    output_sample_rate: int = 24000,
    output_bitrate: int | None = None,
    playback: Literal["client", "server"] = "client",
    video_codecs: list[str] | None = None,
    video_fps: int | None = None,
    video_bitrate_kbps: int | None = None,
    video_max_long_side: int | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "action": "media.configure",
        "input_audio": {"format": input_format, "sample_rate": int(input_sample_rate)},
        "output_audio": {"format": output_format, "sample_rate": int(output_sample_rate)},
        "playback": playback,
    }
    if output_bitrate is not None:
        msg["output_audio"]["bitrate"] = int(output_bitrate)
    if video_codecs:
        stream: dict[str, Any] = {"codecs": list(video_codecs)}
        if video_fps is not None:
            stream["fps"] = int(video_fps)
        if video_bitrate_kbps is not None:
            stream["bitrate_kbps"] = int(video_bitrate_kbps)
        if video_max_long_side is not None:
            stream["max_long_side"] = int(video_max_long_side)
        msg["video"] = {"stream": stream}
    return msg


def build_mic_state(enabled: bool) -> dict[str, Any]:
    return {"action": "mic_state", "enabled": bool(enabled)}


def build_video_state(source: Literal["camera", "screen"], enabled: bool) -> dict[str, Any]:
    if source not in ("camera", "screen"):
        raise ValueError("source 只能是 camera / screen")
    return {"action": "video.state", "source": source, "enabled": bool(enabled)}


def build_response_create(
    *,
    speech: str | None = None,
    instructions: str | None = None,
    call_ids: list[str] | None = None,
    interrupt: bool | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    provided = [x is not None for x in (speech, instructions, call_ids)]
    if sum(provided) != 1:
        raise ValueError("speech / instructions / call_ids 必须三选一")
    response: dict[str, Any] = {}
    if speech is not None:
        response["speech"] = speech
    if instructions is not None:
        response["instructions"] = instructions
    if call_ids is not None:
        response["call_ids"] = list(call_ids)
    if interrupt is not None:
        response["interrupt"] = bool(interrupt)
    msg: dict[str, Any] = {"action": "response.create", "response": response}
    if event_id:
        msg["event_id"] = event_id
    return msg


def build_session_close() -> dict[str, Any]:
    return {"action": "session.close"}


def build_playback_chunk_completed(run_id: str, turn_id: str, chunk_id: str) -> dict[str, Any]:
    return {
        "action": "playback.chunk.completed",
        "run_id": run_id,
        "turn_id": turn_id,
        "chunk_id": chunk_id,
    }


def build_playback_completed(run_id: str, turn_id: str) -> dict[str, Any]:
    return {"action": "playback.completed", "run_id": run_id, "turn_id": turn_id}


def build_playback_stopped(
    run_id: str, turn_id: str, played_audio_ms: int, *, reason: str = ""
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "action": "playback.stopped",
        "run_id": run_id,
        "turn_id": turn_id,
        "played_audio_ms": int(played_audio_ms),
    }
    if reason:
        msg["reason"] = reason
    return msg


class MossLiveSession:
    """MOSS-Live-1.1 WebSocket 会话骨架（连接 → attach → 配置 → 收发）。"""

    def __init__(
        self,
        config: MossConfig | None = None,
        *,
        user: str | None = None,
        ws_factory: WsConnectFactory | None = None,
        event_timeout: float = 60.0,
    ) -> None:
        self.config = config or MossConfig.from_env()
        self.user = user
        self._ws_factory = ws_factory
        self.event_timeout = event_timeout
        self._ws_cm: Any = None
        self._ws: Any = None
        self._closed = False
        self.session_id = ""
        self.media_config: dict[str, Any] = {}
        self.voice_id = ""
        self.last_events: list[dict[str, Any]] = []

    def _open(self, url: str, headers: dict[str, str]) -> Any:
        if self._ws_factory is not None:
            return self._ws_factory(url, headers)
        try:
            from websockets.asyncio.client import connect
        except ImportError as exc:  # pragma: no cover
            raise MossError("缺少 websockets 依赖，无法连接 MOSS Live", code="missing_dependency") from exc
        return connect(url, additional_headers=headers, open_timeout=15, max_size=16 * 1024 * 1024)

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            raise MossError("MOSS Live 会话未连接", code="not_connected")
        await self._ws.send(json.dumps(payload, ensure_ascii=False))

    async def _recv(self, timeout: float | None = None) -> dict[str, Any]:
        if self._ws is None:
            raise MossError("MOSS Live 会话未连接", code="not_connected")
        wait = self.event_timeout if timeout is None else timeout
        try:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=wait)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise MossError("等待 MOSS Live 事件超时", code="timeout") from exc
        except Exception as exc:  # noqa: BLE001
            raise MossError(f"MOSS Live 连接中断: {exc}", code="connection_closed") from exc
        if isinstance(raw, (bytes, bytearray)):
            raise MossError("等待 JSON 事件却收到二进制音频", code="protocol_error")
        try:
            event = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            raise MossError("MOSS Live 事件不是合法 JSON", code="protocol_error") from exc
        if not isinstance(event, dict):
            raise MossError("MOSS Live 事件结构异常", code="protocol_error")
        action = str(event.get("action") or "")
        self.last_events.append(event)
        if action == "error":
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            code = str(err.get("code") or "")
            message = str(err.get("message") or code or "MOSS Live error")
            raise MossError(message, code=code)
        return event

    async def wait_for(self, action: str, *, timeout: float | None = None) -> dict[str, Any]:
        while True:
            event = await self._recv(timeout)
            if event.get("action") == action:
                return event

    async def connect(self) -> dict[str, Any]:
        headers = self.config.auth_headers()
        url = self.config.ws_model_url(
            self.config.live_model,
            extra_query={"user": self.user} if self.user else None,
        )
        self._ws_cm = self._open(url, headers)
        self._ws = await self._ws_cm.__aenter__()
        await self._send(build_attach_session())
        attached = await self.wait_for("session_attached")
        data = attached.get("data") if isinstance(attached.get("data"), dict) else {}
        self.session_id = str(data.get("session_id") or "")
        return attached

    async def configure(
        self,
        *,
        persona_name: str | None = None,
        persona_prompt: str | None = None,
        instructions: str | None = None,
        reply_language: str = "zh",
        scenario: str | dict[str, Any] | None = None,
        idle_timeout_s: int | None = None,
        wake_policy: str | dict[str, Any] | None = None,
        voice_id: str | None = None,
        output_format: str = "mp3",
        output_sample_rate: int = 24000,
        input_format: str = "pcm16",
        input_sample_rate: int = 16000,
        playback: Literal["client", "server"] = "client",
        video_codecs: list[str] | None = None,
    ) -> dict[str, Any]:
        if voice_id:
            await self._send(build_change_voice(voice_id))
            await self.wait_for("voice_changed")
            self.voice_id = voice_id
        await self._send(
            build_session_update(
                persona_name=persona_name,
                persona_prompt=persona_prompt,
                instructions=instructions,
                reply_language=reply_language,
                scenario=scenario,
                idle_timeout_s=idle_timeout_s,
                wake_policy=wake_policy,
            )
        )
        updated = await self.wait_for("session.updated")
        data = updated.get("data") if isinstance(updated.get("data"), dict) else {}
        if data.get("error"):
            raise MossError(str(data["error"]), code="session_update_failed")
        await self._send(build_media_mode())
        await self._send(
            build_media_configure(
                input_format=input_format,
                input_sample_rate=input_sample_rate,
                output_format=output_format,
                output_sample_rate=output_sample_rate,
                playback=playback,
                video_codecs=video_codecs,
            )
        )
        configured = await self.wait_for("media.configured")
        media = configured.get("data") if isinstance(configured.get("data"), dict) else {}
        if media.get("error"):
            raise MossError(str(media["error"]), code="media_configure_failed")
        self.media_config = media
        return media

    async def enable_mic(self, enabled: bool) -> None:
        await self._send(build_mic_state(enabled))

    async def send_audio(self, pcm_s16le: bytes) -> None:
        if self._ws is None:
            raise MossError("MOSS Live 会话未连接", code="not_connected")
        await self._ws.send(build_audio_packet(pcm_s16le))

    async def send_video(
        self,
        source: Literal["camera", "screen"],
        capture_samples: int,
        encoded_frame: bytes,
        *,
        keyframe: bool = False,
    ) -> None:
        if self._ws is None:
            raise MossError("MOSS Live 会话未连接", code="not_connected")
        await self._send(build_video_state(source, True))
        await self._ws.send(
            build_video_packet(source, capture_samples, encoded_frame, keyframe=keyframe)
        )

    async def close(self, *, wait_receipt: bool = True) -> dict[str, Any] | None:
        if self._closed:
            return None
        self._closed = True
        closed_event: dict[str, Any] | None = None
        try:
            if self._ws is not None and wait_receipt:
                await self._send(build_session_close())
                try:
                    closed_event = await self.wait_for("session.closed", timeout=5.0)
                except MossError:
                    closed_event = None
        finally:
            if self._ws_cm is not None:
                try:
                    await self._ws_cm.__aexit__(None, None, None)
                finally:
                    self._ws = None
                    self._ws_cm = None
        return closed_event

    async def __aenter__(self) -> MossLiveSession:
        await self.connect()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()


async def probe_live(
    config: MossConfig | None = None,
    *,
    user: str = "probe",
    voice_id: str | None = None,
) -> dict[str, Any]:
    """连通性探针：握手 → 配置（不启用麦克风）→ 拿 media.configured → 正常关闭。"""
    session = MossLiveSession(config, user=user)
    await session.connect()
    try:
        media = await session.configure(
            persona_name="探针",
            instructions="这是连通性测试，不需要主动说话。",
            reply_language="zh",
            scenario={"preset": "cautious", "description": "连通性测试"},
            voice_id=voice_id,
        )
        return {
            "ok": True,
            "session_id": session.session_id,
            "voice_id": session.voice_id,
            "media": media,
        }
    finally:
        await session.close()


__all__ = [
    "AUDIO_TAG",
    "CAMERA_TAG",
    "SCREEN_TAG",
    "MossLiveSession",
    "build_attach_session",
    "build_audio_packet",
    "build_change_voice",
    "build_media_configure",
    "build_media_mode",
    "build_mic_state",
    "build_playback_chunk_completed",
    "build_playback_completed",
    "build_playback_stopped",
    "build_response_create",
    "build_session_close",
    "build_session_update",
    "build_video_packet",
    "build_video_state",
    "probe_live",
]
