"""连续长句分块回归：无标点长句 / 标点长段在 App 聊天链路必须拆成多条短气泡。

2026-12-18 线上反馈「连续长句没有分块」：
1. `routes_chat.stream_message` 先 de_punctuate(raw_reply) 再 plan_bubbles，
   标点被删光后 `_clauses` 只能把整段当成一个超长句；
2. `_pack` 允许 1.5×上限不切，`plan_bubbles` 超条数时又用空格把余下气泡 join 成超长尾气泡。
这里用真实路由 + 假编排器覆盖流式 / 非流式两条回复落气泡链路。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, style
from api.app_v1 import deps as app_deps
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

LONG_CONTINUOUS = (
    "今天下午我一直在想你说的那件事其实我觉得你也没有必要太担心了"
    "因为事情总会慢慢好起来的而且你一直都很努力我看得见"
)

LONG_PUNCTUATED = (
    "今天本来想早点睡的。结果刷手机刷到现在。"
    "明天又要起不来了，怎么办啊。"
)


class _FakeLLM:
    async def chat(self, **kwargs: Any) -> str:
        return "嗯。"


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    """按脚本回放固定原文的假编排器（不联网、不连真实 LLM）。"""

    def __init__(self, sm: StructuredMemory, reply: str) -> None:
        self.sm = sm
        self.reply = reply
        self.components: dict[str, Any] = {"llm": _FakeLLM(), "memory": _Memory(sm)}
        self.stream_calls: list[str] = []
        self.sync_calls: list[str] = []

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", self.reply)):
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
        **_kw: Any,
    ) -> dict[str, Any]:
        self.sync_calls.append(query)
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
        self.stream_calls.append(query)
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


async def _register(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"bc_{tag}@example.com",
            "username": f"bc_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"bc_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    r = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert r.status_code == 200, r.text
    return headers


def _flatten(bubbles: list[str]) -> str:
    return "".join(bubbles).replace(" ", "")


def test_plan_bubbles_splits_continuous_long_sentence() -> None:
    bubbles = style.plan_bubbles(LONG_CONTINUOUS)

    assert len(bubbles) >= 2, bubbles
    assert all(len(b) <= style.DEFAULT_STYLE["max_chars"] for b in bubbles), bubbles
    assert _flatten(bubbles) == style.de_punctuate(LONG_CONTINUOUS).replace(" ", "")


def test_plan_bubbles_very_long_text_does_not_merge_into_wall() -> None:
    raw = "今天天气很好" * 20  # 120 字无标点
    bubbles = style.plan_bubbles(raw)

    assert len(bubbles) >= 4, bubbles
    assert all(len(b) <= 30 for b in bubbles), bubbles
    assert _flatten(bubbles) == raw


def test_plan_bubbles_keeps_punctuation_sentence_boundaries() -> None:
    bubbles = style.plan_bubbles(LONG_PUNCTUATED)

    assert 2 <= len(bubbles) <= 4, bubbles
    assert all(len(b) <= 30 for b in bubbles), bubbles
    assert all("。" not in b and "，" not in b for b in bubbles)


def test_diversify_preserves_punctuation_for_chunking() -> None:
    repeated = "行，记下了。别催。"
    out = style.diversify(repeated, [repeated])
    assert out != repeated
    assert "。" in out and "，" in out


def test_stream_route_chunks_continuous_long_sentence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "stream.sqlite3"))
    orch = _Orch(sm, LONG_CONTINUOUS)

    async def _run() -> None:
        from api.deps import deps as core_deps

        async with await _client() as c:
            monkeypatch.setattr(core_deps, "orch", orch)
            monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
            headers = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={"client_msg_id": "bc_stream_1", "text": "在吗", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            events = _parse_sse(r.text)
            bubble_events = [e for e in events if e["type"] == "bubble"]
            pieces = [e["text"] for e in bubble_events]
            assert len(pieces) >= 2, events
            assert all(len(p) <= 30 for p in pieces), pieces
            assert _flatten(pieces) == style.de_punctuate(LONG_CONTINUOUS).replace(" ", "")
            done = next(e for e in events if e["type"] == "done")
            assert done["bubbles"] == pieces

    import asyncio

    asyncio.run(_run())


def test_nonstream_route_chunks_continuous_long_sentence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "sync.sqlite3"))
    orch = _Orch(sm, LONG_CONTINUOUS)

    async def _run() -> None:
        from api.deps import deps as core_deps

        async with await _client() as c:
            monkeypatch.setattr(core_deps, "orch", orch)
            monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
            headers = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/messages",
                headers=headers,
                json={"client_msg_id": "bc_sync_1", "text": "在吗", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            bubbles = r.json()["bubbles"]
            assert len(bubbles) >= 2, bubbles
            assert all(len(b) <= 30 for b in bubbles), bubbles
            assert _flatten(bubbles) == style.de_punctuate(LONG_CONTINUOUS).replace(" ", "")

    import asyncio

    asyncio.run(_run())


def test_plan_bubbles_very_long_never_merges_tail() -> None:
    raw = "今晚的月亮很亮" * 43  # 301 字无标点，>8 条也不能拼回尾块
    bubbles = style.plan_bubbles(raw)

    assert len(bubbles) >= 10, bubbles
    assert all(len(b) <= 30 for b in bubbles), bubbles
    assert _flatten(bubbles) == raw


def test_thread_history_exposes_chunked_bubbles_for_old_assistant_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "hist.sqlite3"))
    orch = _Orch(sm, LONG_CONTINUOUS)

    async def _run() -> None:
        from api.deps import deps as core_deps

        async with await _client() as c:
            monkeypatch.setattr(core_deps, "orch", orch)
            monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
            headers = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/chat/default/messages",
                headers=headers,
                json={"client_msg_id": "bc_hist_1", "text": "在吗", "message_type": "text"},
            )
            assert r.status_code == 200, r.text
            sent_bubbles = r.json()["bubbles"]
            th = await c.get(f"{API_PREFIX}/chat/default/thread", headers=headers)
            assert th.status_code == 200, th.text
            msgs = th.json()["messages"]
            assistant = next(m for m in msgs if m["sender"]["kind"] == "character")
            assert assistant["text"] == LONG_CONTINUOUS  # 旧库原文原样保留
            assert assistant["bubbles"] == sent_bubbles
            assert len(assistant["bubbles"]) >= 2
            assert all(len(b) <= 30 for b in assistant["bubbles"])

    import asyncio

    asyncio.run(_run())
