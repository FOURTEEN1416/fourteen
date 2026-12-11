from __future__ import annotations

import logging
from typing import Any

from .audio_result import SynthesizedAudio
from .tts_provider_base import TTSProviderBase

logger = logging.getLogger("voice.tts_manager")
class TTSManager:
    def __init__(self):
        self._providers: dict[str, TTSProviderBase] = {}
        self._current_engine: str | None = None
        self._enabled: bool = False
        self._last_error: str | None = None
        self._synthesize_count: int = 0
    async def initialize(self, config: dict[str, Any] | None = None) -> bool:
        if not config:
            self._enabled = False
            logger.info("TTS未配置，已禁用")
            return True
        self._enabled = config.get("enabled", False)
        if not self._enabled:
            return True
        mimo_cfg = config.get("mimo-tts", {})
        if mimo_cfg and mimo_cfg.get("api_key"):
            from .mimo_tts_provider import MiMoTTSProvider
            self._providers["mimo-tts"] = MiMoTTSProvider(
                api_key=mimo_cfg.get("api_key", ""),
                model=mimo_cfg.get("model", "mimo-v2.5-tts"),
                voice_id=mimo_cfg.get("voice_id", ""),
                timeout=mimo_cfg.get("timeout", 30.0),
                fallback_local=mimo_cfg.get("fallback_local", True),
                base_url=mimo_cfg.get("base_url"),
            )
            logger.info("MiMo TTS已配置: model=%s", mimo_cfg.get("model", "mimo-v2.5-tts"))
        openai_cfg = config.get("openai-tts", {})
        if isinstance(openai_cfg, dict) and openai_cfg.get("enabled", True):
            openai_key = str(openai_cfg.get("api_key") or "").strip()
            if openai_key:
                from .openai_tts_provider import OpenAITTSProvider
                self._providers["openai-tts"] = OpenAITTSProvider(
                    api_key=openai_key,
                    base_url=openai_cfg.get("base_url", ""),
                    model=openai_cfg.get("model", OpenAITTSProvider.DEFAULT_MODEL),
                    voice=openai_cfg.get("voice", OpenAITTSProvider.DEFAULT_VOICE),
                    response_format=openai_cfg.get("response_format", "mp3"),
                    timeout=openai_cfg.get("timeout", 30.0),
                    extra_headers=openai_cfg.get("extra_headers"),
                )
                logger.info(
                    "OpenAI 兼容 TTS 已配置: base=%s model=%s",
                    openai_cfg.get("base_url") or OpenAITTSProvider.DEFAULT_BASE_URL,
                    openai_cfg.get("model") or OpenAITTSProvider.DEFAULT_MODEL,
                )
        engine = config.get("engine", "mimo-tts")
        if engine in self._providers:
            self._current_engine = engine
        elif self._providers:
            self._current_engine = list(self._providers.keys())[0]
        else:
            logger.warning("TTS已启用但没有可用引擎（MiMo 缺 api_key / openai-tts 未配置）")
            self._enabled = False
            return False
        logger.info("TTS初始化完成: engine=%s, providers=%s",
                     self._current_engine, list(self._providers.keys()))
        return True
    @property
    def enabled(self) -> bool:
        return self._enabled
    @property
    def current_engine(self) -> str | None:
        return self._current_engine
    @property
    def available_engines(self) -> list[str]:
        return list(self._providers.keys())
    async def synthesize(
        self, text: str, emotion: str = "", **kwargs,
    ) -> SynthesizedAudio | None:
        if not self._enabled or not text:
            return None
        call_kwargs = dict(kwargs)
        if emotion:
            call_kwargs.setdefault("emotion", emotion)
        if self._current_engine and self._current_engine in self._providers:
            provider = self._providers[self._current_engine]
            result = await provider.synthesize(text, **call_kwargs)
            if result is not None and len(result) > 0:
                self._synthesize_count += 1
                self._last_error = None
                return result
            if result is not None:
                self._last_error = f"{self._current_engine} 返回空音频"
            else:
                self._last_error = f"{self._current_engine} 失败"
        for name, provider in self._providers.items():
            if name == self._current_engine:
                continue
            logger.info("TTS降级: %s → %s", self._current_engine, name)
            result = await provider.synthesize(text, **call_kwargs)
            if result is not None and len(result) > 0:
                self._current_engine = name
                self._synthesize_count += 1
                self._last_error = None
                return result
        logger.error("所有TTS引擎均失败")
        self._last_error = self._last_error or "所有引擎不可用"
        return None
    async def switch_engine(self, engine_name: str) -> bool:
        if engine_name not in self._providers:
            logger.warning("未知引擎: %s，可用: %s", engine_name, list(self._providers.keys()))
            return False
        self._current_engine = engine_name
        logger.info("TTS引擎切换到: %s", engine_name)
        return True
    def get_engine(self, name: str) -> TTSProviderBase | None:
        return self._providers.get(name)
    def health_check(self) -> dict[str, Any]:
        providers_health = {}
        for name, provider in self._providers.items():
            providers_health[name] = provider.health_check()
        return {
            "enabled": self._enabled,
            "current_engine": self._current_engine,
            "available_engines": list(self._providers.keys()),
            "providers": providers_health,
            "synthesize_count": self._synthesize_count,
            "last_error": self._last_error,
        }
