"""推理 / 思考标签泄漏回归（并行任务 B）。

覆盖真实链路各道防线：
* provider 边界：`reasoning_content` 字段整段丢弃；正文内嵌 `<think>…</think>`
  跨 chunk 分片完整剥离；非流式回复同样清洗；
* 路由二次清洗：单聊流式 / 非流式 SSE 出包无思考碎片；历史重载 DTO 干净；
* 通话流：回退链 reply / segment 文本无英文推理残留；
* 正常英文对话不被误删；系统提示含中文 + 禁推理约束；
* 纯函数状态机：未闭合 think、游离 `</think>`、大小写变体。

不联网、不连真实 LLM；provider 用假 httpx 客户端回放 SSE。
"""

from __future__ import annotations

import asyncio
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
from llm_provider.openai_compatible_provider import OpenAICompatibleProvider
from my_character.persona_engine import PersonaEngine
from shisi.memory.legacy.structured_memory import StructuredMemory
from utils.reply_sanitizer import ReasoningFilter, clean_reasoning

DIRTY_REPLY = (
    "<think>The user is sending it again or this is the continuation. "
    "Actually I think the video IS the current message to respond to.</think>"
    "哼，我才没有想你"
)
CLEAN_REPLY = "哼，我才没有想你"
ENGLISH_REPLY = "Okay, I missed you too. See you tonight."


# ── 纯函数：状态机 ──────────────────────────────────────────


def test_strips_complete_think_block() -> None:
    out = clean_reasoning("<think>reasoning here</think>哈喽在吗")
    assert out == "哈喽在吗"


def test_strips_think_split_across_chunks() -> None:
    flt = ReasoningFilter()
    parts = [flt.feed("<think>"), flt.feed("the user is sending"), flt.feed(" again</think>"), flt.feed("在吗")]
    parts.append(flt.finish())
    assert "".join(parts) == "在吗"


def test_drops_unclosed_think_tail() -> None:
    flt = ReasoningFilter()
    out = flt.feed("哈喽") + flt.feed("<think>未闭合的内心独白") + flt.finish()
    assert out == "哈喽"


def test_stray_closing_tag_drops_reasoning_prefix() -> None:
    raw = (
        "The user is sending it again or this is the continuation. "
        "Actually I think the video IS the current message to respond to."
        "</think>哼，我才没有想你呢"
    )
    assert clean_reasoning(raw) == "哼，我才没有想你呢"


def test_stray_closing_tag_stream_drops_reasoning_prefix() -> None:
    flt = ReasoningFilter()
    parts = [
        flt.feed("The user is sending it "),
        flt.feed("again or this is the continuation."),
        flt.feed("</think>"),
        flt.feed("哼，我才没有想你呢"),
        flt.finish(),
    ]
    assert "".join(parts) == "哼，我才没有想你呢"


def test_think_tag_case_insensitive() -> None:
    assert clean_reasoning("<THINK>cap</THINK>正常") == "正常"


def test_keeps_normal_english_reply() -> None:
    assert clean_reasoning(ENGLISH_REPLY) == ENGLISH_REPLY


def test_keeps_chinese_reply() -> None:
    assert clean_reasoning("哼，才不理你呢") == "哼，才不理你呢"


def test_clean_reasoning_empty() -> None:
    assert clean_reasoning("") == ""
    assert clean_reasoning(None) == ""


# ── provider 边界（假 httpx 客户端回放 SSE）────────────────


class _FakeStreamResp:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    async def __aenter__(self) -> _FakeStreamResp:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    def raise_for_status(self) -> None:
        return None

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakePostResp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.text = ""

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeClient:
    def __init__(self, lines: list[str], payload: dict[str, Any] | None = None) -> None:
        self._lines = lines
        self._payload = payload or {}

    def stream(self, method: str, url: str, **kw: Any) -> _FakeStreamResp:
        return _FakeStreamResp(self._lines)

    async def post(self, url: str, **kw: Any) -> _FakePostResp:
        return _FakePostResp(self._payload)


def _make_provider(
    monkeypatch: pytest.MonkeyPatch,
    lines: list[str],
    payload: dict[str, Any] | None = None,
) -> OpenAICompatibleProvider:
    provider = OpenAICompatibleProvider(provider_name="fake", api_key="k", api_base="https://fake/v1", model="m")
    fake = _FakeClient(lines, payload)
    monkeypatch.setattr(OpenAICompatibleProvider, "_async_client", property(lambda self: fake))
    return provider


def test_provider_stream_ignores_reasoning_content_and_strips_think(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = [
        'data: {"choices":[{"delta":{"reasoning_content":"The user is sending it again"}}]}',
        'data: {"choices":[{"delta":{"content":"<think>"}}]}',
        'data: {"choices":[{"delta":{"content":"ties back to the walk"}}]}',
        'data: {"choices":[{"delta":{"content":"</think>"}}]}',
        'data: {"choices":[{"delta":{"content":"我才没有想你呢"}}]}',
        "data: [DONE]",
    ]
    provider = _make_provider(monkeypatch, lines)

    async def _run() -> list[str]:
        tokens: list[str] = []
        async for token in provider._stream_chat({"model": "m", "messages": []}, "m"):
            tokens.append(token)
        return tokens

    tokens = asyncio.run(_run())
    joined = "".join(tokens)
    assert joined == "我才没有想你呢"
    assert "reasoning" not in joined.lower()
    assert "ties back" not in joined
    assert "think" not in joined.lower()


def test_provider_nonstream_cleans_think_block(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"choices": [{"message": {"content": "<think>Short tsundere</think>哼，才不理你"}}]}
    provider = _make_provider(monkeypatch, [], payload)

    async def _run() -> str:
        return await provider.chat(query="hi", system_prompt="", history=[])

    out = asyncio.run(_run())
    assert out == "哼，才不理你"
    assert "tsundere" not in out
    assert "think" not in out.lower()


# ── 路由：单聊 SSE / 历史重载 ───────────────────────────────


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _FakeLLM:
    async def chat(self, **kwargs: Any) -> str:
        return "嗯。"


class _Orch:
    def __init__(self, sm: StructuredMemory, reply: str) -> None:
        self.sm = sm
        self.reply = reply
        self.components: dict[str, Any] = {"llm": _FakeLLM(), "memory": _Memory(sm)}

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", self.reply)):
                conn.execute(
                    "INSERT INTO chat_history(role, content, session_id, character_id, created_at) VALUES(?,?,?,?,?)",
                    (role, content, session_id, cid, stamp),
                )

    async def process_message(
        self,
        query: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        user_id: int | None = None,
        **_kw: Any,
    ) -> dict[str, Any]:
        self._write_rows(query, session_id, character_id)
        return {"reply": self.reply, "emotion": None}

    def process_message_stream(
        self,
        query: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        user_id: int | None = None,
        **_kw: Any,
    ):
        self._write_rows(query, session_id, character_id)
        reply = self.reply

        async def _gen():
            yield {"type": "token", "content": reply}
            yield {"type": "done", "reply": reply, "emotion": None}

        return _gen()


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
            "email": f"rg_{tag}@example.com",
            "username": f"rg_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"rg_{tag}",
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


def _stub(monkeypatch: pytest.MonkeyPatch, orch: _Orch) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", orch)
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})


def _assert_no_reasoning(events: list[dict[str, Any]]) -> None:
    blob = json.dumps(events, ensure_ascii=False)
    assert "<think>" not in blob and "</think>" not in blob
    for leak in ("The user", "Actually", "ties back", "continuation"):
        assert leak not in blob, blob


def test_stream_sse_exposes_no_reasoning_bubbles(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "stream.sqlite3"))
    orch = _Orch(sm, DIRTY_REPLY)

    async def _run() -> None:
        async with await _client() as c:
            _stub(monkeypatch, orch)
            headers = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={"client_msg_id": "rg_stream_1", "text": "在吗", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            _assert_no_reasoning(events)
            bubbles = [e["text"] for e in events if e["type"] == "bubble"]
            joined = "".join(bubbles)
            assert CLEAN_REPLY in joined or "想你" in joined
            done = next(e for e in events if e["type"] == "done")
            assert "think" not in json.dumps(done, ensure_ascii=False).lower()

    asyncio.run(_run())


def test_nonstream_reply_and_history_are_clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "sync.sqlite3"))
    orch = _Orch(sm, DIRTY_REPLY)

    async def _run() -> None:
        async with await _client() as c:
            _stub(monkeypatch, orch)
            headers = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/messages",
                headers=headers,
                json={"client_msg_id": "rg_sync_1", "text": "在吗", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert "think" not in json.dumps(body, ensure_ascii=False).lower()
            assert any("想你" in b for b in body["bubbles"])

            th = await c.get(f"{API_PREFIX}/chat/default/thread", headers=headers)
            assert th.status_code == 200, th.text
            msgs = th.json()["messages"]
            assistant = next(m for m in msgs if m["sender"]["kind"] == "character")
            blob = json.dumps(assistant, ensure_ascii=False)
            assert "<think>" not in blob and "</think>" not in blob
            assert "The user" not in blob and "continuation" not in blob
            assert "想你" in assistant["text"]

    asyncio.run(_run())


def test_english_reply_is_not_mangled(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "en.sqlite3"))
    orch = _Orch(sm, ENGLISH_REPLY)

    async def _run() -> None:
        async with await _client() as c:
            _stub(monkeypatch, orch)
            headers = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={"client_msg_id": "rg_en_1", "text": "hey", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            bubbles = [e["text"] for e in events if e["type"] == "bubble"]
            joined = " ".join(bubbles)
            assert "missed you" in joined, joined
            assert "tonight" in joined, joined

    asyncio.run(_run())


# ── 通话流：回退链 reply 干净 ───────────────────────────────


def test_call_turn_reply_is_clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "call.sqlite3"))
    orch = _Orch(sm, DIRTY_REPLY)

    async def _run() -> None:
        from api.deps import deps as core_deps

        async with await _client() as c:
            monkeypatch.setattr(core_deps, "orch", orch)
            monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
            monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])
            headers = await _consented(c)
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
                json={"text": "在吗", "message_type": "voice"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            blob = json.dumps(body, ensure_ascii=False)
            assert "<think>" not in blob and "</think>" not in blob
            assert "The user" not in blob and "continuation" not in blob
            assert "想你" in body["reply"]

    asyncio.run(_run())


# ── 系统提示：中文 + 禁推理约束 ────────────────────────────


def test_system_prompt_constraint_forbids_reasoning_and_enforces_chinese() -> None:
    layer = PersonaEngine._build_constraint_layer(object())  # type: ignore[arg-type]
    assert "中文" in layer
    assert "推理" in layer
    assert "内心独白" in layer
    assert "<think>" in layer
