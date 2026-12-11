from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("multimodal")
IMAGE_DESCRIBE_PROMPT = (
    "列出你在这张图片里看到的事实要素：场景/地点、人物（外貌动作表情）、"
    "物品、文字内容、氛围，用不超过150字的中文短句罗列；"
    "只写看得见的事实，不要总结、不要解说、不要推测拍摄者意图或情绪。"
)
_IMAGE_UNAVAILABLE_PLACEHOLDER = "[收到一张图片，无法解析]"
class MultimodalProcessor:
    def __init__(self, llm_gateway=None, asr_config: dict[str, Any] | None = None):
        self._llm = llm_gateway
        self._vision = VisionHandler(llm_gateway)
        self._asr = ASRHandler(asr_config)
        self._emoji = EmojiResponder()
    async def process(self, message: Any, message_type: str = "text") -> dict[str, Any]:
        if message_type == "image":
            return await self._vision.process(message)  # type: ignore[no-any-return]
        if message_type == "voice":
            return await self._asr.process(message)  # type: ignore[no-any-return]
        return {"text": str(message), "modality": "text", "original": message}
    def should_reply_with_emoji(self, emotion: str = "", affinity: int = 0) -> bool:
        return self._emoji.should_send(emotion, affinity)  # type: ignore[no-any-return]
    def get_emoji_reply(self, emotion: str = "") -> str | None:
        return self._emoji.get_emoji(emotion)  # type: ignore[no-any-return]
class VisionHandler:
    def __init__(self, llm_gateway=None):
        self._llm = llm_gateway
    async def process(self, image_data: Any) -> dict[str, Any]:
        if self._llm and hasattr(self._llm, 'chat'):
            try:
                from multimodal.image_attachment import to_data_url
                url = to_data_url(image_data) if isinstance(image_data, str) else None
                if not url:
                    return {
                        "text": _IMAGE_UNAVAILABLE_PLACEHOLDER,
                        "modality": "image",
                        "original": None,
                    }
                messages = [
                    {"role": "user", "content": [
                        {"type": "text", "text": IMAGE_DESCRIBE_PROMPT},
                        {"type": "image_url", "image_url": {"url": url}},
                    ]},
                ]
                description = await self._llm.chat(messages=messages)
                return {"text": description, "modality": "image", "original": None}
            except Exception as e:  # noqa: BLE001
                logger.warning("Vision processing failed: %s", e)
                return {"text": "[收到一张图片，视觉理解失败]", "modality": "image", "original": None}
        return {"text": "[收到一张图片]", "modality": "image", "original": None}
class ASRHandler:
    def __init__(self, asr_config: dict[str, Any] | None = None):
        cfg = asr_config or {}
        self._enabled = bool(cfg.get("enabled", False))
        self._api_base = (cfg.get("api_base") or "").rstrip("/")
        self._api_key = cfg.get("api_key") or ""
        self._model = cfg.get("model", "whisper-1")
        self._language = cfg.get("language", "zh")
        self._timeout = float(cfg.get("timeout", 30.0))
    async def process(self, audio_data: Any, source_format: str = "silk") -> dict[str, Any]:
        placeholder = {"text": "[语音消息，暂无法转文字]", "modality": "voice", "confidence": 0.0}
        if not self._enabled or not self._api_base:
            return placeholder
        raw = audio_data
        if isinstance(raw, str):
            import base64
            try:
                raw = base64.b64decode(raw)
            except Exception:
                return placeholder
        if not raw:
            return placeholder
        import asyncio

        from voice.audio_converter import AudioFormatConverter
        def _convert() -> tuple[bytes, str]:
            conv = AudioFormatConverter()
            wav = conv.to_wav(raw, source_format=source_format)
            if wav:
                return wav, "wav"
            return raw, source_format
        try:
            payload, fmt = await asyncio.to_thread(_convert)
        except Exception as e:
            logger.warning("ASR 音频转换失败: %s", e)
            return placeholder
        try:
            import httpx
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                files = {"file": (f"audio.{fmt}", payload, "audio/wav" if fmt == "wav" else "application/octet-stream")}
                data = {"model": self._model}
                if self._language:
                    data["language"] = self._language
                resp = await client.post(
                    f"{self._api_base}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self._api_key}"} if self._api_key else {},
                    files=files,
                    data=data,
                )
            if resp.status_code == 200:
                text = (resp.json() or {}).get("text", "").strip()
                if text:
                    return {"text": text, "modality": "voice", "confidence": 0.9}
                return placeholder
            logger.warning("ASR API %s: %s", resp.status_code, resp.text[:150])
            return placeholder
        except Exception as e:
            logger.warning("ASR 转录异常: %s", e)
            return placeholder
EMOTION_EMOJI_MAP = {
    "LOVELY": ["❤️", "💕", "😘", "🥰"],
    "HAPPY": ["😊", "😄", "🎉", "✨"],
    "PLAYFUL": ["😏", "😜", "🤭", "😝"],
    "CARING": ["🤗", "💕", "🌸", "☀️"],
    "SULLEN": ["哼", "😤", "🙄", "😒"],
}
EMOTION_NAME_MAP = {
    "撒娇": "LOVELY", "开心": "HAPPY", "调皮": "PLAYFUL",
    "温柔": "CARING", "傲娇": "SULLEN",
}
class EmojiResponder:
    def __init__(self, max_ratio: float = 0.1, min_affinity: int = 6):
        self.max_ratio = max_ratio
        self.min_affinity = min_affinity
        self._reply_count = 0
        self._emoji_count = 0
    def should_send(self, emotion: str = "", affinity: int = 0) -> bool:
        if affinity < self.min_affinity:
            return False
        emotion_upper = EMOTION_NAME_MAP.get(emotion, emotion).upper()
        if emotion_upper not in EMOTION_EMOJI_MAP:
            return False
        return not (self._reply_count > 0 and self._emoji_count / self._reply_count >= self.max_ratio)
    def get_emoji(self, emotion: str = "") -> str | None:
        import random
        emotion_upper = EMOTION_NAME_MAP.get(emotion, emotion).upper()
        emojis = EMOTION_EMOJI_MAP.get(emotion_upper)
        if emojis:
            self._reply_count += 1
            self._emoji_count += 1
            return random.choice(emojis)
        return None
