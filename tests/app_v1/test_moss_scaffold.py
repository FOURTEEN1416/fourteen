"""MOSS 接入脚手架离线测试（不需要 MOSS_API_KEY，不访问外网）。

覆盖：配置/鉴权、MOSS-VL-1.0 上传 + /v1/responses 请求体/响应解析/错误映射、
MOSS-VL-Realtime-1.0 协议状态机（假 WebSocket）、MOSS-Live-1.1 握手配置与二进制包格式。
"""

from __future__ import annotations

import asyncio
import json
import struct
from collections import deque
from typing import Any

import httpx
import pytest

from multimodal.moss_client import (
    MossConfig,
    MossError,
    MossMediaSource,
    MossVLClient,
)
from multimodal.moss_live import (
    MossLiveSession,
    build_audio_packet,
    build_media_configure,
    build_response_create,
    build_session_update,
    build_video_packet,
)
from multimodal.moss_realtime import MossVLRealtimeClient


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_config_defaults_and_env_overrides() -> None:
    default = MossConfig.from_env({})
    assert default.configured is False
    assert default.api_base == "https://api.mosi.cn"
    assert default.ws_url == "wss://api.mosi.cn/v1/realtime"
    assert default.vl_model == "moss-vl-1.0"
    assert default.vl_realtime_model == "moss-vl-realtime-1.0"
    assert default.live_model == "moss-live-1.1"

    override = MossConfig.from_env(
        {
            "MOSS_API_KEY": "  test-key  ",
            "MOSS_API_BASE": "https://example.test/",
            "MOSS_WS_URL": "wss://example.test/v1/realtime?x=1",
            "MOSS_VL_MODEL": "moss-vl-1.0-2026-07-08",
            "MOSS_VL_REALTIME_MODEL": "moss-vl-realtime-1.0-2026-09-09",
            "MOSS_LIVE_MODEL": "moss-live-1.1-2026-12-03",
            "MOSS_TIMEOUT_SECONDS": "30",
        }
    )
    assert override.configured is True
    assert override.api_key == "test-key"
    assert override.api_base == "https://example.test"
    assert override.timeout == 30.0
    assert override.auth_headers() == {"Authorization": "Bearer test-key"}
    url = override.ws_model_url(override.live_model, extra_query={"user": "u 1"})
    assert url.startswith("wss://example.test/v1/realtime?")
    assert "model=moss-live-1.1-2026-12-03" in url
    assert "user=u+1" in url
    assert "x=1" in url

    with pytest.raises(MossError) as err:
        default.auth_headers()
    assert err.value.code == "missing_api_key"


def test_understand_image_uploads_file_then_calls_responses() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers.get("authorization") == "Bearer test-key"
        if request.url.path == "/v1/files":
            body = request.content
            assert b'name="purpose"' in body and b"image" in body
            assert b'name="file"' in body and b"JPEGDATA" in body
            return httpx.Response(
                200,
                json={"id": "file_img_1", "object": "file", "purpose": "image"},
            )
        if request.url.path == "/v1/responses":
            payload = json.loads(request.content)
            assert payload == {
                "model": "moss-vl-1.0",
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": "描述图片"},
                            {"type": "input_image", "file_id": "file_img_1"},
                        ],
                    }
                ],
                "max_output_tokens": 512,
            }
            return httpx.Response(
                200,
                json={
                    "id": "resp_1",
                    "object": "response",
                    "status": "completed",
                    "model": "moss-vl-1.0",
                    "output": [
                        {
                            "id": "msg_1",
                            "type": "message",
                            "content": [
                                {"type": "output_text", "text": "一只白猫抱着红心"}
                            ],
                        }
                    ],
                    "usage": {"total_tokens": 100},
                },
            )
        raise AssertionError(f"unexpected path {request.url.path}")

    async def _run_case() -> None:
        cfg = MossConfig(api_key="test-key")
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as hc:
            client = MossVLClient(cfg, http_client=hc)
            result = await client.understand_image(
                "描述图片",
                MossMediaSource.from_bytes(b"JPEGDATA", "cat.jpg"),
                max_output_tokens=512,
            )
        assert result.text == "一只白猫抱着红心"
        assert result.status == "completed"
        assert result.model == "moss-vl-1.0"
        assert result.usage["total_tokens"] == 100

    _run(_run_case())
    assert [r.url.path for r in seen] == ["/v1/files", "/v1/responses"]


def test_understand_video_accepts_public_url_without_upload() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        payload = json.loads(request.content)
        content = payload["input"][0]["content"]
        assert content[1] == {
            "type": "input_video",
            "video_url": "https://cdn.example.test/clip.mp4",
        }
        return httpx.Response(
            200,
            json={
                "id": "resp_v",
                "status": "completed",
                "model": "moss-vl-1.0",
                "output": [
                    {"content": [{"type": "output_text", "text": "一只猫跳上桌子"}]}
                ],
                "usage": {"total_tokens": 60},
            },
        )

    async def _run_case() -> None:
        cfg = MossConfig(api_key="test-key")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            client = MossVLClient(cfg, http_client=hc)
            result = await client.understand_video(
                "按时间顺序描述",
                MossMediaSource.from_url("https://cdn.example.test/clip.mp4"),
            )
        assert result.text == "一只猫跳上桌子"

    _run(_run_case())
    assert seen_paths == ["/v1/responses"]


def test_request_validation_enforces_media_rules() -> None:
    cfg = MossConfig(api_key="test-key")
    client = MossVLClient(cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(500)))

    async def _run_case() -> None:
        with pytest.raises(ValueError, match="1..5"):
            await client.understand_images(
                "比较",
                [MossMediaSource.from_file_id(f"f{i}") for i in range(6)],
            )
        with pytest.raises(ValueError, match="三选一|只能提供"):
            await client.understand_image(
                "描述",
                MossMediaSource(data=b"x", file_id="f1"),
            )
        with pytest.raises(ValueError, match="不能混传"):
            await client.create_response(
                content=[
                    {"type": "input_text", "text": "描述"},
                    {"type": "input_image", "file_id": "f1"},
                    {"type": "input_video", "file_id": "f2"},
                ]
            )
        with pytest.raises(ValueError, match="最多 1 个视频"):
            await client.create_response(
                content=[
                    {"type": "input_text", "text": "描述"},
                    {"type": "input_video", "file_id": "f1"},
                    {"type": "input_video", "file_id": "f2"},
                ]
            )

    _run(_run_case())


def test_error_and_incomplete_response_mapping() -> None:
    def error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": "rate_limit_exceeded",
                    "type": "rate_limit_error",
                    "message": "too many requests",
                }
            },
        )

    async def _error_case() -> None:
        cfg = MossConfig(api_key="test-key")
        async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as hc:
            client = MossVLClient(cfg, http_client=hc)
            with pytest.raises(MossError) as err:
                await client.understand_image(
                    "描述", MossMediaSource.from_file_id("f1")
                )
        assert err.value.status_code == 429
        assert err.value.code == "rate_limit_exceeded"

    _run(_error_case())

    def incomplete_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "resp_inc",
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "model": "moss-vl-1.0",
                "output": [{"content": [{"type": "output_text", "text": "半截文本"}]}],
            },
        )

    async def _incomplete_case() -> None:
        cfg = MossConfig(api_key="test-key")
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(incomplete_handler)
        ) as hc:
            client = MossVLClient(cfg, http_client=hc)
            result = await client.understand_image(
                "描述", MossMediaSource.from_file_id("f1")
            )
        assert result.status == "incomplete"
        assert result.incomplete_reason == "max_output_tokens"
        assert result.text == "半截文本"

    _run(_incomplete_case())


class _FakeVlSocket:
    """按 VL-Realtime 协议回包的最小假 WebSocket 服务端。"""

    def __init__(self) -> None:
        self.inbox: deque[str] = deque([json.dumps({"type": "session.created"})])
        self.sent: list[Any] = []
        self._pending_frame_seq: int | None = None

    async def send(self, payload: Any) -> None:
        self.sent.append(payload)
        if isinstance(payload, (bytes, bytearray)):
            assert self._pending_frame_seq is not None
            self.inbox.append(
                json.dumps(
                    {"type": "input.frame.accepted", "seq_no": self._pending_frame_seq}
                )
            )
            self._pending_frame_seq = None
            return
        msg = json.loads(payload)
        etype = msg.get("type")
        if etype == "session.configure":
            self.inbox.append(
                json.dumps({"type": "session.configured", "max_frame_bytes": 4096})
            )
            self.inbox.append(json.dumps({"type": "session.ready"}))
        elif etype == "input.frame":
            self._pending_frame_seq = int(msg["seq_no"])
            self.inbox.append(
                json.dumps({"type": "input.frame.ready", "seq_no": msg["seq_no"]})
            )
        elif etype == "input.prompt":
            self.inbox.append(json.dumps({"type": "response.text.delta", "delta": "画面"}))
            self.inbox.append(
                json.dumps({"type": "response.text.delta", "delta": "里有只白猫"})
            )
            self.inbox.append(json.dumps({"type": "response.done", "turn_id": 1}))
            self.inbox.append(
                json.dumps(
                    {
                        "type": "session.done",
                        "reason": "completed",
                        "usage": {"total_tokens": 12},
                    }
                )
            )

    async def recv(self) -> str:
        return self.inbox.popleft()


class _FakeConnect:
    def __init__(self, ws: Any) -> None:
        self.ws = ws

    async def __aenter__(self) -> Any:
        return self.ws

    async def __aexit__(self, *_exc: object) -> None:
        return None


def test_vl_realtime_protocol_sequence() -> None:
    cfg = MossConfig(api_key="test-key")
    fake_ws = _FakeVlSocket()
    captured: dict[str, Any] = {}

    def factory(url: str, headers: dict[str, str]) -> _FakeConnect:
        captured["url"] = url
        captured["headers"] = headers
        return _FakeConnect(fake_ws)

    async def _run_case() -> Any:
        client = MossVLRealtimeClient(cfg, ws_factory=factory, event_timeout=2.0)
        return await client.describe_frames(
            [b"\xff\xd8frame0", b"\xff\xd8frame1"], "画面里有什么？"
        )

    result = _run(_run_case())
    assert result.text == "画面里有只白猫"
    assert result.frames == 2
    assert result.done_reason == "completed"
    assert result.usage == {"total_tokens": 12}
    assert "model=moss-vl-realtime-1.0" in captured["url"]
    assert captured["headers"] == {"Authorization": "Bearer test-key"}

    types = [
        json.loads(m).get("type")
        for m in fake_ws.sent
        if isinstance(m, str)
    ]
    assert types == [
        "session.configure",
        "input.frame",
        "input.frame",
        "input.prompt",
    ]
    frame_msgs = [
        json.loads(m)
        for m in fake_ws.sent
        if isinstance(m, str) and json.loads(m).get("type") == "input.frame"
    ]
    assert [m["seq_no"] for m in frame_msgs] == [0, 1]
    assert [m["timestamp"] for m in frame_msgs] == [0.0, 1.0]
    prompt_msg = json.loads(fake_ws.sent[-1])
    assert prompt_msg["seq_no"] == 2 and prompt_msg["final"] is True
    binary = [m for m in fake_ws.sent if isinstance(m, (bytes, bytearray))]
    assert binary == [b"\xff\xd8frame0", b"\xff\xd8frame1"]


def test_live_packet_builders_and_validation() -> None:
    assert build_audio_packet(b"\x01\x02") == b"\x00\x01\x02"

    packet = build_video_packet("camera", 16000, b"FRAME", keyframe=True)
    assert len(packet) == 10 + len(b"FRAME")
    assert packet[0] == 0x05
    assert struct.unpack("<Q", packet[1:9])[0] == 16000
    assert packet[9] == 1
    assert packet[10:] == b"FRAME"

    screen_packet = build_video_packet("screen", 32000, b"F", keyframe=False)
    assert screen_packet[0] == 0x06
    assert screen_packet[9] == 0

    with pytest.raises(ValueError):
        build_audio_packet(b"")
    with pytest.raises(ValueError):
        build_video_packet("camera", 16000, b"")

    update = build_session_update(
        persona_name="林挽夏",
        persona_prompt="你是林挽夏。",
        instructions="用短句回答。",
        reply_language="zh",
        scenario={"preset": "normal"},
        idle_timeout_s=15,
        wake_policy={"type": "speech"},
    )
    assert update["action"] == "session.update"
    assert update["session"]["persona"]["name"] == "林挽夏"
    assert update["session"]["idle_timeout_s"] == 15
    with pytest.raises(ValueError):
        build_session_update(idle_timeout_s=99)

    media = build_media_configure(
        output_format="mp3",
        output_sample_rate=24000,
        video_codecs=["vp8"],
    )
    assert media["output_audio"] == {"format": "mp3", "sample_rate": 24000}
    assert media["video"]["stream"]["codecs"] == ["vp8"]

    with pytest.raises(ValueError):
        build_response_create()
    with pytest.raises(ValueError):
        build_response_create(speech="你好", instructions="说你好")
    req = build_response_create(speech="我来了", interrupt=True, event_id="e1")
    assert req == {
        "action": "response.create",
        "event_id": "e1",
        "response": {"speech": "我来了", "interrupt": True},
    }


class _FakeLiveSocket:
    def __init__(self) -> None:
        self.inbox: deque[str] = deque(
            [
                json.dumps(
                    {
                        "action": "session_attached",
                        "data": {
                            "session_id": "sess_1",
                            "memory_scope": "session",
                            "delegation": "none",
                        },
                    }
                )
            ]
        )
        self.sent: list[Any] = []

    async def send(self, payload: Any) -> None:
        self.sent.append(payload)
        msg = json.loads(payload)
        action = msg.get("action")
        if action == "change_voice":
            self.inbox.append(
                json.dumps({"action": "voice_changed", "data": {"name": msg["voice_name"]}})
            )
        elif action == "session.update":
            self.inbox.append(
                json.dumps(
                    {
                        "action": "session.updated",
                        "data": {"error": "", "tools": [], "reply_language": "zh"},
                    }
                )
            )
        elif action == "media.configure":
            self.inbox.append(
                json.dumps(
                    {
                        "action": "media.configured",
                        "data": {
                            "profile": "custom",
                            "output_audio": {
                                "format": "mp3",
                                "sample_rate": 24000,
                                "channels": 1,
                            },
                            "input_audio": {
                                "format": "pcm16",
                                "sample_rate": 16000,
                                "channels": 1,
                            },
                            "playback": "client",
                            "error": "",
                        },
                    }
                )
            )
        elif action == "session.close":
            self.inbox.append(
                json.dumps(
                    {
                        "action": "session.closed",
                        "data": {
                            "session_id": "sess_1",
                            "usage": {"audio_duration_ms": 0, "video_duration_ms": 0},
                        },
                    }
                )
            )

    async def recv(self) -> str:
        return self.inbox.popleft()


def test_live_session_handshake_configure_and_close() -> None:
    cfg = MossConfig(api_key="test-key")
    fake_ws = _FakeLiveSocket()
    captured: dict[str, Any] = {}

    def factory(url: str, headers: dict[str, str]) -> _FakeConnect:
        captured["url"] = url
        captured["headers"] = headers
        return _FakeConnect(fake_ws)

    async def _run_case() -> dict[str, Any]:
        session = MossLiveSession(cfg, user="user_42", ws_factory=factory, event_timeout=2.0)
        await session.connect()
        assert session.session_id == "sess_1"
        media = await session.configure(
            persona_name="林挽夏",
            persona_prompt="你是林挽夏。",
            instructions="口语短句。",
            voice_id="voice_1",
            video_codecs=["vp8"],
        )
        await session.enable_mic(False)
        closed = await session.close()
        assert closed is not None
        return media

    media = _run(_run_case())
    assert media["output_audio"]["format"] == "mp3"
    assert "model=moss-live-1.1" in captured["url"]
    assert "user=user_42" in captured["url"]
    assert captured["headers"] == {"Authorization": "Bearer test-key"}
    actions = [json.loads(x).get("action") for x in fake_ws.sent]
    assert actions == [
        "attach_session",
        "change_voice",
        "session.update",
        "media.mode",
        "media.configure",
        "mic_state",
        "session.close",
    ]
