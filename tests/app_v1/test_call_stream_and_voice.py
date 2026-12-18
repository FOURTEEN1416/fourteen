"""1.6.0 通话 SSE / 语音短句分段 / 语音 prompt 约束回归（不联网）。

覆盖：
① style.plan_voice_segments：剥离动作/心理/emoji/markdown，每条 ≤18 字，长句拆多段；
② 语音/通话 prompt 约束追加在 system prompt 最末且覆盖小说式；
③ 聊天语音回复：SSE voice 事件带 segments（每段短语音），历史 thread 还原 voice.segments；
④ 通话 SSE：transcript → segment×N → done，逐段音频落 app_media、timings 齐全，
   mode=video 可接通；
⑤ 视频描述 prompt 每帧独立简短、无「相对上一帧」套话。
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

LONG_SPOKEN = "今天天气真好呀，我们出去走走吧！别总闷在屋里，好不好？"
LONG_WITH_ACTION = "（轻轻靠近你，歪头笑）今天天气真好呀，我们出去走走吧！别总闷在屋里，好不好？"


class _FakeTTS:
    def __init__(self) -> None:
        self.synced: list[str] = []

    async def synthesize(self, text: str, emotion: str = "", **kw: Any) -> SynthesizedAudio:
        self.synced.append(text)
        return SynthesizedAudio(data=b"OPUSFAKEAUDIO", fmt="mp3")


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    """假编排器：流式逐 token 吐固定长回复，并写 chat_history 两行。"""

    def __init__(self, sm: StructuredMemory, reply: str = LONG_WITH_ACTION) -> None:
        self.sm = sm
        self.reply = reply
        self.components: dict[str, Any] = {"llm": object(), "memory": _Memory(sm)}
        self.calls: list[dict[str, Any]] = []

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", self.reply)):
                conn.execute(
                    "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (role, content, session_id, cid, stamp),
                )

    async def process_message(self, query: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"query": query, **kw})
        self._write_rows(query, str(kw.get("session_id") or ""), str(kw.get("character_id") or ""))
        return {"reply": self.reply, "emotion": {"label": "HAPPY"}}

    def process_message_stream(self, query: str, **kw: Any):
        self.calls.append({"query": query, **kw})
        self._write_rows(query, str(kw.get("session_id") or ""), str(kw.get("character_id") or ""))
        reply = self.reply

        async def _gen():
            step = 5
            for i in range(0, len(reply), step):
                yield {"type": "token", "content": reply[i : i + step]}
            yield {"type": "done", "reply": reply, "emotion": {"label": "HAPPY"}}

        return _gen()


class _FakeASR:
    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.cfg = cfg

    async def process(self, audio_data: Any, source_format: str = "") -> dict[str, Any]:
        return {"text": "今天天气怎么样", "modality": "voice", "confidence": 0.9}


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
            "email": f"cs_{tag}@example.com",
            "username": f"cs_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"cs_{tag}",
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


# ── ① style 语音分段 ──────────────────────────────────────────


def test_plan_voice_segments_strips_actions_and_caps_each_segment() -> None:
    from api.app_v1 import style

    segs = style.plan_voice_segments(LONG_WITH_ACTION)
    assert len(segs) >= 2, segs
    assert all(len(s) <= 18 for s in segs), segs
    joined = "".join(segs)
    assert "轻轻" not in joined and "歪头" not in joined
    assert "今天天气真好" in joined and "出去走走" in joined
    # 表情/markdown/列表/链接/星号动作都不该被念出来
    dirty = "**重点** 😀 - 第一点\n~~删除~~ https://x.com/a （心里一紧）好呀"
    clean = style.plan_voice_segments(dirty)
    flat = "".join(clean)
    assert "重点" in flat and "第一点" in flat
    assert "*" not in flat and "😀" not in flat and "http" not in flat and "心里" not in flat
    assert all(len(s) <= 18 for s in clean)
    # 无标点长句也必须拆成 ≤18 的多段
    long_plain = "这是一段完全没有任何标点符号而且特别特别长的连续句子用来测试语音分段会不会把整段直接送去合成朗读"
    parts = style.plan_voice_segments(long_plain)
    assert len(parts) >= 3 and all(len(p) <= 18 for p in parts), parts
    assert "".join(parts) == long_plain


# ── ② 语音/通话 prompt 约束 ───────────────────────────────────


def test_voice_mode_rule_appended_last_and_forbids_actions() -> None:
    from utils.reply_mode import VOICE_MODE_RULE, append_voice_mode_rule

    base = "【回复模式：小说式】\n允许用括号写动作、神态、环境与心理细节。"
    out = append_voice_mode_rule(base)
    assert out.startswith(base)
    assert out.rstrip().endswith(VOICE_MODE_RULE.strip())
    assert "严禁括号" in VOICE_MODE_RULE and "1–2 句" in VOICE_MODE_RULE and "45" in VOICE_MODE_RULE
    assert "最高优先" in VOICE_MODE_RULE
    # 空 prompt 也能独立成立
    assert append_voice_mode_rule("").startswith("【语音/通话输出规则")


# ── ③ 聊天语音回复：多条短语音 + 历史还原 ────────────────────


def test_chat_voice_reply_emits_short_segments_and_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "voice_seg.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)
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
                    "duration_ms": 1500,
                },
            )
            media_id = up.json()["media_id"]
            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_voice_seg",
                    "text": "",
                    "message_type": "voice",
                    "media_id": media_id,
                    "duration_ms": 1500,
                },
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            voice_ev = next(e for e in events if e.get("type") == "voice")
            segs = voice_ev["segments"]
            assert len(segs) >= 2, segs
            assert all(1 <= len(s["text"]) <= 18 for s in segs), segs
            assert all(s["audio_base64"] for s in segs)
            assert voice_ev["audio_base64"] == segs[0]["audio_base64"]
            assert all("轻轻" not in s["text"] for s in segs)
            # TTS 是逐短句合成的，不是整段长文
            assert len(fake_tts.synced) == len(segs)
            assert all(len(t) <= 18 for t in fake_tts.synced), fake_tts.synced
            done = next(e for e in events if e.get("type") == "done")
            assert done["voice"]["segments"][0]["media_id"] == segs[0]["media_id"]

            # 历史：assistant 回复行 voice.segments 可还原（无 audio_base64，有 media_id）
            thread = (await c.get(f"{API_PREFIX}/chat/default/thread?limit=20", headers=headers)).json()
            row = next(
                m for m in thread["messages"] if m["sender"]["kind"] == "character" and m.get("voice")
            )
            hist_segs = row["voice"]["segments"]
            assert len(hist_segs) == len(segs)
            assert all(s["media_id"] and s["text"] and "audio_base64" not in s for s in hist_segs)
            got = await c.get(f"{API_PREFIX}/media/{hist_segs[0]['media_id']}", headers=headers)
            assert got.status_code == 200

    asyncio.run(_run())


# ── ④ 通话 SSE 流式分段 + video 模式 ─────────────────────────


def test_call_stream_emits_transcript_segments_done_with_timings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "call_stream.sqlite3"))

    async def _run() -> None:
        monkeypatch.setattr("multimodal.multimodal_processor.ASRHandler", _FakeASR)
        fake_tts = _FakeTTS()
        monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake_tts)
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
                    "duration_ms": 2200,
                },
            )
            media_id = up.json()["media_id"]

            start = await c.post(
                f"{API_PREFIX}/calls",
                headers=headers,
                json={"character_id": "default", "mode": "video"},
            )
            assert start.status_code == 200, start.text
            assert start.json()["mode"] == "video" and start.json()["video"] is True
            call_id = start.json()["call_id"]

            r = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn/stream",
                headers=headers,
                json={"media_id": media_id, "duration_ms": 2200, "turn_index": 0},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            assert events[0]["type"] == "transcript"
            assert events[0]["text"] == "今天天气怎么样"
            assert "asr_ms" in events[0]["timings"]
            segs = [e for e in events if e["type"] == "segment"]
            assert len(segs) >= 2, segs
            assert [s["index"] for s in segs] == list(range(len(segs)))
            assert all(len(s["text"]) <= 18 and s["audio_base64"] for s in segs), segs
            assert all("轻轻" not in s["text"] for s in segs)
            done = events[-1]
            assert done["type"] == "done"
            assert done["reply"] == LONG_WITH_ACTION
            assert len(done["segments"]) == len(segs)
            for key in ("asr_ms", "llm_first_token_ms", "tts_first_ms", "first_segment_ms", "total_ms"):
                assert key in done["timings"], done["timings"]
            assert done["timings"]["first_segment_ms"] <= done["timings"]["total_ms"]
            # 流式期间逐段合成（不是等 done 后整段）
            assert len(fake_tts.synced) == len(segs)
            assert all(len(t) <= 18 for t in fake_tts.synced)
            got = await c.get(f"{API_PREFIX}/media/{segs[0]['media_id']}", headers=headers)
            assert got.status_code == 200
            assert orch.calls[-1]["message_type"] == "voice"
            assert orch.calls[-1]["voice_mode"] is True

            # 文字兜底轮同样流式
            r2 = await c.post(
                f"{API_PREFIX}/calls/{call_id}/turn/stream",
                headers=headers,
                json={"text": "在忙吗", "turn_index": 1},
            )
            e2 = _parse_sse(r2.text)
            assert e2[0]["type"] == "transcript" and e2[0]["text"] == "在忙吗"
            assert any(e["type"] == "segment" for e in e2)
            assert e2[-1]["type"] == "done"

    asyncio.run(_run())


# ── ⑤ 视频帧 prompt 独立简短 ─────────────────────────────────


def test_video_prompt_is_concise_and_independent(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from api.app_v1 import routes_chat

    prompts: list[str] = []

    class _Vision:
        def __init__(self, llm: Any = None) -> None:
            pass

        async def process(self, image_data: Any, prompt: str | None = None) -> dict[str, Any]:
            if prompt:
                prompts.append(prompt)
            return {"text": "一只猫坐在窗台  \u3000" if len(prompts) == 1 else "猫伸了个懒腰"}

    monkeypatch.setattr("multimodal.multimodal_processor.VisionHandler", _Vision)
    monkeypatch.setattr(app_deps, "orchestrator", lambda: SimpleNamespace(components={}))
    monkeypatch.setattr(routes_chat, "_extract_video_frame", lambda path, ts: b"\xff\xd8frame")
    monkeypatch.setattr(
        routes_chat.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="12.0\n")
    )

    async def _run() -> None:
        out = await routes_chat._describe_video(b"FAKEVIDEO")
        assert out.startswith("[视频画面：按时间顺序 7 帧："), out
        assert len(prompts) == 7
        for i, p in enumerate(prompts):
            assert f"第 {i + 1}/7 帧" in p
            assert "不超过 22 个字" in p
            assert "不要联系其它帧" in p
            assert "相对上一帧" in p  # 只出现在「不要写…」里
            assert "不要写“相对上一帧”" in p

    asyncio.run(_run())


# ── ⑥ 音频转码走可 seek 临时文件（m4a 管道转换长录音会输出空 WAV）


def test_audio_converter_uses_seekable_temp_file(monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    from types import SimpleNamespace

    from voice import audio_converter as ac

    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kw: Any) -> Any:
        idx = cmd.index("-i")
        path = cmd[idx + 1]
        seen["path"] = path
        seen["exists"] = os.path.exists(path)
        seen["input"] = kw.get("input")
        return SimpleNamespace(returncode=0, stdout=b"RIFFWAV")

    monkeypatch.setattr(ac.subprocess, "run", fake_run)
    out = ac.AudioFormatConverter().to_wav(b"fake-m4a-bytes", source_format="m4a", sample_rate=16000)
    assert out == b"RIFFWAV"
    assert seen["exists"] is True and seen["input"] is None
    assert str(seen["path"]).endswith(".m4a")
    assert os.path.exists(seen["path"]) is False  # 用完即删
