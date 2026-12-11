from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_MIME_BY_FORMAT: dict[str, str] = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
}
def coerce_ratio(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None
@dataclass(frozen=True)
class SynthesizedAudio:
    data: bytes
    fmt: str
    @property
    def mime(self) -> str:
        return _MIME_BY_FORMAT.get(self.fmt, "application/octet-stream")
    def __post_init__(self) -> None:
        if not isinstance(self.data, (bytes, bytearray)):
            raise TypeError("SynthesizedAudio.data 必须是 bytes")
        if not self.fmt:
            raise ValueError("SynthesizedAudio.fmt 不能为空")
    def __len__(self) -> int:
        return len(self.data)
def voice_result_payload(audio: SynthesizedAudio | None) -> dict | None:
    if audio is None:
        return None
    return {"data": audio.data, "format": audio.fmt, "mime": audio.mime}
def coerce_voice_payload(payload: object) -> tuple[bytes, str]:
    if not isinstance(payload, dict):
        raise TypeError(f"voice payload 必须是 dict，实得 {type(payload).__name__}")
    data = payload.get("data")
    fmt = payload.get("format")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("voice payload 缺少非空 data 字节")
    if not isinstance(fmt, str) or not fmt:
        raise ValueError("voice payload 缺少 format 字符串")
    return bytes(data), fmt
