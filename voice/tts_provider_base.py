from __future__ import annotations

from abc import ABC, abstractmethod

from .audio_result import SynthesizedAudio


class TTSProviderBase(ABC):
    @abstractmethod
    async def synthesize(self, text: str, **kwargs) -> SynthesizedAudio | None:
        ...
    async def synthesize_stream(self, text: str, **kwargs):
        audio = await self.synthesize(text, **kwargs)
        if audio:
            yield audio
    @abstractmethod
    def health_check(self) -> dict:
        ...
    @property
    @abstractmethod
    def name(self) -> str:
        ...
    @property
    def supports_streaming(self) -> bool:
        return False
