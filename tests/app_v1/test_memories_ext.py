"""记忆库扩展（1.7.0）：事实 + 情景回忆的列表 / 搜索 / 改 / 删 / 清空 / 隔离。

情景记忆走向量库 `episodic_memory` 集合；测试用内存假集合替身，不联网、不碰
chroma 真实路径。归属一律按 `session_id` 前缀 `{uid}:` 校验。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_memories
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

UTC = timezone.utc


class _FakeColl:
    """内存替身：对齐 chroma collection 的 get / delete / upsert 最小口径。"""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def get(self, where: dict[str, Any] | None = None, include: list[str] | None = None):
        rows = self.rows
        if where:
            for key, value in where.items():
                rows = [r for r in rows if r["metadata"].get(key) == value]
        return {
            "ids": [r["id"] for r in rows],
            "metadatas": [r["metadata"] for r in rows],
            "documents": [r["document"] for r in rows],
        }

    def delete(self, ids: list[str]) -> None:
        self.rows = [r for r in self.rows if r["id"] not in ids]

    def upsert(self, documents: list[str], metadatas: list[dict[str, Any]], ids: list[str]) -> None:
        for doc, meta, _id in zip(documents, metadatas, ids, strict=False):
            self.rows = [r for r in self.rows if r["id"] != _id]
            self.rows.append({"id": _id, "metadata": meta, "document": doc})


class _FakeVM:
    def __init__(self, coll: _FakeColl) -> None:
        self._collections = {"episodic_memory": coll}

    def document_id(self, kind: str, text: str, meta: dict[str, Any]) -> str:
        digest = hashlib.md5(
            f"{text}|{meta.get('episode_id', '')}".encode()
        ).hexdigest()[:12]
        return f"ep_{digest}"


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_memories.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[str, int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"memx_{tag}@example.com",
            "username": f"memx_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"memx_{tag}",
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
    return body["access_token"], int(body["user"]["id"])


def _stub(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory, vm: _FakeVM) -> None:
    from api.deps import deps as core_deps

    class _Mem:
        structured_memory = sm
        vector_memory = vm

    class _Orch:
        components: dict[str, Any] = {"memory": _Mem()}

    monkeypatch.setattr(core_deps, "orch", _Orch())


def _insert_fact(sm: StructuredMemory, uid: int, fact: str, category: str = "general") -> None:
    ts = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO user_facts(fact, category, confidence, user_key, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (fact, category, 0.8, f"{uid}:app", ts, ts),
        )


def _insert_episode(
    vm: _FakeVM, uid: int, episode_id: str, content: str, summary: str = ""
) -> None:
    coll = vm._collections["episodic_memory"]
    meta = {
        "type": "episode",
        "episode_id": episode_id,
        "session_id": f"{uid}:app",
        "summary": summary,
        "importance": 0.6,
        "timestamp": int(time.time()),
    }
    doc_id = vm.document_id("text", content, meta)
    coll.upsert(documents=[content], metadatas=[meta], ids=[doc_id])


def test_all_returns_facts_and_episodes_with_counts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "你喜欢喝拿铁")
                _insert_episode(vm, uid, "ep_1", "上周一起逛了书店", summary="书店回忆")
                # 他人情景：不计入
                _insert_episode(vm, 99999, "ep_other", "对方的私密回忆")
                _stub(monkeypatch, sm, vm)

                r = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                body = r.json()
                assert body["counts"] == {"facts": 1, "episodes": 1}
                assert body["total"] == 2
                kinds = {item["kind"] for item in body["items"]}
                assert kinds == {"fact", "episode"}
                by_id = {item["id"]: item for item in body["items"]}
                assert by_id["episode:ep_1"]["text"] == "书店回忆"
                assert by_id["episode:ep_1"]["editable"] is True
                assert "对方的私密回忆" not in [i["text"] for i in body["items"]]

        asyncio.run(_run())
    finally:
        sm.close()


def test_episode_search_filter(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mem2.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_episode(vm, uid, "ep_a", "周末去看了海")
                _insert_episode(vm, uid, "ep_b", "在咖啡馆写代码")
                _stub(monkeypatch, sm, vm)

                r = await c.get(
                    f"{API_PREFIX}/memories?kind=episode&q=海",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                items = r.json()["items"]
                assert len(items) == 1
                assert items[0]["id"] == "episode:ep_a"

        asyncio.run(_run())
    finally:
        sm.close()


def test_patch_episode_updates_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mem3.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_episode(vm, uid, "ep_1", "旧的回忆内容")
                _stub(monkeypatch, sm, vm)

                r = await c.patch(
                    f"{API_PREFIX}/memories/episode:ep_1",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"text": "更正后的回忆", "confidence": 0.9},
                )
                assert r.status_code == 200, r.text
                assert r.json()["updated"] is True

                r2 = await c.get(
                    f"{API_PREFIX}/memories?kind=episode",
                    headers={"Authorization": f"Bearer {token}"},
                )
                items = r2.json()["items"]
                assert len(items) == 1
                assert items[0]["text"] == "更正后的回忆"
                assert items[0]["confidence"] == pytest.approx(0.9)

        asyncio.run(_run())
    finally:
        sm.close()


def test_patch_episode_rejects_other_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem4.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_episode(vm, 99999, "ep_other", "他人回忆")
                _stub(monkeypatch, sm, vm)

                r = await c.patch(
                    f"{API_PREFIX}/memories/episode:ep_other",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"text": "越权改写"},
                )
                assert r.status_code == 422, r.text
                assert r.json()["error_code"] == "APP_INVALID_INPUT"
                # 未被改写
                coll = vm._collections["episodic_memory"]
                got = coll.get(where={"episode_id": "ep_other"})
                assert got["documents"][0] == "他人回忆"

        asyncio.run(_run())
    finally:
        sm.close()


def test_delete_episode(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "mem5.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_episode(vm, uid, "ep_1", "要删掉的回忆")
                _stub(monkeypatch, sm, vm)

                r = await c.delete(
                    f"{API_PREFIX}/memories/episode:ep_1",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                assert r.json()["deleted"] is True

                r2 = await c.get(
                    f"{API_PREFIX}/memories?kind=episode",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r2.json()["items"] == []

        asyncio.run(_run())
    finally:
        sm.close()


def test_clear_memories_only_current_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem6.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "我的事实")
                _insert_episode(vm, uid, "ep_1", "我的回忆")
                _insert_fact(sm, 99999, "他人事实")
                _insert_episode(vm, 99999, "ep_other", "他人回忆")
                _stub(monkeypatch, sm, vm)

                r = await c.delete(
                    f"{API_PREFIX}/memories",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                body = r.json()
                assert body["deleted"] == 2

                # 自己的已清空，他人的保留
                r2 = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r2.json()["items"] == []

                coll = vm._collections["episodic_memory"]
                others = coll.get(where={"episode_id": "ep_other"})
                assert others["documents"] == ["他人回忆"]

        asyncio.run(_run())
    finally:
        sm.close()


def test_fact_patch_and_delete_roundtrip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem7.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "记错的事实", category="preference")
                _stub(monkeypatch, sm, vm)

                r = await c.get(
                    f"{API_PREFIX}/memories",
                    headers={"Authorization": f"Bearer {token}"},
                )
                fact_id = r.json()["items"][0]["id"]

                p = await c.patch(
                    f"{API_PREFIX}/memories/{fact_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"fact": "更正后的事实", "category": "habit"},
                )
                assert p.status_code == 200, p.text
                assert p.json()["updated"] is True

                r2 = await c.get(
                    f"{API_PREFIX}/memories",
                    headers={"Authorization": f"Bearer {token}"},
                )
                item = r2.json()["items"][0]
                assert item["fact"] == "更正后的事实"
                assert item["category"] == "习惯"

                d = await c.delete(
                    f"{API_PREFIX}/memories/{fact_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert d.status_code == 200, d.text
                assert d.json()["deleted"] is True
                r3 = await c.get(
                    f"{API_PREFIX}/memories",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r3.json()["items"] == []

        asyncio.run(_run())
    finally:
        sm.close()
