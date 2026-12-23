"""单聊：thread 历史 / messages 幂等发送 / stream SSE。

契约见 docs/app/contracts/02-app-v1-rest.md（§1 第 8–10 项、§2.5 AppMessage、
§3 幂等、§4 分页）与 03-realtime.md §1（单聊 SSE 事件序列）。

本文件只做 BFF 投影与转发，不含任何「导演 / 选人」逻辑；
路由前缀由 api/app_v1/router.py 统一加 /api/app/v1，此处不再写前缀。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agent_runtime import confirmations, file_parser, turn_runner
from api.app_v1 import deps, stickers, style, threads
from api.app_v1.contracts import (
    ERR_DUPLICATE,
    ERR_INPUT,
    ERR_INTERNAL,
    ERR_TIMEOUT,
    AppError,
    MessageBody,
    RecallBody,
)
from api.app_v1.routes_voice import resolve_character_voice
from api.app_v1.store_v18_chat import hidden_message_ids
from api.database import User
from multimodal import moss_bridge
from orchestrator.voice_detector import detect_voice_request
from utils.local_time import parse_storage_ts
from utils.reply_sanitizer import clean_reasoning
from utils.session_key import owner_of

logger = logging.getLogger("api.app_v1.routes_chat")

router = APIRouter(tags=["app-v1"])

# 情绪标签 → 表情包目录 id（契约 §3）。
_EMOTION_STICKER: dict[str, str] = {
    "LOVELY": "love",
    "HAPPY": "happy",
    "PLAYFUL": "happy",
    "CARING": "hug",
    "SULLEN": "angry",
}

_VIDEO_MIN_FRAMES = 5
_VIDEO_MAX_FRAMES = 8
_FFMPEG_TIMEOUT = 10.0


# ── 内部工具 ──────────────────────────────────────────────


def _new_id(prefix: str) -> str:
    """生成 App 侧消息标识（上游 process_message 不回传持久化 ID）。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _thread_id(cid: str) -> str:
    return f"chat:{cid}"


def _structured_memory(orch: Any) -> Any:
    """从编排器取结构化记忆句柄（与上游 chat_routes 同口径）。"""
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _ts_epoch(value: Any) -> int:
    """把存储时间戳解析成 UTC 纪元秒；无法解析时回退 0。"""
    parsed = parse_storage_ts(value)
    if parsed is None:
        return 0
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _emotion_payload(emotion: Any) -> dict[str, Any] | None:
    """上游情感态 → App emotion 事件负载；缺标签时不发 emotion 事件。"""
    if not isinstance(emotion, dict):
        return None
    label = str(emotion.get("primary_emotion") or emotion.get("label") or "")
    if not label:
        return None
    try:
        intensity = round(float(emotion.get("intensity") or 0.5), 2)
    except (TypeError, ValueError):
        intensity = 0.5
    return {"label": label, "intensity": intensity}


def _read_system_config() -> dict[str, Any]:
    """直读 config/system.yaml（与微信通道同口径；读不到返回空 dict）。"""
    try:
        import yaml

        cfg_path = Path(__file__).resolve().parent.parent.parent / "config" / "system.yaml"
        with open(cfg_path, encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except Exception:  # noqa: BLE001
        return {}


def _asr_config() -> dict[str, Any]:
    full = _read_system_config()
    ac = dict(((full.get("voice") or {}).get("asr")) or {})
    for k, v in list(ac.items()):
        if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
            ac[k] = os.environ.get(v[2:-1], "")
    return ac


def _image_mode() -> str:
    full = _read_system_config()
    return str(((full.get("multimodal") or {}).get("image") or {}).get("mode") or "auto")


def _media_filename(media_row: dict[str, Any]) -> str:
    """按 MIME 推一个上传文件名（MOSS /v1/files 用，仅取扩展名）。"""
    mime = str(media_row.get("mime") or "").lower()
    ext = "bin"
    for candidate, guess in (
        ("jpeg", "jpg"),
        ("jpg", "jpg"),
        ("png", "png"),
        ("gif", "gif"),
        ("webp", "webp"),
        ("mp4", "mp4"),
        ("webm", "webm"),
        ("mov", "mov"),
    ):
        if candidate in mime:
            ext = guess
            break
    return f"attachment.{ext}"


def _mime_to_format(mime: str) -> str:
    m = (mime or "").lower()
    if "mpeg" in m or "mp3" in m:
        return "mp3"
    if "wav" in m:
        return "wav"
    if "m4a" in m or ("mp4" in m and "audio" in m):
        return "m4a"
    if "aac" in m:
        return "aac"
    if "ogg" in m:
        return "ogg"
    if "opus" in m:
        return "opus"
    return "mp3"


def _emotion_label(emotion: Any) -> str:
    if not isinstance(emotion, dict):
        return ""
    return str(emotion.get("primary_emotion") or emotion.get("label") or "").upper()


def _pick_sticker(inbound: dict[str, Any], emotion: Any, reply_id: str) -> str | None:
    """按契约 §3 选本轮回复表情包；不满足条件返回 None。"""
    if inbound["message_type"] == "sticker":
        return inbound["sticker_id"]
    text = inbound["text"]
    if "表情包" in text or "发表情" in text:
        return _EMOTION_STICKER.get(_emotion_label(emotion), "hug")
    label = _emotion_label(emotion)
    if label in _EMOTION_STICKER:
        digest = hashlib.md5(reply_id.encode("utf-8")).hexdigest()
        if int(digest, 16) % 2 == 0:  # reply_id 哈希 50% 抽样，可复现
            return _EMOTION_STICKER[label]
    return None


def _estimate_voice_ms(data: bytes, fmt: str) -> int:
    if not data:
        return 0
    if str(fmt or "").lower().startswith("wav"):
        return int(len(data) / 32000 * 1000)
    return int(len(data) / 16000 * 1000)


async def _synthesize_voice_segment(
    user_id: int, text: str, emotion_label: str, character_id: str | None = None
) -> dict[str, Any] | None:
    """合成单个短句并落 app_media；失败返回 None。

    `character_id` 命中绑定音色时按该音色合成（`resolve_character_voice`），否则走引擎默认。
    """
    manager = deps.get_tts_manager_soft()
    if manager is None or not text:
        return None
    voice_id = resolve_character_voice(user_id, character_id) if character_id else None
    voice_kwargs: dict[str, Any] = {"voice_id": voice_id} if voice_id else {}
    try:
        audio = await manager.synthesize(text, emotion=emotion_label, **voice_kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("TTS 合成失败 user=%s: %s", user_id, exc)
        return None
    if audio is None or not getattr(audio, "data", None):
        return None
    data: bytes = audio.data
    mime = getattr(audio, "mime", "audio/mpeg") or "audio/mpeg"
    fmt = getattr(audio, "fmt", "") or ""
    duration_ms = _estimate_voice_ms(data, fmt)
    saved = threads.save_media(user_id, "voice", mime, data, duration_ms=duration_ms)
    return {
        "media_id": saved["media_id"],
        "mime": mime,
        "duration_ms": duration_ms,
        "audio_base64": base64.b64encode(data).decode("ascii"),
    }


async def _synthesize_voice_segments(
    user_id: int, reply_text: str, emotion: Any, character_id: str | None = None
) -> dict[str, Any] | None:
    """按真人短句逐段合成 TTS（每段 8–18 字），禁止整段长朗读。

    返回顶层兼容字段（=首段 audio/mime，duration_ms=总时长）与 `segments`
    完整列表（每段带独立 media_id/audio_base64/时长/文本）。全部失败返回 None。
    """
    label = _emotion_label(emotion)
    spoken = style.plan_voice_segments(reply_text)
    if not spoken:
        return None
    segments: list[dict[str, Any]] = []
    for text in spoken:
        one = await _synthesize_voice_segment(user_id, text, label, character_id)
        if one is None:
            continue
        segments.append({"index": len(segments), "text": text, **one})
    if not segments:
        return None
    first = segments[0]
    return {
        "media_id": first["media_id"],
        "mime": first["mime"],
        "duration_ms": sum(int(s.get("duration_ms") or 0) for s in segments),
        "audio_base64": first["audio_base64"],
        "segments": segments,
    }


async def _synthesize_voice(
    user_id: int, reply_text: str, emotion: Any, character_id: str | None = None
) -> dict[str, Any] | None:
    """兼容入口：内部一律走短句分段合成。"""
    return await _synthesize_voice_segments(user_id, reply_text, emotion, character_id)


def _extract_video_frame(path: str, ts: float) -> bytes | None:
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-y", "-ss", f"{ts:.3f}", "-i", path,
                "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
            ],
            capture_output=True,
            timeout=_FFMPEG_TIMEOUT,
        )
        if result.returncode == 0 and result.stdout:
            return result.stdout
        return None
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("视频抽帧失败 ts=%.3f: %s", ts, exc)
        return None


async def transcribe_voice_media(media_row: dict[str, Any]) -> str:
    """读取 app_media 的语音字节 → ASR 转写；失败回落固定占位（不抛）。"""
    from multimodal.multimodal_processor import ASRHandler

    media_mime = str(media_row.get("mime") or "")
    asr = ASRHandler(_asr_config())
    result = await asr.process(
        media_row["data"], source_format=_mime_to_format(media_mime)
    )
    voice_text = str(result.get("text") or "").strip()
    if not voice_text or voice_text.startswith("[语音消息"):
        return "[语音消息，暂无法转文字]"
    return voice_text


async def _describe_video(data: bytes) -> str:
    """按视频时长均匀抽 5–8 帧，按时间顺序逐帧描述并拼接画面变化。

    主链路优先 MOSS-VL 整视频理解；缺 key / 超时 / HTTP 错误 / 空结果 /
    状态非 completed 时自动降级下方 5–8 帧 + Agnes VisionHandler 现行链。
    """
    if moss_bridge.vision_primary_enabled():
        moss_result = await moss_bridge.describe_video(data, "clip.mp4")
        if moss_result is not None:
            return "[视频画面：" + moss_result.text + "]"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tf.write(data)
            tmp_path = tf.name
        duration = 0.0
        try:
            probe = await asyncio.to_thread(
                subprocess.run,
                [
                    "ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", tmp_path,
                ],
                capture_output=True, text=True, timeout=_FFMPEG_TIMEOUT,
            )
            duration = float((probe.stdout or "0").strip() or 0)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
            duration = 0.0
        if duration > 0.2:
            count = _VIDEO_MIN_FRAMES + min(
                _VIDEO_MAX_FRAMES - _VIDEO_MIN_FRAMES,
                int(duration // 6),
            )
            marks = [
                min(duration * (i + 0.5) / count, max(0.0, duration - 0.05))
                for i in range(count)
            ]
        else:
            marks = [0.0]
        frames: list[bytes] = []
        for ts in marks:
            frame = await asyncio.to_thread(_extract_video_frame, tmp_path, ts)
            if frame:
                frames.append(frame)
        if not frames:
            return "[视频消息]"
        from multimodal.multimodal_processor import VisionHandler

        llm = getattr(deps.orchestrator(), "components", {}).get("llm")
        vision = VisionHandler(llm)
        descs: list[str] = []
        total = len(frames)
        frame_prompt = (
            "这是视频按时间顺序抽取的第 {idx}/{total} 帧。"
            "用不超过 22 个字的一句中文，只写这一帧里看得见的主体和动作；"
            "不要联系其它帧、不要写“相对上一帧”“无法对比/无法判断”之类的话，不要猜剧情、不要分行。"
        )

        async def _describe_one(i: int, frame: bytes) -> tuple[int, str]:
            b64 = base64.b64encode(frame).decode("ascii")
            result = await vision.process(
                b64, prompt=frame_prompt.format(idx=i + 1, total=total)
            )
            desc = str(result.get("text") or "").strip()
            if not desc or desc.startswith("[收到一张图片"):
                return i, ""
            # 清理套话/编号前缀并压到一句短描述
            desc = desc.replace("\n", " ").strip()
            for prefix in (f"{i + 1}.", f"第{i + 1}帧：", f"第{i + 1}帧:", "画面："):
                if desc.startswith(prefix):
                    desc = desc[len(prefix):].strip()
            for boilerplate in ("相对上一帧", "与上一帧相比", "无法对比上一帧", "无法判断上一帧"):
                if desc.startswith(boilerplate):
                    desc = ""
            return i, desc[:36]

        results = await asyncio.gather(
            *(_describe_one(i, frame) for i, frame in enumerate(frames))
        )
        for i, desc in sorted(results, key=lambda item: item[0]):
            if desc:
                descs.append(f"{i + 1}.{desc}")
        if not descs:
            return "[视频消息]"
        return "[视频画面：按时间顺序 " + f"{total} 帧：" + "；".join(descs) + "]"
    except Exception as exc:  # noqa: BLE001
        logger.warning("视频理解失败: %s", exc)
        return "[视频消息]"
    finally:
        if tmp_path:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


async def _prepare_inbound(user_id: int, body: MessageBody) -> dict[str, Any]:
    """校验入站消息并解析语义文本 / 附件 / 媒体元数据（两条发送路径共用）。"""
    msg_type = body.message_type or "text"
    text = (body.text or "").strip()
    media_id = (body.media_id or "").strip()
    sticker_id = (body.sticker_id or "").strip()
    duration_ms = int(body.duration_ms or 0)

    media_row: dict[str, Any] | None = None
    media_filename = ""
    file_parse_error = ""
    if msg_type in ("image", "voice", "video", "file"):
        if not media_id:
            raise deps.app_error(ERR_INPUT, "缺少媒体附件", retryable=False)
        media_row = threads.get_media(user_id, media_id)
        if media_row is None:
            raise deps.app_error(ERR_INPUT, "媒体不存在或无权访问", retryable=False)
    if msg_type == "sticker" and not stickers.get(sticker_id):
        raise deps.app_error(ERR_INPUT, "表情包不存在", retryable=False)
    if not text and not media_id and not sticker_id:
        raise deps.app_error(ERR_INPUT, "消息内容为空", retryable=False)

    attachments: list[dict[str, Any]] = []
    voice_text = ""
    media_mime = str(media_row["mime"]) if media_row else ""

    if msg_type == "file":
        # 文档解析注入：解析失败自然说明，不假装读过；消息仍落库。
        if str(media_row.get("kind") or "") != "file":
            raise deps.app_error(ERR_INPUT, "附件类型不是文件", retryable=False)
        parsed = file_parser.file_context_block(
            str(media_row.get("filename") or ""),
            media_row["data"],
            media_row["mime"],
        )
        media_filename = parsed["filename"]
        file_parse_error = parsed["parse_error"]
        file_text = parsed["text"]
        text = f"{text}\n{file_text}".strip() if text else file_text

    if msg_type == "image":
        moss_desc = ""
        if (
            _image_mode() != "off"
            and media_row is not None
            and moss_bridge.vision_primary_enabled()
        ):
            moss_result = await moss_bridge.describe_image(
                media_row["data"], _media_filename(media_row)
            )
            if moss_result is not None:
                moss_desc = moss_result.text.strip()
        if moss_desc:
            # MOSS-VL 主链路成功：用描述文本进编排，不再把图片直传给 Agnes 视觉。
            text = f"{text}\n{moss_desc}".strip() if text else moss_desc
        elif _image_mode() != "off" and media_row is not None:
            b64 = base64.b64encode(media_row["data"]).decode("ascii")
            from multimodal.image_attachment import build_attachments

            attachments = build_attachments([b64])
            # 有附件时也要给历史 / 工作记忆一个非空用户文本：空文本会导致
            # write_chat_history_sync 跳过 user 行，进而让 _bind_client_id 绑定到上一条。
            text = text or "[图片]"
        else:
            text = text or "[图片]"
    elif msg_type == "voice":
        voice_text = await transcribe_voice_media(media_row)
        text = voice_text
    elif msg_type == "video":
        text = await _describe_video(media_row["data"])
    elif msg_type == "sticker":
        label = stickers.get(sticker_id)["label"]
        text = f"{text} [表情包：{label}]" if text else f"[表情包：{label}]"

    return {
        "message_type": msg_type,
        "text": text,
        "media_id": media_id,
        "media_mime": media_mime,
        "media_duration_ms": duration_ms,
        "sticker_id": sticker_id,
        "voice_text": voice_text,
        "attachments": attachments,
        "media_filename": media_filename,
        "file_parse_error": file_parse_error,
    }


def _to_app_message(
    row: dict[str, Any],
    user: User,
    cid: str,
    card: dict[str, Any],
    meta: dict[str, Any] | None = None,
    style_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """上游 chat_history 行 → AppMessage（DTO §2.5）。

    撤回的消息**不物理删除**：正文置空、保留 `recalled_at`，由前端渲染墓碑
    （「你撤回了一条消息」/「对方撤回了一条消息」）。
    """
    role = str(row.get("role") or "")
    if role == "user":
        kind, sender_id, name = "user", str(user.id), "我"
    elif role == "assistant":
        kind, sender_id, name = "character", cid, str(card.get("name") or cid)
    else:
        kind, sender_id, name = "system", cid, "系统"
    avatar = str(card.get("avatar_url") or card.get("avatar") or "")
    info = meta or {}
    recalled_at = int(info.get("recalled_at") or 0)
    text = str(row.get("content") or "")
    reply_to = str(info.get("reply_to") or "") or None
    reply_text = str(info.get("reply_text") or "")
    reply_sender = str(info.get("reply_sender") or "")
    reply_snippet = None
    # 历史里可能残留旧版写下的空引用快照（text/sender 皆空），不把它当引用块下发。
    if reply_to and (reply_text or reply_sender):
        reply_snippet = {
            "message_id": reply_to,
            "text": reply_text,
            "sender": reply_sender,
        }

    # 多模态元数据（契约 §5）；旧文本消息缺省 message_type="text"。
    message_type = str(info.get("message_type") or "text") or "text"
    media_id = str(info.get("media_id") or "") or None
    media_mime = str(info.get("media_mime") or "")
    media_duration_ms = int(info.get("media_duration_ms") or 0)
    sticker_id = str(info.get("sticker_id") or "") or None
    voice_text = str(info.get("voice_text") or "")
    media_filename = str(info.get("media_filename") or "")
    voice_media_id = str(info.get("voice_media_id") or "") or None
    voice: dict[str, Any] | None = None
    if voice_media_id:
        voice = {
            "media_id": voice_media_id,
            "mime": str(info.get("voice_mime") or ""),
            "duration_ms": int(info.get("voice_duration_ms") or 0),
        }
        raw_segments = str(info.get("voice_segments") or "")
        if raw_segments:
            try:
                parsed = json.loads(raw_segments)
                if isinstance(parsed, list) and parsed:
                    voice["segments"] = [
                        {
                            "index": int(seg.get("index") or i),
                            "text": str(seg.get("text") or ""),
                            "media_id": str(seg.get("media_id") or ""),
                            "mime": str(seg.get("mime") or ""),
                            "duration_ms": int(seg.get("duration_ms") or 0),
                        }
                        for i, seg in enumerate(parsed)
                        if isinstance(seg, dict) and seg.get("media_id")
                    ]
            except (ValueError, TypeError):
                logger.debug("voice_segments 解析失败，忽略 segments")
    # 撤回墓碑：隐藏媒体与贴纸；文本气泡同样清空。
    if recalled_at:
        media_id = None
        sticker_id = None
        voice = None
        media_filename = ""
    text_out = "" if recalled_at else text
    if role == "assistant" and text_out:
        # 历史 DTO 二次清洗：旧库可能残留思考标签/碎片，出包前再剥一层。
        text_out = clean_reasoning(text_out)
    # 历史 assistant 文本按当前角色风格重新分块（兼容旧消息：旧库 content 是带标点原文）。
    bubbles: list[str] = []
    if role == "assistant" and message_type == "text" and text_out:
        bubbles = style.plan_bubbles(text_out, style=style_cfg)

    return {
        "message_id": str(row.get("id") or ""),
        "thread_id": _thread_id(cid),
        "client_msg_id": str(info.get("client_msg_id") or "") or None,
        "sender": {"kind": kind, "id": sender_id, "name": name, "avatar_url": avatar},
        "text": text_out,
        "bubbles": bubbles,
        "ts": _ts_epoch(row.get("created_at")),
        "emotion_tag": str(row.get("emotion_tag") or ""),
        "reply_to": reply_to,
        "reply_snippet": reply_snippet,
        "recalled_at": recalled_at,
        "recalled_by": str(info.get("recalled_by") or "") if recalled_at else "",
        "status": "sent",
        "mentions": [],
        "visibility": "private",
        "message_type": message_type,
        "media_id": media_id,
        "media_mime": media_mime,
        "media_duration_ms": media_duration_ms,
        "sticker_id": sticker_id,
        "voice_text": voice_text,
        "voice": voice,
        "media_filename": media_filename,
    }


def _query_thread_sync(
    sm: Any,
    user_id: int,
    cid: str,
    before_id: int,
    limit: int,
) -> list[dict[str, Any]]:
    """在同源 chat_history 表内按角色 + 归属拉历史；不另建消息表。

    归属口径：session_id 的 owner 必须等于当前用户；无 owner 的历史遗留行
    不参与跨用户读取（与上游 /api/chat/history 的隔离口径一致）。
    归属过滤**下推到 SQL**（`session_id LIKE '{uid}:%'`）：多个用户共用同一
    内置角色时，先在 Python 里截 `limit*2` 再筛会把本人的旧消息挤出窗口。
    """
    sql = (
        "SELECT id, role, content, emotion_tag, created_at, session_id, character_id, turn_id "
        "FROM chat_history WHERE character_id = ? AND session_id LIKE ?"
    )
    params: list[Any] = [cid, f"{int(user_id)}:%"]
    if before_id > 0:
        sql += " AND id < ?"
        params.append(before_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with sm.get_connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()

    owned = [
        dict(row)
        for row in rows
        if owner_of(str(row["session_id"] or "")) == user_id
    ]
    owned.reverse()
    return owned[:limit]


def _sse(payload: dict[str, Any]) -> str:
    """组装一条 SSE 帧：data: <json>\\n\\n。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ── 引用回复 ──────────────────────────────────────────


def _resolve_quote(user_id: int, cid: str, reply_to: str, card_name: str) -> dict[str, str]:
    """把 `reply_to` 解析成引用快照 {text, sender}。

    接受三种 id：
    * 历史行 id（纯数字）—— 从同源 chat_history 读，校验角色与归属；
    * 用户消息的 `client_msg_id` —— 经 app_message_meta 映射回历史行再取正文；
    * 她刚回复的 `m_xxx` —— 生成完成后也绑到真实历史行（见 `_bind_reply_meta`）。

    meta 里存的 `reply_text/reply_sender` 是「那条消息自己引用了谁」，不是它的正文，
    所以这里一律回查被引消息的历史行；引用不到 / 已撤回 / 跨线程 → 4xx，不静默丢弃。
    """
    target = str(reply_to or "").strip()
    if not target:
        return {}
    meta = threads.by_client_id(user_id, target)
    row: dict[str, Any] | None = None
    if meta is not None:
        meta_thread = str(meta.get("thread_id") or "")
        if meta_thread and meta_thread != _thread_id(cid):
            raise deps.app_error(ERR_INPUT, "引用的消息不在这段对话里", retryable=False)
        if int(meta.get("recalled_at") or 0):
            raise deps.app_error(ERR_INPUT, "这条消息已经撤回了", retryable=False)
        row_id = str(meta.get("message_id") or "")
        if row_id.isdigit():
            row = _fetch_row_sync(user_id, cid, int(row_id))
    elif target.isdigit():
        row_meta = threads.meta_of(user_id, [target]).get(target)
        if row_meta is not None and int(row_meta.get("recalled_at") or 0):
            raise deps.app_error(ERR_INPUT, "这条消息已经撤回了", retryable=False)
        row = _fetch_row_sync(user_id, cid, int(target))
    if row is not None:
        role = str(row.get("role") or "")
        if role in ("user", "assistant"):
            return {
                "text": str(row.get("content") or "")[:200],
                "sender": "我" if role == "user" else card_name,
            }
    raise deps.app_error(ERR_INPUT, "引用的消息不在这段对话里", retryable=False)


def _fetch_row_sync(user_id: int, cid: str, row_id: int) -> dict[str, Any] | None:
    """按行 id 取一条历史（校验角色 + 归属）。"""
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return None
        with sm.get_connection() as conn:
            row = conn.execute(
                "SELECT id, role, content, session_id FROM chat_history "
                "WHERE id=? AND character_id=?",
                (row_id, cid),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None:
        return None
    if owner_of(str(row["session_id"] or "")) != user_id:
        return None
    return dict(row)


def _latest_row_id(user_id: int, cid: str, session_id: str, role: str) -> str:
    """本轮刚写入的历史行 id（按角色取）：把 App 侧消息 id 绑到真实历史行。"""
    if not session_id or role not in ("user", "assistant"):
        return ""
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return ""
        with sm.get_connection() as conn:
            row = conn.execute(
                "SELECT id, session_id FROM chat_history "
                "WHERE character_id=? AND role=? AND session_id=? "
                "ORDER BY id DESC LIMIT 1",
                (cid, role, session_id),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return ""
    if row is None:
        return ""
    if owner_of(str(row["session_id"] or "")) != user_id:
        return ""
    return str(row["id"])


def _latest_user_row_id(user_id: int, cid: str, session_id: str) -> str:
    """本轮刚写入的用户行 id：用于把 client_msg_id 绑到真实历史行（撤回/引用用）。"""
    return _latest_row_id(user_id, cid, session_id, "user")


# ── 端点 ──────────────────────────────────────────────


@router.get("/chat/{cid}/thread")
async def get_thread(
    cid: str,
    before_id: int = Query(0, ge=0, description="上一页最小消息 ID，严格小于该 ID"),
    limit: int = Query(30, ge=1, le=100),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """单聊历史分页（上游 /api/chat/history 同源数据，DTO §2.5）。"""
    user_id = int(user.id)
    orch = deps.orchestrator()
    card = deps.character_card(cid)
    sm = _structured_memory(orch)
    session_id = deps.ensure_session(user_id, "", cid)
    if sm is None:
        return {
            "messages": [],
            "next_before_id": None,
            "session_id": session_id,
        }

    rows = await asyncio.to_thread(_query_thread_sync, sm, user_id, cid, before_id, limit)

    def _decorate(thread_rows: list[Any]) -> tuple[list[Any], dict[str, Any], Any]:
        hidden = hidden_message_ids(user_id, session_id)
        kept = (
            [r for r in thread_rows if str(r.get("id") or "") not in hidden]
            if hidden
            else thread_rows
        )
        metas = threads.meta_of(user_id, [str(r.get("id") or "") for r in kept])
        style_cfg = style.style_of(threads.get_style(user_id, cid))
        return kept, metas, style_cfg

    rows, metas, style_cfg = await asyncio.to_thread(_decorate, rows)
    messages = [
        _to_app_message(row, user, cid, card, metas.get(str(row.get("id") or "")), style_cfg)
        for row in rows
    ]
    next_before_id = int(rows[0]["id"]) if rows else None
    return {
        "messages": messages,
        "next_before_id": next_before_id,
        "session_id": session_id,
    }


@router.post("/chat/{cid}/messages")
async def send_message(
    cid: str,
    body: MessageBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """发单聊消息（幂等；契约 §3）。

    重放命中返回既有 message_id 且 duplicate=true；未命中调
    orch.process_message，落幂等记录后返回 duplicate=false。
    """
    user_id = int(user.id)
    orch = deps.orchestrator()
    # 无 LLM → 503 APP_OFFLINE，不静默降级（L6 同口径）。
    deps.llm_of(orch)
    # 角色不存在 / 不可见 → APP_CHARACTER_NOT_FOUND（不回 403）。
    card = deps.character_card(cid)

    scope = f"chat:{cid}"
    client_msg_id = (body.client_msg_id or "").strip()
    if client_msg_id:
        cached = deps.idem_lookup(user_id, scope, client_msg_id)
        if cached is not None:
            return {
                "message_id": str(cached["message_id"]),
                "session_id": str(cached["session_id"]),
                "duplicate": True,
                "bubbles": cached.get("bubbles") or [],
                "sticker_id": cached.get("sticker_id") or None,
                "voice": cached.get("voice") or None,
                "files": cached.get("files") or [],
            }

    inbound = await _prepare_inbound(user_id, body)
    quote = _resolve_quote(
        user_id, cid, body.reply_to, str(card.get("name") or cid)
    )
    # P0-1：同一个 (user, direct, cid) 永远拿到同一个 session，第二轮才记得第一轮。
    session_id = deps.ensure_session(user_id, body.session_id, cid)
    result = await orch.process_message(
        inbound["text"],
        session_id=session_id,
        message_type=inbound["message_type"],
        character_id=cid,
        user_id=user_id,
        attachments=inbound["attachments"],
        user_llm_config=getattr(user, "llm_config", None),
    )

    files = [
        f for f in (result.get("files") or [])
        if isinstance(f, dict) and f.get("media_id")
    ]
    # 敏感工具挂起等确认：本轮没有助手回复，不合成语音 / 贴纸、不绑回复 meta，
    # 确认卡随响应回传，App 允许 / 拒绝后再经 resolve 端点续写。
    pending_confirm = result.get("pending_confirm") if isinstance(result, dict) else None
    pending = bool(pending_confirm)
    raw_reply = clean_reasoning(str(result.get("reply") or ""))
    cfg = style.style_of(threads.get_style(user_id, cid))
    bubbles = [] if pending else style.plan_bubbles(raw_reply, style=cfg)
    reply_text = "\n".join(bubbles) if bubbles else ("" if pending else raw_reply)
    emotion = None if pending else result.get("emotion")
    reply_id = _new_id("m")

    sticker_id = None if pending else _pick_sticker(inbound, emotion, reply_id)
    need_voice = (
        not pending
        and (inbound["message_type"] == "voice" or detect_voice_request(inbound["text"]))
    )
    voice_payload = (
        await _synthesize_voice(user_id, reply_text, emotion, cid) if need_voice else None
    )

    if not pending:
        # 回复 id 绑到真实历史行：刚发出的回复立刻可被引用，撤回校验也能认出它不是用户消息。
        _bind_reply_meta(
            user_id, cid, session_id, reply_id,
            sticker_id=sticker_id or "", voice=voice_payload,
        )
    # 本轮文件产物落独立 file 历史行（幂等，不绑到 assistant 文本行）。
    _persist_file_history(user_id, cid, session_id, files)
    payload: dict[str, Any] = {
        "message_id": reply_id,
        "session_id": session_id,
        "reply": reply_text,
        "bubbles": bubbles,
        "emotion": emotion,
        "sticker_id": sticker_id or None,
        "voice": voice_payload,
        "files": files,
        "pending": pending,
    }
    if pending_confirm:
        payload["pending_confirm"] = pending_confirm
    if client_msg_id and not pending:
        deps.idem_store(user_id, scope, client_msg_id, payload)
        _bind_client_id(
            user_id, cid, session_id, client_msg_id, body.reply_to, quote, inbound
        )

    return {
        "message_id": reply_id,
        "session_id": session_id,
        "duplicate": False,
        "bubbles": bubbles,
        "sticker_id": sticker_id or None,
        "voice": voice_payload,
        "files": files,
        "pending": pending,
        **({"pending_confirm": pending_confirm} if pending_confirm else {}),
    }


def _bind_client_id(
    user_id: int,
    cid: str,
    session_id: str,
    client_msg_id: str,
    reply_to: str = "",
    quote: dict[str, str] | None = None,
    inbound: dict[str, Any] | None = None,
) -> None:
    """把 client_msg_id 绑到刚落库的用户消息行（撤回与引用都依赖这条映射）。"""
    if not client_msg_id and not inbound:
        return
    try:
        row_id = _latest_user_row_id(user_id, cid, session_id)
        if not row_id:
            return
        inbound = inbound or {}
        threads.put_meta(
            user_id,
            row_id,
            client_msg_id=client_msg_id,
            thread=f"chat:{cid}",
            reply_to=str(reply_to or ""),
            reply_text=str((quote or {}).get("text") or ""),
            reply_sender=str((quote or {}).get("sender") or ""),
            message_type=str(inbound.get("message_type") or "text"),
            media_id=str(inbound.get("media_id") or ""),
            media_mime=str(inbound.get("media_mime") or ""),
            media_duration_ms=int(inbound.get("media_duration_ms") or 0),
            sticker_id=str(inbound.get("sticker_id") or ""),
            voice_text=str(inbound.get("voice_text") or ""),
            media_filename=str(inbound.get("media_filename") or ""),
        )
    except Exception:  # noqa: BLE001 —— 绑定失败不影响消息本身
        logger.debug("绑定 client_msg_id 失败（忽略）", exc_info=True)


def _bind_reply_meta(
    user_id: int,
    cid: str,
    session_id: str,
    reply_id: str,
    *,
    sticker_id: str = "",
    voice: dict[str, Any] | None = None,
) -> None:
    """把她这次回复的 id 绑到真实历史行，并落表情包 / 语音元数据。"""
    if not reply_id or not session_id:
        return
    try:
        row_id = _latest_row_id(user_id, cid, session_id, "assistant")
        if not row_id:
            return
        voice = voice or {}
        segments_meta = [
            {
                "index": int(seg.get("index") or i),
                "text": str(seg.get("text") or ""),
                "media_id": str(seg.get("media_id") or ""),
                "mime": str(seg.get("mime") or ""),
                "duration_ms": int(seg.get("duration_ms") or 0),
            }
            for i, seg in enumerate(voice.get("segments") or [])
            if seg.get("media_id")
        ]
        threads.put_meta(
            user_id,
            row_id,
            client_msg_id=reply_id,
            thread=f"chat:{cid}",
            sticker_id=str(sticker_id or ""),
            voice_media_id=str(voice.get("media_id") or ""),
            voice_mime=str(voice.get("mime") or ""),
            voice_duration_ms=int(voice.get("duration_ms") or 0),
            voice_segments=json.dumps(segments_meta, ensure_ascii=False) if segments_meta else "",
        )
    except Exception:  # noqa: BLE001 —— 绑定失败不影响回复本身
        logger.debug("绑定回复 meta 失败（忽略）", exc_info=True)


def _persist_file_history(
    user_id: int,
    cid: str,
    session_id: str,
    files: list[dict[str, Any]],
) -> None:
    """为本轮生成的文件产物各落一条 assistant 历史行（``message_type=file``）。

    幂等：同一 ``media_id`` 已在本会话写过 file 行则跳过；meta 挂
    ``media_id/media_mime/media_filename``，历史接口按 ``message_type=file``
    回出文件卡片。文件行不经过 ``_bind_reply_meta`` 的 assistant 最新行绑定。
    """
    if not files or not session_id:
        return
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return
        with sm.get_connection() as conn:
            rows = conn.execute(
                "SELECT turn_id FROM chat_history WHERE session_id=? AND character_id=? "
                "AND channel='app-file'",
                (session_id, cid),
            ).fetchall()
        seen = {str(r["turn_id"] or "") for r in rows}

        for f in files:
            if not isinstance(f, dict):
                continue
            media_id = str(f.get("media_id") or "").strip()
            if not media_id or media_id in seen:
                continue
            filename = str(f.get("filename") or f.get("media_filename") or "").strip()
            mime = str(f.get("mime") or f.get("media_mime") or "").strip()
            row_id = sm.add_chat(
                "assistant",
                filename or media_id,
                session_id=session_id,
                character_id=cid,
                turn_id=media_id,
                channel="app-file",
            )
            if row_id:
                threads.put_meta(
                    user_id,
                    str(row_id),
                    thread=f"chat:{cid}",
                    message_type="file",
                    media_id=media_id,
                    media_mime=mime,
                    media_filename=filename,
                )
            seen.add(media_id)
    except Exception:  # noqa: BLE001 —— 历史落库失败不影响回复本身
        logger.debug("文件产物历史落库失败（忽略）", exc_info=True)


@router.post("/chat/{cid}/messages/{message_id}/recall")
async def recall_message(
    cid: str,
    message_id: str,
    body: RecallBody | None = None,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """撤回自己的消息（P0-5/D09–D10）：打墓碑，不物理删除。

    归属校验：只能撤回自己发的；别人的消息返回 422，不泄露是否存在。
    """
    user_id = int(user.id)
    deps.character_card(cid)
    target = str(message_id or "").strip()
    if not target:
        raise deps.app_error(ERR_INPUT, "没找到这条消息", retryable=False)

    # 墓碑必须打在真实历史行上（历史回包按行 id 查 meta），所以先把
    # client_msg_id / 回复 id 还原成行 id；同时按角色校验，只能撤自己发的。
    mine = False
    canonical = target
    meta = threads.by_client_id(user_id, target)
    if meta is not None:
        meta_thread = str(meta.get("thread_id") or "")
        if meta_thread and meta_thread != _thread_id(cid):
            raise deps.app_error(ERR_INPUT, "只能撤回自己发的消息", retryable=False)
        row_id = str(meta.get("message_id") or "")
        if row_id.isdigit():
            row = _fetch_row_sync(user_id, cid, int(row_id))
            if row is not None and str(row.get("role") or "") == "user":
                mine = True
                canonical = row_id
    elif target.isdigit():
        row = _fetch_row_sync(user_id, cid, int(target))
        if row is not None and str(row.get("role") or "") == "user":
            mine = True
    if not mine:
        raise deps.app_error(ERR_INPUT, "只能撤回自己发的消息", retryable=False)

    threads.recall(user_id, canonical, by="user")
    return {
        "message_id": canonical,
        "recalled_at": int(time.time()),
        "recalled_by": "user",
    }


@router.post("/chat/{cid}/stream")
async def stream_message(
    cid: str,
    body: MessageBody,
    user: User = Depends(deps.require_consent),
) -> StreamingResponse:
    """单聊流式 SSE（03-realtime.md §1）。

    事件序列：ack → typing{state:true} → emotion(可选) → typing{state:false} →
    bubble×N → done → [DONE]；异常发 error 事件后再 [DONE]。

    **为什么不是 token 流**：1.2.0 把模型原文逐字吐给前端，于是「带句号的长段落」
    原封不动上了屏。风格必须是确定性的，所以这里服务端先攒全文、做去标点与拆条，
    再把 `bubble` 一条条推出去——用户看到的是「她一条条发过来」，不是打字机。

    断连（CancelledError）必须 aclose 上游生成器。
    """
    user_id = int(user.id)
    orch = deps.orchestrator()
    deps.llm_of(orch)
    card = deps.character_card(cid)

    scope = f"chat:{cid}"
    client_msg_id = (body.client_msg_id or "").strip()
    user_msg_id = client_msg_id or _new_id("u")
    reply_id = _new_id("m")
    quote = _resolve_quote(user_id, cid, body.reply_to, str(card.get("name") or cid))
    session_id = deps.ensure_session(user_id, body.session_id, cid)
    cfg = style.style_of(threads.get_style(user_id, cid))
    inbound = await _prepare_inbound(user_id, body)

    cached: dict[str, Any] | None = None
    if client_msg_id:
        cached = deps.idem_lookup(user_id, scope, client_msg_id)
    # 重放：复用既有回复消息 ID，不新生成
    if cached is not None:
        reply_id = str(cached.get("message_id") or reply_id)

    async def _event_gen() -> AsyncIterator[str]:
        stream_gen: AsyncIterator[dict[str, Any]] | None = None
        reply_parts: list[str] = []
        sources: list[dict[str, Any]] = []
        emotion: Any = None
        sticker_id: str | None = None
        voice_payload: dict[str, Any] | None = None
        pending: bool = False
        pending_confirm: dict[str, Any] | None = None
        files: list[dict[str, Any]] = []
        try:
            # 1) ack：携带服务端回传的用户消息 ID + 这段对话的 session_id
            yield _sse(
                {
                    "type": "ack",
                    "thread_id": _thread_id(cid),
                    "message_id": user_msg_id,
                    "client_msg_id": client_msg_id,
                    "session_id": session_id,
                    "ts": int(time.time()),
                }
            )
            # 2) 打字态开启
            yield _sse({"type": "typing", "state": True})

            if cached is not None:
                # 重放：直接回放既有结果，不再触发 LLM；贴纸 / 语音从幂等缓存容错回放。
                reply_parts = [str(cached.get("reply") or "")]
                emotion = cached.get("emotion")
                sticker_id = cached.get("sticker_id") or None
                voice_payload = cached.get("voice") or None
                files = [
                    f for f in (cached.get("files") or [])
                    if isinstance(f, dict) and f.get("media_id")
                ]
            else:
                stream_gen = orch.process_message_stream(
                    inbound["text"],
                    session_id=session_id,
                    message_type=inbound["message_type"],
                    character_id=cid,
                    user_id=user_id,
                    attachments=inbound["attachments"],
                    user_llm_config=getattr(user, "llm_config", None),
                )
                async for event in stream_gen:
                    if not isinstance(event, dict):
                        continue
                    etype = event.get("type")
                    if etype == "token":
                        # 只做进度，不外发：外发就是 1.2.0 的错
                        piece = str(event.get("content") or "")
                        if piece:
                            reply_parts.append(piece)
                    elif etype == "done":
                        if event.get("reply"):
                            reply_parts = [str(event["reply"])]
                        emotion = event.get("emotion")
                        if event.get("pending_confirm"):
                            pending_confirm = event["pending_confirm"]
                        for item in event.get("files") or []:
                            if not isinstance(item, dict) or not item.get("media_id"):
                                continue
                            if not any(x.get("media_id") == item["media_id"] for x in files):
                                files.append(item)
                        break
                    elif etype == "tool_status":
                        # 极轻执行状态：只透传中文标签，不带参数 / JSON / 思考过程。
                        yield _sse(event)
                        if event.get("phase") == "done":
                            for src in event.get("sources") or []:
                                if isinstance(src, dict) and src.get("url"):
                                    sources.append(
                                        {
                                            "title": str(src.get("title") or src["url"]),
                                            "url": str(src["url"]),
                                        }
                                    )
                    elif etype == "tool_confirm":
                        # 敏感操作确认信号：App 弹轻量确认；本轮挂起，不回退普通生成。
                        pending = True
                        pending_confirm = {
                            "id": event.get("id"),
                            "label": event.get("label"),
                            "detail": event.get("detail"),
                            "tool": event.get("tool"),
                            "expires_in": event.get("expires_in"),
                        }
                        yield _sse(event)
                    elif etype == "client_tool_call":
                        # 待 App 执行的客户端工具：本轮挂起，等 client-result 回执续写。
                        pending = True
                        yield _sse(event)
                    elif etype == "tool_files":
                        # 服务端落库的文件产物：累计到本轮 done.files，供 App 渲染文件卡片。
                        for item in event.get("files") or []:
                            if not isinstance(item, dict) or not item.get("media_id"):
                                continue
                            if not any(x.get("media_id") == item["media_id"] for x in files):
                                files.append(item)
                    elif etype == "error":
                        raise AppError(
                            ERR_INTERNAL,
                            str(event.get("error") or "stream failed"),
                            retryable=False,
                        )

            raw_reply = clean_reasoning("".join(reply_parts))
            bubbles: list[str] = []
            if not pending:
                # 3) 确定性风格后处理：撞句式修正 → 按原始标点/换行切句再去标点打包。
                #    不能先 de_punctuate：标点被删光后 plan_bubbles 只能把整段当成一个超长句。
                diversified = style.diversify(
                    raw_reply, _recent_assistant_texts(user_id, cid, session_id)
                )
                bubbles = style.plan_bubbles(diversified, style=cfg)
                if not bubbles:
                    clean = style.de_punctuate(diversified, keep_ellipsis=False)
                    if clean:
                        bubbles = [clean]

            # 4) emotion（可选）：情感态存在且有标签时发一次
            emotion_payload = _emotion_payload(emotion)
            if emotion_payload is not None:
                yield _sse(
                    {"type": "emotion", "message_id": reply_id, "emotion": emotion_payload}
                )

            # 5) 打字态关闭（bubble 前必须发一次）
            yield _sse({"type": "typing", "state": False})

            # 6) 一条条发过来（每条带延迟，前端按 delay 逐条上屏）；挂起轮无气泡。
            for idx, piece in enumerate(bubbles):
                yield _sse(
                    {
                        "type": "bubble",
                        "message_id": reply_id,
                        "index": idx,
                        "total": len(bubbles),
                        "text": piece,
                        "delay_ms": style.reply_delay_ms([piece], cfg),
                    }
                )

            # 7) 本轮回复的贴纸 / 语音：挂起轮不合成、不下发。
            reply_text = "\n".join(bubbles)
            if cached is None and not pending:
                sticker_id = _pick_sticker(inbound, emotion, reply_id)
                need_voice = (
                    inbound["message_type"] == "voice"
                    or detect_voice_request(inbound["text"])
                )
                voice_payload = (
                    await _synthesize_voice(user_id, reply_text, emotion, cid)
                    if need_voice
                    else None
                )

            if sticker_id and not pending:
                item = stickers.get(sticker_id)
                yield _sse(
                    {
                        "type": "sticker",
                        "message_id": reply_id,
                        "sticker_id": sticker_id,
                        "label": str(item["label"]) if item else "",
                    }
                )
            if voice_payload and not pending:
                yield _sse(
                    {
                        "type": "voice",
                        "message_id": reply_id,
                        "media_id": voice_payload.get("media_id"),
                        "mime": voice_payload.get("mime"),
                        "duration_ms": voice_payload.get("duration_ms"),
                        "audio_base64": voice_payload.get("audio_base64"),
                        "segments": voice_payload.get("segments") or [],
                    }
                )

            # 8) done 之前落幂等与绑定：挂起轮没有助手回复，不绑回复 meta。
            if cached is None and not pending:
                if client_msg_id:
                    deps.idem_store(
                        user_id,
                        scope,
                        client_msg_id,
                        {
                            "message_id": reply_id,
                            "session_id": session_id,
                            "reply": reply_text,
                            "bubbles": bubbles,
                            "emotion": emotion,
                            "sticker_id": sticker_id or None,
                            "voice": voice_payload,
                            "files": files,
                        },
                    )
                    _bind_client_id(
                        user_id, cid, session_id, client_msg_id, body.reply_to, quote, inbound
                    )
                _bind_reply_meta(
                    user_id, cid, session_id, reply_id,
                    sticker_id=sticker_id or "", voice=voice_payload,
                )
                # 本轮文件产物落独立 file 历史行（幂等，不绑到 assistant 文本行）。
                _persist_file_history(user_id, cid, session_id, files)

            # 9) done：权威全文 = 气泡按行拼接（前端以此校准）；挂起轮空文本 + pending。
            done_payload: dict[str, Any] = {
                "type": "done",
                "message_id": reply_id,
                "session_id": session_id,
                "text": reply_text,
                "bubbles": bubbles,
                "sticker_id": sticker_id or None,
                "voice": voice_payload,
                "sources": sources,
                "pending": pending,
                "ts": int(time.time()),
            }
            if pending_confirm:
                done_payload["pending_confirm"] = pending_confirm
            if files:
                done_payload["files"] = files
            yield _sse(done_payload)
            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            # 断连：关闭上游生成器后再向上抛
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()
            raise
        except AppError as exc:
            yield _sse(
                {
                    "type": "error",
                    "error_code": exc.code,
                    "detail": exc.detail,
                    "retryable": exc.retryable,
                }
            )
            yield "data: [DONE]\n\n"
        except TimeoutError:
            yield _sse(
                {
                    "type": "error",
                    "error_code": ERR_TIMEOUT,
                    "detail": "她走神了一下",
                    "retryable": True,
                }
            )
            yield "data: [DONE]\n\n"
        except Exception:
            logger.exception("单聊流异常 cid=%s", cid)
            yield _sse(
                {
                    "type": "error",
                    "error_code": ERR_INTERNAL,
                    "detail": "刚才没接上，再试一次。",
                    "retryable": False,
                }
            )
            yield "data: [DONE]\n\n"
        finally:
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class _ResolveConfirmBody(BaseModel):
    approved: bool


@router.post("/chat/tool-confirms/{confirm_id}/resolve")
async def resolve_tool_confirm(
    confirm_id: str,
    body: _ResolveConfirmBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """确认 / 拒绝一条敏感工具挂起；允许则真实执行原工具并回灌角色续写。

    归属校验在服务端完成：跨用户、不存在、已过期一律按不可见返回 404；
    重复 resolve 返回 409，不会二次执行副作用。
    """
    try:
        outcome, _claimed = await confirmations.resolve(
            confirm_id, int(user.id), approved=body.approved
        )
    except confirmations.ConfirmationNotFoundError as exc:
        raise AppError(
            ERR_INPUT, "确认不存在或已过期", retryable=False, status_code=404
        ) from exc
    except confirmations.ConfirmationAlreadyResolvedError as exc:
        raise AppError(
            ERR_DUPLICATE, "该操作已处理", retryable=False, status_code=409
        ) from exc
    return turn_runner.outcome_response(outcome)


@router.post("/chat/tool-confirms/{confirm_id}/cancel")
async def cancel_tool_confirm(
    confirm_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """主动取消待确认挂起：不执行任何副作用。"""
    try:
        return await confirmations.cancel(confirm_id, int(user.id))
    except confirmations.ConfirmationNotFoundError as exc:
        raise AppError(
            ERR_INPUT, "确认不存在或已过期", retryable=False, status_code=404
        ) from exc
    except confirmations.ConfirmationAlreadyResolvedError as exc:
        raise AppError(
            ERR_DUPLICATE, "该操作已处理", retryable=False, status_code=409
        ) from exc


@router.get("/chat/tool-confirms")
async def list_tool_confirms(
    user: User = Depends(deps.require_consent),
    session_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """刷新 / 换设备后拉取当前账号仍等待确认的挂起列表。"""
    return confirmations.active_confirms_payload(int(user.id), session_id)


@router.get("/chat/runtime-status")
async def runtime_status(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """暴露实际生效的运行时：DSH sidecar 不可达时诚实回落原生工具链，不假装 DSH 在跑。"""
    from orchestrator.runtime_router import engine_reachable

    reachable = engine_reachable(timeout=0.6)
    return {
        "active_runtime": "dsh" if reachable else "native",
        "dsh_reachable": reachable,
        "reason": "端侧 DSH 引擎健康探针通过" if reachable else "DSH 引擎不可达，回落原生工具链",
    }


def _recent_assistant_texts(
    user_id: int, cid: str, session_id: str = "", limit: int = 2
) -> list[str]:
    """取最近两条她的回复，用于撞句式检测（读不到就返回空，不影响主流程）。

    只读**当前会话**（`session_id`）或**本人**的回复；不能跨用户读同一角色的
    回复，否则别的用户聊过什么会影响本账号的改写。
    """
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return []
        sql = (
            "SELECT content FROM chat_history "
            "WHERE character_id=? AND role='assistant'"
        )
        params: list[Any] = [cid]
        if session_id:
            sql += " AND session_id=?"
            params.append(session_id)
        else:
            sql += " AND session_id LIKE ?"
            params.append(f"{int(user_id)}:%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with sm.get_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [clean_reasoning(str(r["content"] or "")) for r in reversed(rows)]
