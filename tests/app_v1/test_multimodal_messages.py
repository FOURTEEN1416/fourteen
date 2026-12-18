"""App 多模态消息回归（契约 08-multimodal-messages.md）。

覆盖：
① /stickers 目录 10 项；
② media upload → GET 归属校验（本人 200 / 他人 404）/ 超限 422；
③ sticker 发送 → 入站文本规范 → SSE sticker 事件 + done.sticker_id；
④ voice 入站（mock ASR）→ 转写文本进编排器 → 触发 TTS → voice 事件 + 持久化媒体可 GET；
⑤ image 入站 attachments 真实传给编排器（image_url part）；
⑥ video 入站（mock 抽帧 / VisionHandler）断言语义文本；
⑦ thread 历史还原 meta 扩展字段。

纪律：不联网、不连真实 LLM / ASR / TTS；编排器与记忆由本文件桩件提供。
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import deps as app_deps
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory
from voice.audio_result import SynthesizedAudio

# ── 桩件 ──────────────────────────────────────────────────────


class _FakeLLM:
    async def chat(self, **kwargs: Any) -> str:
        return "我在呢"


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    """假编排器：写 chat_history 两行，并记录 attachments / message_type。"""

    def __init__(self, sm: StructuredMemory) -> None:
        self.sm = sm
        self.components: dict[str, Any] = {"llm": _FakeLLM(), "memory": _Memory(sm)}
        self.calls: list[dict[str, Any]] = []

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", "我在呢")):
                conn.execute(
                    "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (role, content, session_id, cid, stamp),
                )

    async def process_message(
        self,
        query: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        user_id: int | None = None,
        attachments: list | None = None,
        **_kw: Any,
    ) -> dict[str, Any]:
        self.calls.append(
            {"query": query, "attachments": attachments, "message_type": message_type}
        )
        self._write_rows(query, session_id, character_id)
        return {"reply": "我在呢", "emotion": {"primary_emotion": "HAPPY", "intensity": 0.6}}

    def process_message_stream(
        self,
        query: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        user_id: int | None = None,
        attachments: list | None = None,
        **_kw: Any,
    ):
        self.calls.append(
            {"query": query, "attachments": attachments, "message_type": message_type}
        )
        self._write_rows(query, session_id, character_id)

        async def _gen():
            yield {"type": "token", "content": "我在呢"}
            yield {
                "type": "done",
                "reply": "我在呢",
                "emotion": {"primary_emotion": "HAPPY", "intensity": 0.6},
            }

        return _gen()


class _FakeASR:
    """桩 ASR：固定返回中文转写（不触网、不读模型）。"""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.cfg = cfg

    async def process(self, audio_data: Any, source_format: str = "") -> dict[str, Any]:
        return {"text": "今天天气怎么样", "modality": "voice", "confidence": 0.9}


class _FakeVision:
    """桩视觉：固定返回一句画面描述，记录每次 prompt。"""

    def __init__(self, llm: Any = None) -> None:
        self.llm = llm
        self.prompts: list[str] = []

    async def process(self, image_data: Any, prompt: str | None = None) -> dict[str, Any]:
        if prompt:
            self.prompts.append(prompt)
        return {"text": "一只猫坐在窗台", "modality": "image"}


class _FakeTTS:
    """桩 TTS：记录调用，返回固定 mp3 字节。"""

    def __init__(self) -> None:
        self.synced: list[str] = []

    async def synthesize(self, text: str, emotion: str = "", **kw: Any) -> SynthesizedAudio:
        self.synced.append(text)
        return SynthesizedAudio(data=b"OPUSFAKEAUDIO", fmt="mp3")


# ── 公共辅助 ──────────────────────────────────────────────────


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
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"mm_{tag}@example.com",
            "username": f"mm_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mm_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> _Orch:
    from api.deps import deps as core_deps

    orch = _Orch(sm)
    monkeypatch.setattr(core_deps, "orch", orch)
    monkeypatch.setattr(
        app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"}
    )
    return orch


# ── ① 表情包目录 ──────────────────────────────────────────────


def test_stickers_directory_returns_ten_items(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            r = await c.get(f"{API_PREFIX}/stickers", headers=headers)
            assert r.status_code == 200, r.text
            items = r.json()["items"]
            assert [s["id"] for s in items] == [
                "hug", "happy", "love", "shy", "angry",
                "sad", "night", "eat", "ok", "cheer",
            ]
            by_id = {s["id"]: s for s in items}
            assert by_id["hug"]["label"] == "抱抱" and by_id["hug"]["emoji"] == "🤗"
            assert by_id["cheer"]["label"] == "加油" and by_id["cheer"]["emoji"] == "💪"
            for s in items:
                assert s["url"].endswith(f"/static/stickers/{s['id']}.png")

    asyncio.run(_run())


# ── ② 媒体上传 / 归属 / 超限 ─────────────────────────────────


def test_media_upload_ownership_and_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            headers = await _consented(c)

            raw = b"fake-image-bytes"
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "image",
                    "mime": "image/jpeg",
                    "data_base64": base64.b64encode(raw).decode("ascii"),
                    "duration_ms": 0,
                },
            )
            assert up.status_code == 200, up.text
            body = up.json()
            media_id = body["media_id"]
            assert body["kind"] == "image"
            assert body["mime"] == "image/jpeg"
            assert body["size"] == len(raw)

            # 本人读取：200 + 原始字节 + 私有缓存头
            got = await c.get(f"{API_PREFIX}/media/{media_id}", headers=headers)
            assert got.status_code == 200, got.text
            assert got.content == raw
            assert got.headers["content-type"] == "image/jpeg"
            assert got.headers["cache-control"] == "private, max-age=3600"

            # 他人读取：404 APP_INVALID_INPUT（不泄露是否存在）
            other = await _consented(c)
            theirs = await c.get(f"{API_PREFIX}/media/{media_id}", headers=other)
            assert theirs.status_code == 404, theirs.text
            assert theirs.json()["error_code"] == "APP_INVALID_INPUT"

            # 超限：6 MiB 图片 → 422
            big = base64.b64encode(b"0" * (6 * 1024 * 1024)).decode("ascii")
            over = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={"kind": "image", "mime": "image/jpeg", "data_base64": big},
            )
            assert over.status_code == 422, over.text
            assert over.json()["error_code"] == "APP_INVALID_INPUT"

    asyncio.run(_run())


# ── ③ sticker 发送 ───────────────────────────────────────────


def test_sticker_send_emits_sticker_event(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            orch = _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_sticker",
                    "text": "",
                    "message_type": "sticker",
                    "sticker_id": "hug",
                },
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)

            # 入站语义文本被规范成 [表情包：抱抱] 并进编排器
            assert orch.calls[-1]["query"] == "[表情包：抱抱]"
            assert orch.calls[-1]["message_type"] == "sticker"

            sticker_events = [e for e in events if e["type"] == "sticker"]
            assert len(sticker_events) == 1
            assert sticker_events[0]["sticker_id"] == "hug"
            assert sticker_events[0]["label"] == "抱抱"

            done = next(e for e in events if e["type"] == "done")
            assert done["sticker_id"] == "hug"

            # 非流式路径同样回 sticker_id
            r2 = await c.post(
                f"{API_PREFIX}/chat/default/messages",
                headers=headers,
                json={"text": "", "message_type": "sticker", "sticker_id": "love"},
            )
            assert r2.status_code == 200, r2.text
            assert r2.json()["sticker_id"] == "love"

    asyncio.run(_run())


# ── ④ voice 入站 → ASR → TTS → voice 事件 ────────────────────


def test_voice_inbound_transcribes_and_triggers_tts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)

        async with await _client() as c:
            orch = _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/mpeg",
                    "data_base64": base64.b64encode(b"FAKEVOICE").decode("ascii"),
                    "duration_ms": 1800,
                },
            )
            assert up.status_code == 200, up.text
            media_id = up.json()["media_id"]

            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_voice",
                    "text": "",
                    "message_type": "voice",
                    "media_id": media_id,
                    "duration_ms": 1800,
                },
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)

            # 转写文本作为 text 进编排器
            assert orch.calls[-1]["query"] == "今天天气怎么样"
            assert orch.calls[-1]["message_type"] == "voice"

            # TTS 被触发（回复全文合成）
            assert len(fake_tts.synced) == 1

            voice_events = [e for e in events if e["type"] == "voice"]
            assert len(voice_events) == 1
            voice_event = voice_events[0]
            assert voice_event["media_id"]
            assert voice_event["mime"] == "audio/mpeg"
            assert voice_event["audio_base64"]

            done = next(e for e in events if e["type"] == "done")
            assert done["voice"]["media_id"] == voice_event["media_id"]
            assert done["voice"]["duration_ms"] >= 0

            # 持久化语音媒体本人可 GET
            got = await c.get(f"{API_PREFIX}/media/{voice_event['media_id']}", headers=headers)
            assert got.status_code == 200, got.text
            assert got.content == b"OPUSFAKEAUDIO"

    asyncio.run(_run())


# ── ⑤ image 入站 attachments 真实透传 ────────────────────────


def test_image_attachments_passed_to_orchestrator(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            orch = _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            # 合法 JPEG magic bytes，保证 build_attachments 能归一化
            raw = b"\xff\xd8\xff\xe0fake-jpeg-data"
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "image",
                    "mime": "image/jpeg",
                    "data_base64": base64.b64encode(raw).decode("ascii"),
                },
            )
            assert up.status_code == 200, up.text
            media_id = up.json()["media_id"]

            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_image",
                    "text": "看看这个",
                    "message_type": "image",
                    "media_id": media_id,
                },
            )
            assert r.status_code == 200, r.text
            call = orch.calls[-1]
            assert call["query"] == "看看这个"
            attachments = call["attachments"]
            assert attachments, "attachments 必须非空"
            part = attachments[0]
            assert part["type"] == "image_url"
            assert part["image_url"]["url"].startswith("data:image/")

    asyncio.run(_run())


# ── ⑥ video 入站语义文本 ─────────────────────────────────────


def test_video_inbound_semantic_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.VisionHandler", _FakeVision)
        # 桩掉抽帧：不依赖环境 ffmpeg，返回一帧伪 jpeg
        monkeypatch.setattr(
            "api.app_v1.routes_chat._extract_video_frame",
            lambda path, ts: b"\xff\xd8\xff\x00fake-frame",
        )
        async with await _client() as c:
            orch = _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "video",
                    "mime": "video/mp4",
                    "data_base64": base64.b64encode(b"FAKEVIDEO").decode("ascii"),
                    "duration_ms": 5000,
                },
            )
            assert up.status_code == 200, up.text
            media_id = up.json()["media_id"]

            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_video",
                    "text": "",
                    "message_type": "video",
                    "media_id": media_id,
                    "duration_ms": 5000,
                },
            )
            assert r.status_code == 200, r.text
            query = orch.calls[-1]["query"]
            assert query.startswith("[视频画面：")
            assert "一只猫坐在窗台" in query
            assert orch.calls[-1]["message_type"] == "video"

    asyncio.run(_run())


# ── ⑦ thread 历史还原 meta 扩展字段 ──────────────────────────


def test_thread_history_restores_meta_fields(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mm.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)

        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            headers = await _consented(c)
            # 发一条语音消息（带转写 + 回复语音）
            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/mpeg",
                    "data_base64": base64.b64encode(b"VOICE").decode("ascii"),
                    "duration_ms": 1200,
                },
            )
            media_id = up.json()["media_id"]
            await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_hist_voice",
                    "text": "",
                    "message_type": "voice",
                    "media_id": media_id,
                    "duration_ms": 1200,
                },
            )
            # 再发一条表情包
            await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_hist_sticker",
                    "text": "",
                    "message_type": "sticker",
                    "sticker_id": "night",
                },
            )

            thread = (
                await c.get(f"{API_PREFIX}/chat/default/thread?limit=20", headers=headers)
            ).json()
            messages = thread["messages"]
            assert messages, thread

            voice_row = next(m for m in messages if m["message_type"] == "voice")
            assert voice_row["media_id"] == media_id
            assert voice_row["media_mime"] == "audio/mpeg"
            assert voice_row["media_duration_ms"] == 1200
            assert voice_row["voice_text"] == "今天天气怎么样"
            # 入站语音行的回复语音不在该行 voice 字段
            assert voice_row["voice"] is None

            sticker_row = next(m for m in messages if m["message_type"] == "sticker")
            assert sticker_row["sticker_id"] == "night"

            # 她的回复行：携带 sticker 与回复语音（voice 字段非空）
            reply_rows = [m for m in messages if m["sender"]["kind"] == "character"]
            assert reply_rows, messages
            reply_with_voice = next(
                (m for m in reply_rows if m["voice"] and m["voice"]["media_id"]), None
            )
            assert reply_with_voice is not None
            assert reply_with_voice["voice"]["mime"] == "audio/mpeg"

    asyncio.run(_run())

# ── ⑧ 视频按时长抽 5–8 帧（时序） ─────────────────────────────


def test_video_uses_5_to_8_ordered_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from api.app_v1 import routes_chat

    vision = _FakeVision()
    timestamps: list[float] = []

    monkeypatch.setattr(
        "multimodal.multimodal_processor.VisionHandler", lambda llm: vision
    )
    monkeypatch.setattr(
        app_deps, "orchestrator", lambda: SimpleNamespace(components={})
    )
    monkeypatch.setattr(
        routes_chat,
        "_extract_video_frame",
        lambda path, ts: timestamps.append(ts) or b"\xff\xd8\xff\x00frame",
    )
    monkeypatch.setattr(
        routes_chat.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(stdout="12.0\n"),
    )

    async def _run() -> None:
        out = await routes_chat._describe_video(b"FAKEVIDEO")
        assert out.startswith("[视频画面：按时间顺序 7 帧："), out
        assert "1.一只猫坐在窗台" in out
        assert len(timestamps) == 7, timestamps
        assert timestamps == sorted(timestamps), timestamps
        assert len(vision.prompts) == 7, vision.prompts
        assert "第 1/7 帧" in vision.prompts[0]
        assert "第 7/7 帧" in vision.prompts[-1]

    asyncio.run(_run())


# ── ⑨ 通话轮次语音：上传 media_id → ASR → 编排（voice）→ TTS ──


def test_call_voice_turn_transcribes_and_tts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "call.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)
        monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])
        async with await _client() as c:
            orch = _stub_orch(monkeypatch, sm)
            headers = await _consented(c)

            up = await c.post(
                f"{API_PREFIX}/media/upload",
                headers=headers,
                json={
                    "kind": "voice",
                    "mime": "audio/wav",
                    "data_base64": base64.b64encode(b"FAKEWAV").decode("ascii"),
                    "duration_ms": 3400,
                },
            )
            assert up.status_code == 200, up.text
            media_id = up.json()["media_id"]

            start = await c.post(
                f"{API_PREFIX}/calls",
                headers=headers,
                json={"character_id": "default", "mode": "audio"},
            )
            assert start.status_code == 200, start.text
            call_id = start.json()["call_id"]

            r = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn",
                headers=headers,
                json={
                    "text": "",
                    "media_id": media_id,
                    "duration_ms": 3400,
                    "turn_index": 0,
                },
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["transcript"] == "今天天气怎么样", body
            assert body["reply"] == "我在呢"
            assert body["media_id"] == media_id
            assert body["media_duration_ms"] == 3400
            assert body["audio_base64"], body
            assert body["mime"] == "audio/mpeg"
            assert orch.calls[-1]["query"] == "今天天气怎么样"
            assert orch.calls[-1]["message_type"] == "voice"

            # 文字输入保留兜底
            r2 = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn",
                headers=headers,
                json={"text": "在忙吗", "turn_index": 1},
            )
            assert r2.status_code == 200, r2.text
            b2 = r2.json()
            assert b2["transcript"] == "在忙吗"
            assert b2["media_id"] is None
            assert orch.calls[-1]["query"] == "在忙吗"

            # text / media_id 都空 → 422
            r3 = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn",
                headers=headers,
                json={"text": "", "turn_index": 2},
            )
            assert r3.status_code == 422, r3.text

            # 冒用非本人 / 非 voice 的 media_id → 422
            r4 = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn",
                headers=headers,
                json={"text": "", "media_id": "md_not_mine", "turn_index": 3},
            )
            assert r4.status_code == 422, r4.text

    asyncio.run(_run())
