"""1.8.0 全局搜索 BFF 契约测试（P1-12）。

四类真实数据源结构校验：
* messages  —— 内核同源 chat_history（种子行）；
* characters —— 可见角色卡（stub 可见列表 + 卡片）；
* knowledge —— CharacterKnowledgeService 检索（假服务替身）；
* moments  —— app_moments 文本（直接落 sqlite 替身）。

每条结果必须带 id / title / snippet / path；某 scope 缺省也返回空组。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_search_v18, store_v17
from api.app_v1 import deps as app_deps
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    def __init__(self, sm: StructuredMemory) -> None:
        self.components: dict[str, Any] = {"memory": _Memory(sm)}


class _FakeChunk:
    def __init__(self, content: str, source: str, source_id: str) -> None:
        self.content = content
        self.source = source
        self.source_id = source_id
        self.score = 1.0


class _FakeResult:
    def __init__(self, chunks: list[_FakeChunk]) -> None:
        self.chunks = chunks

    def get_top(self, k: int) -> list[_FakeChunk]:
        return self.chunks[:k]


class _FakeKnowledge:
    def search(self, cid: str, query: str, top_k: int = 5) -> _FakeResult:
        chunk = _FakeChunk("番茄牛腩的做法要先焯水", "web", "url:fake-1")
        chunks = [chunk] if query and query in chunk.content else []
        return _FakeResult(chunks)


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", _Orch(sm))


def _stub_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        app_deps,
        "character_card",
        lambda cid: {
            "id": cid,
            "name": "十四",
            "description": "喜欢番茄的温柔女孩",
        },
    )
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])


def _seed_message(sm: StructuredMemory, uid: int, cid: str, role: str, content: str) -> None:
    sid = f"{uid}:app:seed0001"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection(write=True) as conn:
        conn.execute(
            "INSERT INTO chat_history(role, content, session_id, character_id, created_at) VALUES(?,?,?,?,?)",
            (role, content, sid, cid, stamp),
        )


def _seed_moment(uid: int, character_id: str, text: str) -> None:
    with store_v17._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT INTO app_moments(id, user_id, character_id, author_kind, text, "
            "ts, likes, seed_index, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                f"seed_test_{uid}_{character_id}",
                uid,
                character_id,
                "character",
                text,
                1_700_000_000,
                3,
                1,
                1_700_000_000,
            ),
        )


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_search_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"gs_{tag}@example.com",
            "username": f"gs_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"gs_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    return headers, int(body["user"]["id"])


def test_global_search_four_scopes_structure(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "global.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            monkeypatch.setattr(routes_search_v18, "get_knowledge_service", lambda: _FakeKnowledge())
            headers, uid = await _register(c)

            _seed_message(sm, uid, "default", "user", "今晚做番茄牛腩")
            _seed_moment(uid, "default", "今天买到很甜的番茄")

            resp = await c.get(f"{API_PREFIX}/search?q=番茄", headers=headers)
            assert resp.status_code == 200, resp.text
            groups = resp.json()["groups"]
            scopes = [g["scope"] for g in groups]
            assert scopes == ["messages", "characters", "knowledge", "moments"]

            by_scope = {g["scope"]: g["items"] for g in groups}

            # messages：命中种子消息，path 跳转会话
            msg_items = by_scope["messages"]
            assert len(msg_items) == 1
            m = msg_items[0]
            assert m["id"]
            assert "番茄" in m["snippet"]
            assert m["path"] == "/chat/default"

            # characters：可见角色卡
            char_items = by_scope["characters"]
            assert len(char_items) == 1
            assert char_items[0]["title"] == "十四"
            assert char_items[0]["path"] == "/cast/default"

            # knowledge：假服务替身返回命中块
            kn_items = by_scope["knowledge"]
            assert len(kn_items) == 1
            assert kn_items[0]["id"] == "url:fake-1"
            assert kn_items[0]["path"] == "/knowledge/default"

            # moments：动态文本命中
            mo_items = by_scope["moments"]
            assert len(mo_items) == 1
            assert "番茄" in mo_items[0]["snippet"]
            assert mo_items[0]["path"] == "/moments/default"

            # 每条结果字段齐全
            for items in by_scope.values():
                for item in items:
                    assert {"id", "title", "snippet", "path"} <= set(item)

    asyncio.run(_run())


def test_global_search_scope_filter_and_empty(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "global_filter.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            monkeypatch.setattr(routes_search_v18, "get_knowledge_service", lambda: _FakeKnowledge())
            headers, uid = await _register(c)
            _seed_message(sm, uid, "default", "user", "关键词甲")

            # 只搜 messages
            resp = await c.get(f"{API_PREFIX}/search?q=关键词甲&scopes=messages", headers=headers)
            assert resp.status_code == 200, resp.text
            groups = resp.json()["groups"]
            assert [g["scope"] for g in groups] == ["messages"]
            assert len(groups[0]["items"]) == 1

            # 无命中：各组返回空列表
            empty = await c.get(f"{API_PREFIX}/search?q=不存在的词xyz", headers=headers)
            assert empty.status_code == 200, empty.text
            for group in empty.json()["groups"]:
                assert group["items"] == []

    asyncio.run(_run())
