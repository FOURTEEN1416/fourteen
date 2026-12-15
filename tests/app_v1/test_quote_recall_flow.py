"""单聊引用 / 撤回的落库与回读回归（2026-12-15 实机测试修复）。

实机发现并修掉的四个问题：
1. 引用自己的消息（reply_to=client_msg_id）解析出的 reply_snippet 是空的；
2. 她回复的 bubble 事件错误携带用户侧的 reply_snippet，界面在她的气泡上多出空引用块；
3. 引用她刚回复的 m_xxx 直接 422（没有把回复 id 绑到历史行）；
4. 撤回自己的消息把墓碑写在 client_msg_id 上，历史按行 id 查不到，重启后原文复活。

这里用真实路由 + 真实 sqlite（Fake 编排器只负责写 chat_history 两行）走完整链路。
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
from shisi.memory.legacy.structured_memory import StructuredMemory


class _FakeLLM:
    async def chat(self, **kwargs: Any) -> str:
        return "嗯。"


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    """假编排器：把用户消息与她的回复写成 chat_history 两行，回复固定为「嗯。」。"""

    def __init__(self, sm: StructuredMemory) -> None:
        self.sm = sm
        self.components: dict[str, Any] = {"llm": _FakeLLM(), "memory": _Memory(sm)}

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", "嗯。")):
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
        self._write_rows(query, session_id, character_id)
        return {"reply": "嗯。", "emotion": None}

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

        async def _gen():
            yield {"type": "token", "content": "嗯"}
            yield {"type": "done", "reply": "嗯。", "emotion": None}

        return _gen()


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", _Orch(sm))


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


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"qr_{tag}@example.com",
            "username": f"qr_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"qr_{tag}",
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
    return headers, int(body["user"]["id"])


def test_quote_and_recall_persist_across_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "flow.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            monkeypatch.setattr(
                app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"}
            )
            headers, _uid = await _register(c)

            # 1) 发第一条：bubble 事件不再夹带 reply_snippet
            r1 = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={"client_msg_id": "c_first", "text": "hello", "message_type": "text"},
            )
            assert r1.status_code == 200, r1.text
            events1 = _parse_sse(r1.text)
            bubbles1 = [e for e in events1 if e["type"] == "bubble"]
            assert bubbles1, events1
            assert all("reply_snippet" not in b for b in bubbles1)
            reply_id = next(e for e in events1 if e["type"] == "done")["message_id"]

            # 2) 引用自己的消息（reply_to=client_msg_id）
            r2 = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_quote",
                    "text": "引用回复",
                    "message_type": "text",
                    "reply_to": "c_first",
                },
            )
            assert r2.status_code == 200, r2.text
            events2 = _parse_sse(r2.text)
            assert all("reply_snippet" not in e for e in events2 if e["type"] == "bubble")

            thread = (await c.get(f"{API_PREFIX}/chat/default/thread?limit=10", headers=headers)).json()
            quoted = next(m for m in thread["messages"] if m["text"] == "引用回复")
            assert quoted["reply_to"] == "c_first"
            assert quoted["reply_snippet"] == {
                "message_id": "c_first",
                "text": "hello",
                "sender": "我",
            }
            assert all(
                m["reply_snippet"] is None
                for m in thread["messages"]
                if m["sender"]["kind"] == "character"
            )

            # 3) 引用她刚回复的 m_xxx：经绑定关系回查历史行，不再 422
            r3 = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_quote_reply",
                    "text": "引用你",
                    "message_type": "text",
                    "reply_to": reply_id,
                },
            )
            assert r3.status_code == 200, r3.text
            thread = (await c.get(f"{API_PREFIX}/chat/default/thread?limit=10", headers=headers)).json()
            quoted2 = next(m for m in thread["messages"] if m["text"] == "引用你")
            assert quoted2["reply_snippet"] == {
                "message_id": reply_id,
                "text": "嗯。",
                "sender": "十四",
            }

            # 4) 撤回自己的消息（按 client_msg_id）：墓碑落在真实历史行上，历史回读为墓碑
            rec = await c.post(
                f"{API_PREFIX}/chat/default/messages/c_first/recall", headers=headers
            )
            assert rec.status_code == 200, rec.text
            row_id = str(rec.json()["message_id"])
            assert row_id.isdigit()
            thread = (await c.get(f"{API_PREFIX}/chat/default/thread?limit=10", headers=headers)).json()
            tomb = next(m for m in thread["messages"] if m["message_id"] == row_id)
            assert tomb["recalled_at"] > 0
            assert tomb["text"] == ""

            # 5) 不能撤她的回复（m_xxx 或历史行 id 都拒）
            bad = await c.post(
                f"{API_PREFIX}/chat/default/messages/{reply_id}/recall", headers=headers
            )
            assert bad.status_code == 422, bad.text

            # 6) 引用已撤回的消息 → 422
            r4 = await c.post(
                f"{API_PREFIX}/chat/default/stream",
                headers=headers,
                json={
                    "client_msg_id": "c_q_recalled",
                    "text": "还能引用吗",
                    "message_type": "text",
                    "reply_to": "c_first",
                },
            )
            assert r4.status_code == 422, r4.text

    asyncio.run(_run())
