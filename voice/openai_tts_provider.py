"""OpenAI 兼容 TTS Provider（2026-12-10 多引擎接线批）。

用户反馈「语音引擎也不一定是非要小米的模型」。此前 ``TTSManager`` 只构造
``MiMoTTSProvider``，``engine`` 配置写死 ``mimo-tts``，等于把语音能力绑在
单一供应商上。本 Provider 走广泛兼容的 OpenAI ``/audio/speech`` 协议：

    POST {base_url}/audio/speech
    {"model": "...", "input": "...", "voice": "...", "response_format": "mp3"}

兼容 OpenAI、SiliconFlow、以及大量 OpenAI 兼容网关。它只负责「另一条可用
的云端出口」，不替换 MiMo 的角色音色能力（角色克隆/设计仍由 MiMo 承担）。
"""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from .audio_result import SynthesizedAudio
from .tts_provider_base import TTSProviderBase

logger = logging.getLogger("voice.openai_tts")

# 与 MiMo 一致的情绪 → 语速映射（只取三家通用参数 speed，不伪造音色）
_EMOTION_SPEED: dict[str, float] = {
    "开心": 1.08,
    "撒娇": 0.95,
    "温柔": 0.92,
    "伤心": 0.88,
    "生气": 1.1,
    "害怕": 1.05,
    "害羞": 0.95,
    "傲娇": 1.0,
    "吃醋": 1.0,
    "调皮": 1.06,
    "疲惫": 0.9,
    "平常": 1.0,
}


class OpenAITTSProvider(TTSProviderBase):
    """OpenAI 兼容 ``/audio/speech`` 协议的通用 TTS 出口。"""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"
    DEFAULT_MODEL = "gpt-4o-mini-tts"
    DEFAULT_VOICE = "alloy"

    def __init__(
        self,
        api_key: str,
        base_url: str = "",
        model: str = DEFAULT_MODEL,
        voice: str = DEFAULT_VOICE,
        response_format: str = "mp3",
        timeout: float = 30.0,
        extra_headers: dict[str, str] | None = None,
    ):
        self._api_key = str(api_key or "").strip()
        self._base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self._model = model or self.DEFAULT_MODEL
        self._voice = voice or self.DEFAULT_VOICE
        fmt = (response_format or "mp3").lower()
        self._response_format = fmt if fmt in {"mp3", "wav"} else "mp3"
        self._timeout = float(timeout or 30.0)
        self._extra_headers = dict(extra_headers or {})
        self._last_error: str | None = None

    @property
    def name(self) -> str:
        return "openai-tts"

    async def synthesize(self, text: str, **kwargs) -> SynthesizedAudio | None:
        if not text or not self._api_key:
            return None

        payload: dict[str, Any] = {
            "model": kwargs.get("model") or self._model,
            "input": text,
            "voice": kwargs.get("voice") or self._voice,
            "response_format": self._response_format,
        }
        speed = kwargs.get("speed")
        if speed is None:
            speed = _EMOTION_SPEED.get(str(kwargs.get("emotion") or ""))
        try:
            speed_value = float(speed) if speed is not None else None
        except (TypeError, ValueError):
            speed_value = None
        if speed_value is not None:
            payload["speed"] = max(0.25, min(4.0, speed_value))

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            **self._extra_headers,
        }
        url = f"{self._base_url}/audio/speech"
        timeout = aiohttp.ClientTimeout(total=self._timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session, session.post(
                url, json=payload, headers=headers
            ) as resp:
                body = await resp.read()
                if resp.status != 200:
                    detail = body[:300].decode("utf-8", errors="replace")
                    self._last_error = f"HTTP {resp.status}: {detail}"
                    logger.warning("OpenAI TTS 合成失败: %s", self._last_error)
                    return None
                if not body:
                    self._last_error = "空响应体"
                    return None
        except Exception as exc:  # noqa: BLE001 - 供应商侧异常统一降级
            self._last_error = str(exc)
            logger.warning("OpenAI TTS 请求异常: %s", exc)
            return None

        self._last_error = None
        return SynthesizedAudio(data=body, fmt=self._response_format)

    def health_check(self) -> dict:
        available = bool(self._api_key and self._base_url)
        return {
            "available": available,
            "engine": self.name,
            "model": self._model,
            "voice": self._voice,
            "base_url": self._base_url,
            "last_error": self._last_error,
        }
