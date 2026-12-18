"""MOSS 桥接层离线测试（不联网、不读真实 key）。

覆盖：
① 视觉/视频理解：MOSS 成功返回结果；HTTP 错误 / 空结果 / 非 completed 降级 None；
② 开关：`MOSS_VISION_PRIMARY=0` / `MOSS_LIVE_PRIMARY=0` 关闭主链路；
③ VL-Realtime 熔断：冷却期直接跳过；连接失败开闸冷却，不阻塞通话；
④ MOSS-Live 话轮：假 WebSocket 跑完「语音入 → 文本 + mp3 出」；终态 failed /
   缺 key 抛 MossError，由路由层回退旧链；
⑤ 通话路由：Live 成功走 moss provider 并落历史/媒体；Live 失败回退旧链 provider=fallback。
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import wave
from collections import deque
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import deps as app_deps
from api.database import init_db
from multimodal import moss_bridge
from multimodal.moss_client import MossConfig, MossError, MossVLResult
from shisi.memory.legacy.structured_memory import StructuredMemory
from voice.audio_result import SynthesizedAudio


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ─�─ ① 视觉 / 视频理解主链路 ──────────────────────────────────────


class _FakeVLClient:
    """替身 VL 客户端：记录调用，返回预设结果或抛错。"""

    def __init__(self, result: MossVLResult | None = None, error: MossError | None = None) -> None:
        self._result = result
        self._error = error
        self.understand_calls: list[tuple[str, str]] = []

    async def __aenter__(self) -> _FakeVLClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return

    async def understand_image(self, prompt: str, source: Any) -> MossVLResult:
        self.understand_calls.append(("image", source.filename or ""))
        if self._error:
            raise self._error
        assert self._result is not None
        return self._result

    async def understand_video(self, prompt: str, source: Any) -> MossVLResult:
        self.understand_calls.append(("video", source.filename or ""))
        if self._error:
            raise self._error
        assert self._result is not None
        return self._result


def _install_fake_vl(
    monkeypatch: pytest.MonkeyPatch,
    fake: _FakeVLClient,
) -> None:
    monkeypatch.setattr(moss_bridge, "MossVLClient", lambda _cfg: fake)


def test_describe_image_success_returns_moss_result(monkeypatch: pytest.MonkeyPatch) -> None:
    result = MossVLResult(text="白色小猫抱着红色爱心", status="completed", usage={"total_tokens": 88})
    fake = _FakeVLClient(result=result)
    _install_fake_vl(monkeypatch, fake)

    async def _case() -> None:
        out = await moss_bridge.describe_image(
            b"JPEGDATA", "cat.jpg", config=MossConfig(api_key="k")
        )
        assert out is result
        assert fake.understand_calls == [("image", "cat.jpg")]

    _run(_case())


def test_describe_image_http_error_falls_back_none(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeVLClient(error=MossError("429", code="rate_limit", status_code=429))
    _install_fake_vl(monkeypatch, fake)

    async def _case() -> None:
        out = await moss_bridge.describe_image(
            b"x", "a.jpg", config=MossConfig(api_key="k")
        )
        assert out is None

    _run(_case())


def test_describe_video_incomplete_and_empty_fall_back_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    incomplete = MossVLResult(text="女孩在公园遛狗", status="incomplete")
    fake = _FakeVLClient(result=incomplete)
    _install_fake_vl(monkeypatch, fake)

    async def _case() -> None:
        out = await moss_bridge.describe_video(
            b"VIDDATA", "clip.mp4", config=MossConfig(api_key="k")
        )
        assert out is None

    _run(_case())

    empty = MossVLResult(text="   ", status="completed")
    fake2 = _FakeVLClient(result=empty)
    _install_fake_vl(monkeypatch, fake2)

    async def _case2() -> None:
        out = await moss_bridge.describe_video(
            b"VIDDATA", "clip.mp4", config=MossConfig(api_key="k")
        )
        assert out is None

    _run(_case2())


def test_describe_video_route_prefers_moss_output(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.app_v1 import routes_chat

    async def _fake(_data: bytes, _filename: str, **_kw: Any) -> MossVLResult:
        return MossVLResult(text="小猫抱着红心", status="completed")

    monkeypatch.setattr(moss_bridge, "describe_video", _fake)

    async def _case() -> None:
        out = await routes_chat._describe_video(b"VID")
        assert out == "[视频画面：小猫抱着红心]"

    _run(_case())


def test_prepare_inbound_image_moss_primary_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from api.app_v1 import routes_chat, threads
    from api.app_v1.contracts import MessageBody

    async def _moss_ok(_data: bytes, _filename: str, **_kw: Any) -> MossVLResult:
        return MossVLResult(text="白色小猫抱着红色爱心", status="completed")

    async def _moss_none(_data: bytes, _filename: str, **_kw: Any) -> None:
        return None

    async def _case() -> None:
        saved = threads.save_media(
            99, "image", "image/png", b"PNGDATA", duration_ms=0
        )
        body = MessageBody(message_type="image", media_id=saved["media_id"])
        monkeypatch.setattr(moss_bridge, "describe_image", _moss_ok)
        inbound = await routes_chat._prepare_inbound(99, body)
        assert inbound["text"] == "白色小猫抱着红色爱心"
        assert inbound["attachments"] == []

        monkeypatch.setattr(moss_bridge, "describe_image", _moss_none)
        inbound2 = await routes_chat._prepare_inbound(99, body)
        assert inbound2["text"] == "[图片]"
        assert inbound2["attachments"]

    _run(_case())


def test_vision_without_key_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    class _ShouldNotConnect:
        async def __aenter__(self) -> _ShouldNotConnect:
            nonlocal called
            called = True
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return

    monkeypatch.setattr(moss_bridge, "MossVLClient", lambda _cfg: _ShouldNotConnect())

    async def _case() -> None:
        out = await moss_bridge.describe_image(b"x", "a.jpg", config=MossConfig(api_key=""))
        assert out is None
        assert called is False

    _run(_case())


# ── ② 开关 ──────────────────────────────────────────────────────


def test_primary_flags_default_on_and_env_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MOSS_VISION_PRIMARY", raising=False)
    monkeypatch.delenv("MOSS_LIVE_PRIMARY", raising=False)
    assert moss_bridge.vision_primary_enabled() is True
    assert moss_bridge.live_primary_enabled() is True
    monkeypatch.setenv("MOSS_VISION_PRIMARY", "0")
    monkeypatch.setenv("MOSS_LIVE_PRIMARY", "off")
    assert moss_bridge.vision_primary_enabled() is False
    assert moss_bridge.live_primary_enabled() is False


# ── ③ VL-Realtime 熔断 ───────────────────────────────────────────


def test_realtime_breaker_open_skips_client(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _case() -> None:
        await moss_bridge.rt_record_failure()
        assert await moss_bridge.rt_available() is False
        factory_called = False

        def factory(_url: str, _headers: dict[str, str]) -> Any:
            nonlocal factory_called
            factory_called = True
            raise AssertionError("熔断期不应建连")

        result = await moss_bridge.describe_frames_realtime(
            [b"\xff\xd8frame"], "画面里有什么？",
            config=MossConfig(api_key="k"), ws_factory=factory,
        )
        assert result is None
        assert factory_called is False
        await moss_bridge.rt_reset()

    _run(_case())


def test_realtime_failure_opens_breaker_then_resets() -> None:
    class _BrokenConnect:
        async def __aenter__(self) -> Any:
            raise MossError("connection failed", code="connection_closed")

        async def __aexit__(self, *_exc: object) -> None:
            return None

    async def _case() -> None:
        await moss_bridge.rt_reset()
        factory = lambda _url, _headers: _BrokenConnect()  # noqa: E731
        result = await moss_bridge.describe_frames_realtime(
            [b"\xff\xd8frame"], "画面里有什么？",
            config=MossConfig(api_key="k"), ws_factory=factory,
        )
        assert result is None
        assert await moss_bridge.rt_available() is False
        await moss_bridge.rt_reset()
        assert await moss_bridge.rt_available() is True

    _run(_case())


# ── ④ MOSS-Live 话轮（假 WebSocket）─────────────────────────────


def _wav_pcm16(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


class _FakeLiveSocket:
    """按 Live 协议回包：attach → update → configure → 音频块 → 字幕 → ended。"""

    def __init__(
        self,
        *,
        ended_status: str = "completed",
        user_text: str = "我们出去走走吧。",
        reply_text: str = "好呀，出去透透气。",
    ) -> None:
        self.inbox: deque[str | bytes] = deque(
            [json.dumps({"action": "session_attached", "data": {"session_id": "sess_live"}})]
        )
        self.sent: list[Any] = []
        self._ended_status = ended_status
        self._user_text = user_text
        self._reply_text = reply_text

    async def send(self, payload: Any) -> None:
        self.sent.append(payload)
        if isinstance(payload, (bytes, bytearray)):
            self.inbox.append(
                json.dumps({"action": "input.transcript.done", "data": {"text": self._user_text}})
            )
            self.inbox.append(
                json.dumps({"action": "output.transcript.done", "data": {"text": self._reply_text}})
            )
            self.inbox.append(b"MP3CHUNK1")
            self.inbox.append(json.dumps({"action": "response.audio.done", "data": {}}))
            self.inbox.append(
                json.dumps({"action": "response.ended", "data": {"status": self._ended_status}})
            )
            return
        msg = json.loads(payload)
        action = msg.get("action")
        if action == "session.update":
            self.inbox.append(json.dumps({"action": "session.updated", "data": {"error": ""}}))
        elif action == "media.configure":
            self.inbox.append(
                json.dumps(
                    {
                        "action": "media.configured",
                        "data": {
                            "output_audio": {"format": "mp3", "sample_rate": 24000},
                            "input_audio": {"format": "pcm16", "sample_rate": 16000},
                            "error": "",
                        },
                    }
                )
            )

    async def recv(self) -> str | bytes:
        return self.inbox.popleft()


class _FakeConnect:
    def __init__(self, ws: _FakeLiveSocket) -> None:
        self.ws = ws

    async def __aenter__(self) -> _FakeLiveSocket:
        return self.ws

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _patch_wav(monkeypatch: pytest.MonkeyPatch) -> None:
    pcm = b"\x01\x00" * 320  # 0.2s @16k
    monkeypatch.setattr(
        "voice.audio_converter.AudioFormatConverter.to_wav",
        lambda self, audio_bytes, source_format, sample_rate=16000: _wav_pcm16(pcm, sample_rate),
    )


def test_live_turn_success_collects_reply_and_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_wav(monkeypatch)
    fake_ws = _FakeLiveSocket()
    cfg = MossConfig(api_key="test-key")

    async def _case() -> None:
        result = await moss_bridge.run_live_turn(
            audio_bytes=b"FAKEVOICE",
            source_format="wav",
            persona_name="十四",
            persona_prompt="你是十四。",
            instructions="口语短句。",
            user="u_1",
            config=cfg,
            ws_factory=lambda _url, _headers: _FakeConnect(fake_ws),
        )
        assert result.reply == "好呀，出去透透气。"
        assert result.transcript == "我们出去走走吧。"
        assert result.audio == b"MP3CHUNK1"
        assert result.chunks == 1
        assert result.mime == "audio/mpeg"
        assert result.provider == "moss"
        assert result.session_id == "sess_live"
        sent_actions = []
        for payload in fake_ws.sent:
            if isinstance(payload, str):
                sent_actions.append(json.loads(payload).get("action") or json.loads(payload).get("type"))
        assert "mic_state" in sent_actions
        configure_msgs = [
            json.loads(p)
            for p in fake_ws.sent
            if isinstance(p, str) and json.loads(p).get("action") == "media.configure"
        ]
        assert configure_msgs and configure_msgs[0]["playback"] == "server"
        # 上行 PCM 后还必须补静音块触发服务端判停。
        binary_chunks = [p for p in fake_ws.sent if isinstance(p, (bytes, bytearray))]
        assert len(binary_chunks) > 1
        assert binary_chunks[-1].endswith(b"\x00" * 640)

    _run(_case())


def test_live_turn_generic_transport_error_wrapped_as_moss_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_wav(monkeypatch)

    class _BrokenConnect:
        async def __aenter__(self) -> Any:
            raise OSError("socket down")

        async def __aexit__(self, *_exc: object) -> None:
            return None

    async def _case() -> None:
        with pytest.raises(MossError) as err:
            await moss_bridge.run_live_turn(
                audio_bytes=b"FAKEVOICE",
                source_format="wav",
                persona_name="十四",
                persona_prompt="你是十四。",
                instructions="口语短句。",
                user="u_1",
                config=MossConfig(api_key="test-key"),
                ws_factory=lambda _url, _headers: _BrokenConnect(),
            )
        assert err.value.code == "live_exception"

    _run(_case())


def test_live_turn_failed_status_raises_for_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_wav(monkeypatch)
    fake_ws = _FakeLiveSocket(ended_status="failed")
    cfg = MossConfig(api_key="test-key")

    async def _case() -> None:
        with pytest.raises(MossError) as err:
            await moss_bridge.run_live_turn(
                audio_bytes=b"FAKEVOICE",
                source_format="wav",
                persona_name="十四",
                persona_prompt="你是十四。",
                instructions="口语短句。",
                user="u_1",
                config=cfg,
                ws_factory=lambda _url, _headers: _FakeConnect(fake_ws),
            )
        assert err.value.code == "live_status_not_completed"

    _run(_case())


def test_live_turn_missing_key_raises() -> None:
    async def _case() -> None:
        with pytest.raises(MossError) as err:
            await moss_bridge.run_live_turn(
                audio_bytes=b"FAKEVOICE",
                source_format="wav",
                persona_name="十四",
                persona_prompt="你是十四。",
                instructions="口语短句。",
                user="u_1",
                config=MossConfig(api_key=""),
            )
        assert err.value.code == "missing_api_key"

    _run(_case())


def test_call_turn_live_success_uses_moss_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "moss_live_sync.sqlite3"))

    async def _run() -> None:
        live_result = moss_bridge.LiveTurnResult(
            reply="好呀，出去透透气。",
            audio=b"MP3SYNC",
            mime="audio/mpeg",
            transcript="我们出去走走吧。",
            elapsed_ms=520,
            chunks=2,
            session_id="sess_sync",
            duration_ms=1200,
        )

        async def _live(**_kw: Any) -> moss_bridge.LiveTurnResult:
            return live_result

        monkeypatch.setattr(moss_bridge, "run_live_turn", _live)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)

        class _NoASR:
            def __init__(self, _cfg: Any = None) -> None:
                raise AssertionError("MOSS 主链路成功时不应调用 ASR")

        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _NoASR)

        async with await _client() as c:
            orch = _Orch(sm)
            _stub_orch(monkeypatch, orch)
            headers = await _consented(c)
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/wav",
                    "data_base64": base64.b64encode(b"FAKEWAV").decode("ascii"),
                    "duration_ms": 4200,
                },
            )
            media_id = up.json()["media_id"]
            start = await c.post(
                f"{API_PREFIX}/calls",
                headers=headers,
                json={"character_id": "default", "mode": "audio"},
            )
            call_id = start.json()["call_id"]
            r = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn",
                headers=headers,
                json={"media_id": media_id, "duration_ms": 4200},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["provider"] == "moss"
            assert body["reply"] == "好呀，出去透透气。"
            assert body["transcript"] == "我们出去走走吧。"
            assert body["duration_ms"] == 1200
            assert len(body["segments"]) == 1
            assert base64.b64decode(body["audio_base64"]) == b"MP3SYNC"
            assert fake_tts.synced == []
            assert orch.memory.writes[-1]["user_msg"] == "我们出去走走吧。"

    asyncio.run(_run())


# ── ⑤ 通话路由：Live 成功 / 失败回退 ──────────────────────────────


class _FakeTTS:
    def __init__(self) -> None:
        self.synced: list[str] = []

    async def synthesize(self, text: str, emotion: str = "", **kw: Any) -> SynthesizedAudio:
        self.synced.append(text)
        return SynthesizedAudio(data=b"OPUSFAKEAUDIO", fmt="mp3")


class _FakeASR:
    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.cfg = cfg

    async def process(self, audio_data: Any, source_format: str = "") -> dict[str, Any]:
        return {"text": "我们出去走走吧。", "modality": "voice", "confidence": 0.9}


class _RecordingMemory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm
        self.writes: list[dict[str, Any]] = []

    def write_chat_history_sync(
        self,
        *,
        user_msg: str,
        reply: str,
        session_id: str = "",
        character_id: str = "",
        channel: str = "app",
        **_kw: Any,
    ) -> bool:
        self.writes.append(
            {"user_msg": user_msg, "reply": reply, "session_id": session_id, "cid": character_id}
        )
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.structured_memory.get_connection() as conn:
            for role, content in (("user", user_msg), ("assistant", reply)):
                conn.execute(
                    "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (role, content, session_id, character_id, stamp),
                )
        return True


class _Orch:
    def __init__(self, sm: StructuredMemory, reply: str = "我在呢") -> None:
        self.memory = _RecordingMemory(sm)
        self.components: dict[str, Any] = {"llm": object(), "memory": self.memory}
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    async def process_message(self, query: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"query": query, **kw})
        self.memory.write_chat_history_sync(
            user_msg=query, reply=self.reply,
            session_id=str(kw.get("session_id") or ""),
            character_id=str(kw.get("character_id") or ""),
        )
        return {"reply": self.reply, "emotion": {"label": "HAPPY"}}

    def process_message_stream(self, query: str, **kw: Any):
        self.calls.append({"query": query, **kw})
        self.memory.write_chat_history_sync(
            user_msg=query, reply=self.reply,
            session_id=str(kw.get("session_id") or ""),
            character_id=str(kw.get("character_id") or ""),
        )
        reply = self.reply

        async def _gen():
            step = 5
            for i in range(0, len(reply), step):
                yield {"type": "token", "content": reply[i : i + step]}
            yield {"type": "done", "reply": reply, "emotion": {"label": "HAPPY"}}

        return _gen()


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient) -> dict[str, str]:
    import uuid

    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"mb_{tag}@example.com",
            "username": f"mb_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mb_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


def _stub_orch(monkeypatch: pytest.MonkeyPatch, orch: _Orch) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", orch)
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])


def test_call_stream_live_success_uses_moss_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "moss_live.sqlite3"))

    async def _run() -> None:
        live_result = moss_bridge.LiveTurnResult(
            reply="好呀，出去透透气。",
            audio=b"MP3FAKE",
            mime="audio/mpeg",
            transcript="我们出去走走吧。",
            elapsed_ms=637,
            chunks=1,
            session_id="sess_live",
        )

        async def _live(**kw: Any) -> moss_bridge.LiveTurnResult:
            return live_result

        monkeypatch.setattr(moss_bridge, "run_live_turn", _live)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)

        async with await _client() as c:
            orch = _Orch(sm)
            _stub_orch(monkeypatch, orch)
            headers = await _consented(c)
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/wav",
                    "data_base64": base64.b64encode(b"FAKEWAV").decode("ascii"),
                    "duration_ms": 4200,
                },
            )
            media_id = up.json()["media_id"]
            start = await c.post(
                f"{API_PREFIX}/calls",
                headers=headers,
                json={"character_id": "default", "mode": "audio"},
            )
            call_id = start.json()["call_id"]
            r = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn/stream",
                headers=headers,
                json={"media_id": media_id, "duration_ms": 4200},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            assert events[0]["type"] == "transcript"
            assert events[0]["text"] == "我们出去走走吧。"
            segs = [e for e in events if e["type"] == "segment"]
            assert len(segs) == 1
            assert segs[0]["audio_base64"] == base64.b64encode(b"MP3FAKE").decode("ascii")
            done = events[-1]
            assert done["type"] == "done"
            assert done["provider"] == "moss"
            assert done["reply"] == "好呀，出去透透气。"
            assert len(done["segments"]) == 1
            # Live 路径不走旧 TTS；历史两行已写回。
            assert fake_tts.synced == []
            assert orch.memory.writes[-1]["user_msg"] == "我们出去走走吧。"
            assert orch.memory.writes[-1]["reply"] == "好呀，出去透透气。"
            got = await c.get(f"{API_PREFIX}/media/{segs[0]['media_id']}", headers=headers)
            assert got.status_code == 200
            assert got.content == b"MP3FAKE"

    asyncio.run(_run())


def test_call_stream_live_failure_falls_back_to_old_chain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "moss_fallback.sqlite3"))

    async def _run() -> None:
        async def _boom(**_kw: Any) -> moss_bridge.LiveTurnResult:
            raise MossError("live failed", code="live_status_not_completed")

        monkeypatch.setattr(moss_bridge, "run_live_turn", _boom)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)

        async with await _client() as c:
            orch = _Orch(sm, reply="今天天气真好呀，我们出去走走吧。")
            _stub_orch(monkeypatch, orch)
            headers = await _consented(c)
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/wav",
                    "data_base64": base64.b64encode(b"FAKEWAV").decode("ascii"),
                    "duration_ms": 2200,
                },
            )
            media_id = up.json()["media_id"]
            start = await c.post(
                f"{API_PREFIX}/calls",
                headers=headers,
                json={"character_id": "default", "mode": "audio"},
            )
            call_id = start.json()["call_id"]
            r = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn/stream",
                headers=headers,
                json={"media_id": media_id, "duration_ms": 2200},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            done = events[-1]
            assert done["type"] == "done"
            assert done["provider"] == "fallback"
            assert done["reply"] == "今天天气真好呀，我们出去走走吧。"
            segs = [e for e in events if e["type"] == "segment"]
            assert len(segs) >= 1
            # 旧链 TTS 逐短句合成。
            assert fake_tts.synced and all(len(t) <= 18 for t in fake_tts.synced)

    asyncio.run(_run())
