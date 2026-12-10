"""2026-12-10 语音多引擎批回归测试。

用户报障「语音引擎也不一定是非要小米的模型」。覆盖：
1. OpenAI 兼容 /audio/speech provider 的请求形状与错误处理；
2. TTSManager 按 config 同时构造 MiMo / openai-tts，并尊重 engine 选择；
3. 主引擎失败自动降级到另一引擎。
"""

from __future__ import annotations

import asyncio

import voice.openai_tts_provider as openai_tts_module
from voice.audio_result import SynthesizedAudio
from voice.openai_tts_provider import OpenAITTSProvider
from voice.tts_manager import TTSManager


class _FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"ID3fake") -> None:
        self.status = status
        self._body = body

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    last_payload: dict | None = None
    last_url: str | None = None
    last_headers: dict | None = None
    response = _FakeResponse()

    def __init__(self, *, timeout=None) -> None:
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def post(self, url, json=None, headers=None):
        type(self).last_url = url
        type(self).last_payload = json
        type(self).last_headers = headers
        return type(self).response


def test_openai_tts_sends_audio_speech_payload(monkeypatch):
    _FakeSession.response = _FakeResponse()
    monkeypatch.setattr(openai_tts_module.aiohttp, "ClientSession", _FakeSession)

    provider = OpenAITTSProvider(
        api_key="sk-test",
        base_url="https://tts.example.com/v1",
        model="tts-1",
        voice="nova",
    )
    audio = asyncio.run(provider.synthesize("你好呀", emotion="开心"))

    assert isinstance(audio, SynthesizedAudio)
    assert audio.fmt == "mp3" and audio.data == b"ID3fake"
    assert _FakeSession.last_url == "https://tts.example.com/v1/audio/speech"
    assert _FakeSession.last_payload is not None
    payload = _FakeSession.last_payload
    assert payload["model"] == "tts-1"
    assert payload["voice"] == "nova"
    assert payload["input"] == "你好呀"
    assert payload["response_format"] == "mp3"
    assert payload["speed"] > 1.0  # 开心 → 略快
    assert _FakeSession.last_headers["Authorization"] == "Bearer sk-test"


def test_openai_tts_returns_none_on_http_error(monkeypatch):
    _FakeSession.response = _FakeResponse(status=401, body=b'{"error":"bad key"}')
    monkeypatch.setattr(openai_tts_module.aiohttp, "ClientSession", _FakeSession)

    provider = OpenAITTSProvider(api_key="bad")
    assert asyncio.run(provider.synthesize("hi")) is None
    assert "401" in (provider.health_check().get("last_error") or "")


def test_manager_builds_multiple_engines_and_selects_configured(monkeypatch):
    class _StubMiMo:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        @property
        def name(self) -> str:
            return "mimo-tts"

        def health_check(self) -> dict:
            return {"available": True, "engine": "mimo-tts"}

    import voice.mimo_tts_provider as mimo_module

    monkeypatch.setattr(mimo_module, "MiMoTTSProvider", _StubMiMo)

    mgr = TTSManager()
    ok = asyncio.run(
        mgr.initialize(
            {
                "enabled": True,
                "engine": "openai-tts",
                "mimo-tts": {"api_key": "mimo-key"},
                "openai-tts": {
                    "enabled": True,
                    "api_key": "sk-test",
                    "base_url": "https://tts.example.com/v1",
                    "voice": "nova",
                },
            }
        )
    )
    assert ok is True
    assert set(mgr.available_engines) == {"mimo-tts", "openai-tts"}
    assert mgr.current_engine == "openai-tts"

    assert asyncio.run(mgr.switch_engine("mimo-tts")) is True
    assert mgr.current_engine == "mimo-tts"
    assert asyncio.run(mgr.switch_engine("nope")) is False


def test_manager_falls_back_to_other_engine():
    class _FailProvider:
        name = "primary"

        async def synthesize(self, text, **kwargs):
            return None

        def health_check(self) -> dict:
            return {"available": False, "engine": self.name}

    class _OkProvider:
        name = "backup"

        async def synthesize(self, text, **kwargs):
            return SynthesizedAudio(data=b"RIFF", fmt="wav")

        def health_check(self) -> dict:
            return {"available": True, "engine": self.name}

    mgr = TTSManager()
    mgr._enabled = True
    mgr._providers = {"primary": _FailProvider(), "backup": _OkProvider()}
    mgr._current_engine = "primary"

    audio = asyncio.run(mgr.synthesize("测试"))
    assert audio is not None and audio.fmt == "wav"
    assert mgr.current_engine == "backup"


def test_manager_no_engine_returns_false():
    mgr = TTSManager()
    ok = asyncio.run(
        mgr.initialize({"enabled": True, "engine": "openai-tts", "mimo-tts": {}, "openai-tts": {}})
    )
    assert ok is False
    assert mgr.enabled is False
