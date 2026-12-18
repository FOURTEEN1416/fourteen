from __future__ import annotations

import asyncio
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("multimodal")

# in-process 模式下按模型目录复用同一个 recognizer 单例：旧实现每个 ASRHandler
# 实例各加载一次模型（每次转写都可能重新加载），这是通话冷启动 50s+ 的根源之一。
_LOCAL_RECOGNIZER_CACHE: dict[str, Any] = {}
_LOCAL_RECOGNIZER_FAILED: set[str] = set()
_LOCAL_RECOGNIZER_LOCK = threading.Lock()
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
    async def process(self, image_data: Any, prompt: str | None = None) -> dict[str, Any]:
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
                        {"type": "text", "text": prompt or IMAGE_DESCRIBE_PROMPT},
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
    """语音转文字。

    engine 取值：
    * ``local``：本地 sherpa-onnx SenseVoice 离线识别（模型目录自动发现 *.onnx 与
      tokens.txt；缺依赖 / 缺模型时返回占位结果并 warn，不崩聊天）。
    * ``openai`` / 默认：OpenAI 兼容 `/audio/transcriptions`（原 HTTP 分支保留）。
    """

    def __init__(self, asr_config: dict[str, Any] | None = None):
        cfg = asr_config or {}
        self._enabled = bool(cfg.get("enabled", False))
        self._engine = str(cfg.get("engine") or "openai").lower()
        self._api_base = (cfg.get("api_base") or "").rstrip("/")
        self._api_key = cfg.get("api_key") or ""
        self._model = cfg.get("model", "whisper-1")
        self._language = cfg.get("language", "zh")
        self._timeout = float(cfg.get("timeout", 30.0))
        self._model_dir = str(
            cfg.get("model_dir")
            or os.environ.get("AGF_ASR_MODEL_DIR")
            or "/opt/ai-girlfriend/models/sense-voice"
        )
        # 子进程模式：AGF_ASR_SUBPROCESS=1 时走 multimodal.asr_pool 的常驻 worker 池
        # （模型只加载一次，启动时 warm_asr 预热；worker 崩溃/超时由池在下一轮重拉）；
        # 默认 in-process 懒加载 + 进程内单例缓存 _LOCAL_RECOGNIZER_CACHE。
        self._subprocess = os.environ.get("AGF_ASR_SUBPROCESS", "0") == "1"
        self._recognizer: Any = None
        self._recognizer_failed = False

    async def process(self, audio_data: Any, source_format: str = "silk") -> dict[str, Any]:
        placeholder = {"text": "[语音消息，暂无法转文字]", "modality": "voice", "confidence": 0.0}
        if not self._enabled:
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
        if self._engine == "local":
            return await self._process_local(raw, source_format)
        return await self._process_openai(raw, source_format)

    # ── 本地 sherpa-onnx 引擎 ──────────────────────────────

    def _load_local(self) -> bool:
        if self._recognizer is not None:
            return True
        cache_key = self._model_dir
        with _LOCAL_RECOGNIZER_LOCK:
            cached = _LOCAL_RECOGNIZER_CACHE.get(cache_key)
            if cached is not None:
                self._recognizer = cached
                return True
            if self._recognizer_failed or cache_key in _LOCAL_RECOGNIZER_FAILED:
                return False
            try:
                import sherpa_onnx
            except ImportError:
                logger.warning("sherpa_onnx 未安装，本地 ASR 不可用（pip install sherpa-onnx）")
                self._recognizer_failed = True
                _LOCAL_RECOGNIZER_FAILED.add(cache_key)
                return False
            try:
                model_dir = Path(self._model_dir)
                onnx = next(model_dir.glob("*.onnx"), None)
                tokens = model_dir / "tokens.txt"
                if onnx is None or not tokens.exists():
                    logger.warning("本地 ASR 模型缺失: dir=%s", self._model_dir)
                    self._recognizer_failed = True
                    _LOCAL_RECOGNIZER_FAILED.add(cache_key)
                    return False
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(onnx),
                    tokens=str(tokens),
                    num_threads=1,
                    sample_rate=16000,
                    decoding_method="greedy_search",
                    provider="cpu",
                    language=self._language or "zh",
                    use_itn=True,
                )
                _LOCAL_RECOGNIZER_CACHE[cache_key] = self._recognizer
                return True
            except Exception as e:  # noqa: BLE001
                logger.warning("本地 ASR 初始化失败: %s", e)
                self._recognizer_failed = True
                _LOCAL_RECOGNIZER_FAILED.add(cache_key)
                return False

    async def _process_local(self, raw: bytes, source_format: str) -> dict[str, Any]:
        placeholder = {"text": "[语音消息，暂无法转文字]", "modality": "voice", "confidence": 0.0}
        if not self._subprocess and not await asyncio.to_thread(self._load_local):
            return placeholder
        try:
            from voice.audio_converter import AudioFormatConverter

            def _convert() -> bytes | None:
                conv = AudioFormatConverter()
                return conv.to_wav(raw, source_format=source_format, sample_rate=16000)

            wav = await asyncio.to_thread(_convert)
            if not wav:
                logger.warning("本地 ASR 音频转码失败 source=%s", source_format)
                return placeholder

            if self._subprocess:
                text = await asyncio.to_thread(self._run_subprocess, wav)
            else:
                import io
                import wave

                import numpy as np

                with wave.open(io.BytesIO(wav), "rb") as wf:
                    sample_rate = wf.getframerate()
                    frames = wf.readframes(wf.getnframes())
                samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0

                def _decode() -> str:
                    stream = self._recognizer.create_stream()
                    stream.accept_waveform(sample_rate, samples)
                    self._recognizer.decode_stream(stream)
                    return stream.result.text.strip()

                text = await asyncio.to_thread(_decode)
            if text:
                return {"text": text, "modality": "voice", "confidence": 0.9}
            return placeholder
        except Exception as e:  # noqa: BLE001
            logger.warning("本地 ASR 转录异常: %s", e)
            return placeholder

    def _run_subprocess(self, wav: bytes) -> str:
        """交给常驻 worker 池（模型只加载一次）；worker 异常由下一轮自动拉起。"""
        from multimodal import asr_pool

        return asr_pool.transcribe_wav(wav, self._model_dir, timeout=self._timeout)

    # ── OpenAI 兼容 HTTP 分支（保留）──────────────────────

    async def _process_openai(self, raw: bytes, source_format: str) -> dict[str, Any]:
        placeholder = {"text": "[语音消息，暂无法转文字]", "modality": "voice", "confidence": 0.0}
        if not self._api_base:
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


def warm_asr(asr_config: dict[str, Any] | None = None) -> bool:
    """启动预热 ASR：生产子进程模式拉起常驻 worker，in-process 模式加载单例。

    由应用启动后台线程调用（不阻塞端口就绪）；首通电话不再承担模型加载时间。
    """
    cfg = asr_config or {}
    if not bool(cfg.get("enabled", False)):
        return False
    if str(cfg.get("engine") or "openai").lower() != "local":
        return False
    model_dir = str(
        cfg.get("model_dir")
        or os.environ.get("AGF_ASR_MODEL_DIR")
        or "/opt/ai-girlfriend/models/sense-voice"
    )
    timeout = max(30.0, float(cfg.get("timeout", 60.0) or 60.0))
    if os.environ.get("AGF_ASR_SUBPROCESS", "0") == "1":
        from multimodal import asr_pool

        return asr_pool.warm(model_dir, timeout=timeout)
    handler = ASRHandler(dict(cfg, model_dir=model_dir))
    return handler._load_local()
