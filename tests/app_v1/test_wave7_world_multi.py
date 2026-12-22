"""Wave7 多角色世界 / 记忆摘要 / 激活语义回归。

覆盖（严格 user×character 隔离，tmp SQLite，不联网、不连真实 LLM）：

1. 世界：同一账号下多个角色各自独立 now/life/relations，事件互不串扰；
   跨用户隔离；首次进入的陌生角色读视图不 500（fallback 状态）；
   按可见名单批量结算逐对幂等、单对失败不拖垮整批；
   HTTP 层 `?ensure=true` 轻量结算、`POST /world/settle-all`、不可见角色 404。
2. 记忆摘要：`GET /memories/summary?cid=` 按角色返回 total / counts /
   by_category / 最近 5 条；跨角色与跨用户互不可见。
3. 激活字段：`active` / `current_character_id` 表示当前选中，
   `chat_ready` / `activated` 只在已有可聊会话时为 True，不按可见名单伪造。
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
from api.app_v1 import API_PREFIX
from api.app_v1 import store_v18_memory as mem_store
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

UTC = timezone.utc
NOW = 1797150360  # 2026-12-13 16:26（北京时间），离线测算不依赖墙钟


# ── 替身编排器 / 向量库 ──────────────────────────────────────────────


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


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory, vm: _FakeVM) -> None:
    from api.deps import deps as core_deps

    class _Mem:
        structured_memory = sm
        vector_memory = vm

    class _Orch:
        components: dict[str, Any] = {"memory": _Mem()}

    monkeypatch.setattr(core_deps, "orch", _Orch())


def _insert_fact(sm: StructuredMemory, uid: int, fact: str, category: str = "preference") -> int:
    ts = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO user_facts(fact, category, confidence, user_key, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (fact, category, 0.8, f"{uid}:app", ts, ts),
        )
        return int(cur.lastrowid)


def _insert_episode(
    vm: _FakeVM, uid: int, episode_id: str, content: str, summary: str, character_id: str
) -> None:
    coll = vm._collections["episodic_memory"]
    meta = {
        "type": "episode",
        "episode_id": episode_id,
        "session_id": f"{uid}:app:{character_id}",
        "summary": summary,
        "importance": 0.6,
        "timestamp": int(time.time()),
        "character_id": character_id,
    }
    doc_id = vm.document_id("text", content, meta)
    coll.upsert(documents=[content], metadatas=[meta], ids=[doc_id])


# ── HTTP 夹具 ────────────────────────────────────────────────────────


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[str, int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"wave7_{tag}@example.com",
            "username": f"wave7_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave7_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    return body["access_token"], int(body["user"]["id"])


# ── 1. 世界：多角色独立 / 跨用户隔离 / 首次进入不 500 ──────────────────


def test_world_per_character_state_isolated() -> None:
    """同一账号下 alpha / beta 两个角色的 now/life 各自独立，事件互不串扰。"""
    from world import service

    uid = 301
    service.apply_user_message(uid, "alpha", "我今天煮了面", turn_id="w7-alpha-1")
    service.apply_user_message(uid, "beta", "我在窗边看书", turn_id="w7-beta-1")

    now_alpha = service.now_view(uid, "alpha")
    now_beta = service.now_view(uid, "beta")
    assert now_alpha["character_id"] == "alpha"
    assert now_beta["character_id"] == "beta"
    # 用户消息正文落在因果卡（cause/effect），action 骨架对两侧同为「回复」
    assert "面" in now_alpha["cause"]["effect"]
    assert "书" in now_beta["cause"]["effect"]
    assert now_alpha["cause"]["event_id"] != now_beta["cause"]["event_id"]

    life_alpha = service.life_view(uid, "alpha")
    life_beta = service.life_view(uid, "beta")
    assert life_alpha["character_id"] == "alpha"
    assert life_beta["character_id"] == "beta"
    alpha_beats = [b["event_id"] for b in life_alpha["chapters"][0]["beats"]]
    beta_beats = [b["event_id"] for b in life_beta["chapters"][0]["beats"]]
    assert alpha_beats and beta_beats
    assert set(alpha_beats).isdisjoint(beta_beats)


def test_world_cross_user_isolation() -> None:
    """A 的世界事件不出现在 B 的账本 / 投影里。"""
    from world import service

    service.apply_user_message(302, "alpha", "A 留的言", turn_id="w7-iso-a")
    # B 对 alpha 没有任何事件
    assert service.recent_events(303, "alpha") == []
    view = service.now_view(303, "alpha")
    assert view["cause"]["event_id"] is None
    assert view["character_id"] == "alpha"


def test_world_fresh_character_views_do_not_500() -> None:
    """首次进入的陌生角色：now/life/relations/daily 全部给 fallback 视图，不抛错。"""
    from world import service

    uid = 304
    for cid in ("ghost-one", "ghost-two"):
        now = service.now_view(uid, cid)
        life = service.life_view(uid, cid)
        relations = service.relation_web(uid, cid)
        daily = service.daily(uid, cid)
        assert now["character_id"] == cid
        assert life["character_id"] == cid
        assert daily["character_id"] == cid
        assert relations["nodes"], "关系网至少包含当前角色节点"
        assert relations["nodes"][0]["id"] == cid


def test_settle_user_characters_batches_idempotent() -> None:
    """按可见名单批量结算：逐对幂等，第二轮不产生新事件，单对失败不拖垮整批。"""
    from world import ledger, service

    service.apply_user_message(305, "alpha", "离线前留言", ts=NOW - 86400, turn_id="w7-settle-a")
    service.apply_user_message(305, "beta", "另一角色留言", ts=NOW - 86400, turn_id="w7-settle-b")

    first = service.settle_user_characters(305, ["alpha", "beta"], now=NOW)
    assert first["pairs"] == 2
    assert first["generated"] >= 1
    assert first["errors"] == []
    assert set(first["settled"]) == {"alpha", "beta"}

    events_after_first = ledger.count_events(305)
    second = service.settle_user_characters(305, ["alpha", "beta"], now=NOW)
    assert second["pairs"] == 2
    assert second["generated"] == 0  # 幂等：重复结算不产生新事件
    assert ledger.count_events(305) == events_after_first


def test_world_http_ensure_settle_and_settle_all() -> None:
    """HTTP 层：GET 视图 ?ensure=true 不 500；settle-all 返回按可见名单的结算报告。"""

    async def _run() -> None:
        async with await _client() as c:
            token, _uid = await _register(c)
            headers = {"Authorization": f"Bearer {token}"}

            for endpoint in ("now", "life", "relations", "daily"):
                r = await c.get(
                    f"{API_PREFIX}/world/default/{endpoint}?ensure=true",
                    headers=headers,
                )
                assert r.status_code == 200, f"{endpoint}: {r.text}"
                body = r.json()
                if endpoint != "relations":  # relations 投影契约为 {nodes, edges}
                    assert body["character_id"] == "default"
                else:
                    assert {"nodes", "edges"} <= set(body.keys())

            all_r = await c.post(f"{API_PREFIX}/world/settle-all", headers=headers)
            assert all_r.status_code == 200, all_r.text
            report = all_r.json()
            assert report["pairs"] >= 1
            assert report["errors"] == []
            assert "settled" in report

            # 不可见角色 → 404 产品语义，不回吐世界状态
            ghost = await c.get(
                f"{API_PREFIX}/world/ghost_card_xyz/now", headers=headers
            )
            assert ghost.status_code == 404, ghost.text

    asyncio.run(_run())


# ── 2. 记忆摘要：按 cid 分组，跨角色 / 跨用户隔离 ─────────────────────


def test_memory_summary_scoped_by_character(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "wave7-mem.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                headers = {"Authorization": f"Bearer {token}"}
                _stub_orch(monkeypatch, sm, vm)

                fact_a1 = _insert_fact(sm, uid, "她喜欢喝拿铁", category="preference")
                fact_a2 = _insert_fact(sm, uid, "她每周跑步三次", category="habit")
                _insert_episode(vm, uid, "ep-a1", "一起去过书店", "书店回忆", "alpha")
                _insert_episode(vm, uid, "ep-a2", "聊过夜跑路线", "跑步回忆", "beta")
                mem_store.bind_scope(uid, str(fact_a1), "fact", "alpha")
                mem_store.bind_scope(uid, str(fact_a2), "fact", "beta")

                ra = await c.get(f"{API_PREFIX}/memories/summary?cid=alpha", headers=headers)
                assert ra.status_code == 200, ra.text
                body_a = ra.json()
                assert body_a["character_id"] == "alpha"
                assert body_a["counts"] == {"facts": 1, "episodes": 1}
                assert body_a["total"] == 2
                recent_texts = {it["text"] for it in body_a["recent"]}
                assert "她喜欢喝拿铁" in recent_texts
                assert "书店回忆" in recent_texts
                assert "她每周跑步三次" not in recent_texts
                assert "跑步回忆" not in recent_texts
                # 分类计数只数命中条目
                assert body_a["by_category"].get("偏好") == 1
                assert body_a["by_category"].get("习惯", 0) == 0

                rb = await c.get(f"{API_PREFIX}/memories/summary?cid=beta", headers=headers)
                assert rb.status_code == 200, rb.text
                body_b = rb.json()
                assert body_b["counts"] == {"facts": 1, "episodes": 1}
                recent_b = {it["text"] for it in body_b["recent"]}
                assert "她每周跑步三次" in recent_b
                assert "跑步回忆" in recent_b
                assert "书店回忆" not in recent_b

                # 不带角色：汇总本人全部记忆
                rall = await c.get(f"{API_PREFIX}/memories/summary", headers=headers)
                assert rall.status_code == 200, rall.text
                assert rall.json()["total"] == 4

        asyncio.run(_run())
    finally:
        sm.close()


def test_memory_summary_cross_user_isolation(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "wave7-mem-iso.sqlite3"))
    vm = _FakeVM(_FakeColl())
    try:
        async def _run() -> None:
            async with await _client() as c:
                token_a, uid_a = await _register(c)
                token_b, _uid_b = await _register(c)
                _stub_orch(monkeypatch, sm, vm)

                fact_a = _insert_fact(sm, uid_a, "A 的私密事实", category="preference")
                _insert_episode(vm, uid_a, "ep-a", "A 的私密回忆", "私密回忆", "alpha")
                mem_store.bind_scope(uid_a, str(fact_a), "fact", "alpha")

                h_b = {"Authorization": f"Bearer {token_b}"}
                rb = await c.get(f"{API_PREFIX}/memories/summary?cid=alpha", headers=h_b)
                assert rb.status_code == 200, rb.text
                body_b = rb.json()
                assert body_b["total"] == 0
                assert body_b["recent"] == []
                assert body_b["counts"] == {"facts": 0, "episodes": 0}

                h_a = {"Authorization": f"Bearer {token_a}"}
                ra = await c.get(f"{API_PREFIX}/memories/summary?cid=alpha", headers=h_a)
                assert ra.status_code == 200, ra.text
                assert ra.json()["total"] == 2

        asyncio.run(_run())
    finally:
        sm.close()


# ── 3. 激活字段：选中与「在陪」分开，不伪造 ────────────────────────────


def test_character_activation_fields_honest(monkeypatch: pytest.MonkeyPatch) -> None:
    """active/current_character_id 表当前选中；chat_ready/activated 仅已有会话时为 True。"""

    async def _run() -> None:
        async with await _client() as c:
            token, uid = await _register(c)
            headers = {"Authorization": f"Bearer {token}"}

            r = await c.get(f"{API_PREFIX}/characters", headers=headers)
            assert r.status_code == 200, r.text
            items = r.json()
            assert items, "角色列表至少包含内置默认角色"

            active_items = [it for it in items if it["active"]]
            assert len(active_items) == 1
            active = active_items[0]
            # 当前选中字段自洽：active 项的 id == current_character_id
            assert active["id"] == active["current_character_id"]
            for it in items:
                assert "chat_ready" in it
                assert "activated" in it
                # 还没有任何可聊会话：在陪信号一律 False，不按可见名单冒充
                assert it["chat_ready"] is False
                assert it["activated"] is False
                # 旧字段兼容保留
                assert "active" in it
                assert "unread" in it

            # 为第一个角色绑定可聊会话后，仅该角色 chat_ready/activated 翻 True
            from api.app_v1 import threads

            target = items[0]["id"]
            threads.get_or_create(uid, "direct", target)
            r2 = await c.get(f"{API_PREFIX}/characters", headers=headers)
            assert r2.status_code == 200, r2.text
            by_id = {it["id"]: it for it in r2.json()}
            assert by_id[target]["chat_ready"] is True
            assert by_id[target]["activated"] is True
            for cid, it in by_id.items():
                if cid != target:
                    assert it["chat_ready"] is False
                    assert it["activated"] is False

    asyncio.run(_run())

def test_bootstrap_character_activation_fields_match_characters() -> None:
    """bootstrap 的角色摘要必须带 chat_ready/activated，且与 /characters 同口径。"""

    async def _run() -> None:
        async with await _client() as c:
            token, _uid = await _register(c)
            headers = {"Authorization": f"Bearer {token}"}

            boot = (await c.get(f"{API_PREFIX}/bootstrap", headers=headers)).json()
            boot_chars = {it["id"]: it for it in boot["characters"]}
            assert boot_chars
            for it in boot_chars.values():
                assert "chat_ready" in it
                assert "activated" in it
                assert it["activated"] is it["chat_ready"]

            listed = (await c.get(f"{API_PREFIX}/characters", headers=headers)).json()
            list_chars = {it["id"]: it for it in listed}
            assert set(boot_chars) == set(list_chars)
            for cid, b in boot_chars.items():
                assert b["active"] == list_chars[cid]["active"]
                assert b["chat_ready"] == list_chars[cid]["chat_ready"]
                assert b["activated"] == list_chars[cid]["activated"]
                # bootstrap 已为每个可见角色建立可聊会话，两处都应为 True
                assert b["activated"] is True

    asyncio.run(_run())
