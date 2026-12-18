"""1.8.0 记忆增强 BFF 测试（P1-5）。

覆盖：收藏增删与过滤 / 转发写入目标线程（单聊 + 群聊）/ 按角色筛选（关联表 +
情景 metadata character_id）/ 按角色清空 / 跨用户隔离。

情景记忆走向量库替身 `_FakeColl`；结构化记忆落到临时 sqlite，不碰真实库。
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
from group_runtime import room_store
from group_runtime.models import RoomState, new_room_id, now_ts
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
            "email": f"mem18_{tag}@example.com",
            "username": f"mem18_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mem18_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers={"Authorization": f"Bearer {body['access_token']}"},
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


def _insert_fact(
    sm: StructuredMemory, uid: int, fact: str, category: str = "general"
) -> None:
    ts = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO user_facts(fact, category, confidence, user_key, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (fact, category, 0.8, f"{uid}:app", ts, ts),
        )


def _insert_episode(
    vm: _FakeVM,
    uid: int,
    episode_id: str,
    content: str,
    summary: str = "",
    character_id: str = "",
) -> None:
    coll = vm._collections["episodic_memory"]
    meta = {
        "type": "episode",
        "episode_id": episode_id,
        "session_id": f"{uid}:app",
        "summary": summary,
        "importance": 0.6,
        "timestamp": int(time.time()),
        "character_id": character_id,
    }
    doc_id = vm.document_id("text", content, meta)
    coll.upsert(documents=[content], metadatas=[meta], ids=[doc_id])


def _fact_id(sm: StructuredMemory, uid: int, fact: str) -> str:
    with sm.get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM user_facts WHERE user_key=? AND fact=? AND status='active'",
            (f"{uid}:app", fact),
        ).fetchone()
    return str(row["id"])


def test_favorite_add_remove_and_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "你喜欢喝拿铁")
                _insert_episode(vm, uid, "ep_1", "上周逛了书店", summary="书店回忆")
                _stub(monkeypatch, sm, vm)
                fact_id = _fact_id(sm, uid, "你喜欢喝拿铁")

                fav = await c.post(
                    f"{API_PREFIX}/memories/{fact_id}/favorite",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert fav.status_code == 200, fav.text
                assert fav.json()["favorited"] is True

                r = await c.get(
                    f"{API_PREFIX}/memories?favorite=true&kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                items = r.json()["items"]
                assert len(items) == 1
                assert items[0]["id"] == fact_id

                unfav = await c.delete(
                    f"{API_PREFIX}/memories/{fact_id}/favorite",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert unfav.status_code == 200, unfav.text
                r2 = await c.get(
                    f"{API_PREFIX}/memories?favorite=true&kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r2.json()["items"] == []

        asyncio.run(_run())
    finally:
        sm.close()


def test_forward_writes_chat_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_chat.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "你对芒果过敏")
                _stub(monkeypatch, sm, vm)
                fact_id = _fact_id(sm, uid, "你对芒果过敏")

                fwd = await c.post(
                    f"{API_PREFIX}/memories/{fact_id}/forward",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"target_kind": "chat", "target_id": "default"},
                )
                assert fwd.status_code == 200, fwd.text
                message_id = fwd.json()["message_id"]
                assert message_id

                with sm.get_connection() as conn:
                    row = conn.execute(
                        "SELECT role, content, character_id, session_id FROM chat_history "
                        "WHERE id=?",
                        (int(message_id),),
                    ).fetchone()
                assert row is not None
                assert row["role"] == "user"
                assert row["content"] == "你对芒果过敏"
                assert row["character_id"] == "default"
                assert str(row["session_id"]).startswith(f"{uid}:")

        asyncio.run(_run())
    finally:
        sm.close()


def test_forward_writes_group_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_group.sqlite3"))
    vm = _FakeVM(_FakeColl())
    store = room_store.GroupStore(str(tmp_path / "group.sqlite3"))
    # group_runtime.service 的 `_store` 在模块导入时按 AGF_GROUP_DB 绑一次；整跑时可能已被
    # 别的用例先导入并绑到另一个临时库，这里显式指回本用例的库，避免顺序依赖。
    from group_runtime import service as group_service_mod

    monkeypatch.setattr(group_service_mod, "_store", store)
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_episode(vm, uid, "ep_g", "群里提过喜欢蓝调", summary="蓝调")
                _stub(monkeypatch, sm, vm)
                room_id = new_room_id()
                store.upsert_room(
                    RoomState(
                        room_id=room_id,
                        user_id=uid,
                        name="小群",
                        members=["default"],
                        created_at=now_ts(),
                    )
                )

                fwd = await c.post(
                    f"{API_PREFIX}/memories/episode:ep_g/forward",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"target_kind": "group", "target_id": room_id},
                )
                assert fwd.status_code == 200, fwd.text
                message_id = fwd.json()["message_id"]

                events = store.load_events(uid, room_id)
                mine = [e for e in events if e.id == message_id]
                assert len(mine) == 1
                assert mine[0].sender_id == f"user:{uid}"
                assert "蓝调" in mine[0].text

        asyncio.run(_run())
    finally:
        sm.close()


def test_scope_filter_by_character(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_scope.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "绑定给默认角色的事实")
                _insert_fact(sm, uid, "未绑定角色的事实")
                _insert_episode(vm, uid, "ep_d", "默认角色的回忆", character_id="default")
                _insert_episode(vm, uid, "ep_o", "别的角色的回忆", character_id="other")
                _stub(monkeypatch, sm, vm)
                bound_id = _fact_id(sm, uid, "绑定给默认角色的事实")

                bind = await c.post(
                    f"{API_PREFIX}/memories/{bound_id}/scope",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"character_id": "default"},
                )
                assert bind.status_code == 200, bind.text

                r = await c.get(
                    f"{API_PREFIX}/memories?character_id=default&kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                items = r.json()["items"]
                ids = {it["id"] for it in items}
                assert bound_id in ids
                assert "episode:ep_d" in ids
                assert "未绑定角色的事实" not in [it["text"] for it in items]
                assert "episode:ep_o" not in ids

                # 不带角色过滤：全部出现
                r2 = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                texts = [it["text"] for it in r2.json()["items"]]
                assert "未绑定角色的事实" in texts
                assert "别的角色的回忆" in texts

        asyncio.run(_run())
    finally:
        sm.close()


def test_clear_by_character_only_touched_target(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_clear.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_fact(sm, uid, "默认角色事实")
                _insert_fact(sm, uid, "其他角色事实")
                _insert_episode(vm, uid, "ep_d", "默认角色回忆", character_id="default")
                _insert_episode(vm, uid, "ep_o", "其他角色回忆", character_id="other")
                _stub(monkeypatch, sm, vm)
                bound_id = _fact_id(sm, uid, "默认角色事实")

                await c.post(
                    f"{API_PREFIX}/memories/{bound_id}/scope",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"character_id": "default"},
                )

                cleared = await c.delete(
                    f"{API_PREFIX}/memories?character_id=default",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert cleared.status_code == 200, cleared.text
                # 1 条事实 + 1 条情景
                assert cleared.json()["deleted"] == 2

                r = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token}"},
                )
                texts = [it["text"] for it in r.json()["items"]]
                assert "默认角色事实" not in texts
                assert "其他角色事实" in texts
                assert "默认角色回忆" not in texts
                assert "其他角色回忆" in texts

        asyncio.run(_run())
    finally:
        sm.close()


def test_cross_user_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_iso.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token_a, uid_a = await _register(c)
                token_b, _uid_b = await _register(c)
                _insert_fact(sm, uid_a, "A 的私密事实")
                _insert_episode(vm, uid_a, "ep_a", "A 的私密回忆")
                _stub(monkeypatch, sm, vm)
                fact_a = _fact_id(sm, uid_a, "A 的私密事实")

                # B 看不到 A 的记忆
                r = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token_b}"},
                )
                assert r.json()["items"] == []

                # B 不能收藏 / 转发 A 的记忆
                fav = await c.post(
                    f"{API_PREFIX}/memories/{fact_a}/favorite",
                    headers={"Authorization": f"Bearer {token_b}"},
                )
                assert fav.status_code == 422, fav.text
                fwd = await c.post(
                    f"{API_PREFIX}/memories/{fact_a}/forward",
                    headers={"Authorization": f"Bearer {token_b}"},
                    json={"target_kind": "chat", "target_id": "default"},
                )
                assert fwd.status_code == 422, fwd.text

                # B 清空不会动 A 的记忆
                await c.delete(
                    f"{API_PREFIX}/memories",
                    headers={"Authorization": f"Bearer {token_b}"},
                )
                r2 = await c.get(
                    f"{API_PREFIX}/memories?kind=all",
                    headers={"Authorization": f"Bearer {token_a}"},
                )
                texts = [it["text"] for it in r2.json()["items"]]
                assert "A 的私密事实" in texts
                assert "A 的私密回忆" in texts

        asyncio.run(_run())
    finally:
        sm.close()
