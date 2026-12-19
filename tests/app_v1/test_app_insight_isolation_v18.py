"""1.8.1 情绪趋势 / 日记多用户隔离回归（P0 安全）。

覆盖：
- 情绪趋势：A、B 各有 chat_history 情绪行，A 只看到 A 的、B 只看到 B 的，
  他人情绪标签绝不出现在自己的响应里；
- 日记：带 `{uid}:` 归属前缀的条目只给对应 uid；无 owner 的历史遗留条目
  不对任何用户可见；
- 同时走 helper 直调与 HTTP 端点两层校验。

离线：tmp SQLite + 替身编排器，不联网、不连真实 LLM。
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import store_v18_memory as mem_store
from api.app_v1.routes_insight_v18 import _diary_entries, _history_from_chat
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory
from utils.local_time import now_utc_naive


class _FakeDs:
    def __init__(self, summaries: dict[str, str]) -> None:
        self._summaries = summaries

    def get_all_summaries(self) -> dict[str, str]:
        return dict(self._summaries)


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient, tag: str) -> tuple[dict[str, str], int]:
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"{tag}@example.com",
            "username": tag,
            "password": "Passw0rd!123",
            "display_name": tag,
        },
    )
    assert reg.status_code == 200, reg.text
    uid = int(reg.json()["user"]["id"])
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, uid


def _seed_emotion(sm: StructuredMemory, uid: int, tag: str, suffix: str) -> None:
    stamp = now_utc_naive().strftime("%Y-%m-%d %H:%M:%S")
    sid = f"{uid}:app:{suffix}"
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO chat_history(role, content, emotion_tag, "
            "session_id, user_key, created_at) VALUES(?,?,?,?,?,?)",
            (
                "assistant",
                f"reply-{uid}-{suffix}",
                tag,
                sid,
                sid,
                stamp,
            ),
        )


def test_emotion_trend_isolated_between_users(monkeypatch, tmp_path) -> None:
    async def _run() -> None:
        sm = StructuredMemory(str(tmp_path / "emotion-iso.sqlite3"))
        async with await _client() as c:
            h_a, uid_a = await _consented(c, f"em_a_{uuid.uuid4().hex[:8]}")
            h_b, uid_b = await _consented(c, f"em_b_{uuid.uuid4().hex[:8]}")

            _seed_emotion(sm, uid_a, "开心", "aaa1111")
            _seed_emotion(sm, uid_b, "难过", "bbb2222")

            orch = SimpleNamespace(
                components={
                    "memory": SimpleNamespace(structured_memory=sm, ds=_FakeDs({}))
                }
            )
            monkeypatch.setattr("api.deps.deps.orch", orch)

            # helper 直调：各自只能取到本人行
            a_rows = _history_from_chat(uid_a)
            b_rows = _history_from_chat(uid_b)
            assert {r["primary_emotion"] for r in a_rows} == {"开心"}
            assert {r["primary_emotion"] for r in b_rows} == {"难过"}

            # HTTP 端点：A 的响应不含 B 的标签，反之亦然
            ra = await c.get(f"{API_PREFIX}/insights/emotion/trend?days=7", headers=h_a)
            assert ra.status_code == 200, ra.text
            labels_a = {i["label"] for i in ra.json()["items"]}
            assert labels_a == {"开心"}

            rb = await c.get(f"{API_PREFIX}/insights/emotion/trend?days=7", headers=h_b)
            assert rb.status_code == 200, rb.text
            labels_b = {i["label"] for i in rb.json()["items"]}
            assert labels_b == {"难过"}
            assert "开心" not in labels_b

    asyncio.run(_run())


def test_diary_strict_ownership_excludes_others_and_legacy(monkeypatch, tmp_path) -> None:
    async def _run() -> None:
        async with await _client() as c:
            _h_a, uid_a = await _consented(c, f"di_a_{uuid.uuid4().hex[:8]}")
            h_b, uid_b = await _consented(c, f"di_b_{uuid.uuid4().hex[:8]}")

            summaries = {
                # 真实三段式 key：{session_id}|{character_id}|{date}
                f"{uid_a}:app:aaa1111|default|2026-12-18": "A 的日记",
                f"{uid_b}:app:bbb2222|default|2026-12-18": "B 的日记",
                # 旧两段式 key：{owner}:{character}|{date}
                f"{uid_a}:default|2026-12-17": "A 的旧日记",
                # 无 owner 历史遗留条目（admin seed / 旧库裸日期）
                "2026-12-16": "无 owner 遗留日记",
            }
            orch = SimpleNamespace(
                components={
                    "memory": SimpleNamespace(structured_memory=None, ds=_FakeDs(summaries))
                }
            )
            monkeypatch.setattr("api.deps.deps.orch", orch)

            a_entries = _diary_entries(uid_a)
            b_entries = _diary_entries(uid_b)
            a_summaries = [e["summary"] for e in a_entries]
            b_summaries = [e["summary"] for e in b_entries]
            assert sorted(a_summaries) == sorted(["A 的旧日记", "A 的日记"])
            assert b_summaries == ["B 的日记"]
            # 无 owner 条目不出现在任何用户响应里
            assert all("无 owner" not in s for s in a_summaries + b_summaries)

            # HTTP 端点复核：B 看不到 A 的两条
            rb = await c.get(f"{API_PREFIX}/insights/diary?limit=20", headers=h_b)
            assert rb.status_code == 200, rb.text
            body_b = rb.json()
            assert [e["summary"] for e in body_b["items"]] == ["B 的日记"]

    asyncio.run(_run())


def test_achievements_rejects_non_visible_character(monkeypatch) -> None:
    async def _run() -> None:
        async with await _client() as c:
            h, _uid = await _consented(c, f"ach_{uuid.uuid4().hex[:8]}")
            monkeypatch.setattr("api.deps.deps.orch", None)

            # 不在本人可见名单内的角色 → 404，不回吐其成就统计
            resp = await c.get(
                f"{API_PREFIX}/insights/achievements?cid=ghost_card_xyz", headers=h
            )
            assert resp.status_code == 404, resp.text

    asyncio.run(_run())


# ── 记忆列表 scope 关联反查 ──────────────────────────────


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
        digest = hashlib.md5(f"{text}|{meta.get('episode_id', '')}".encode()).hexdigest()[:12]
        return f"ep_{digest}"


def _insert_fact(sm: StructuredMemory, uid: int, fact: str, category: str = "general") -> None:
    ts = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO user_facts(fact, category, confidence, user_key, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (fact, category, 0.8, f"{uid}:app", ts, ts),
        )


def _fact_id(sm: StructuredMemory, uid: int, fact: str) -> str:
    with sm.get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM user_facts WHERE user_key=? AND fact=? AND status='active'",
            (f"{uid}:app", fact),
        ).fetchone()
    return str(row["id"])


def test_memory_list_carries_scope_character_ids(monkeypatch, tmp_path) -> None:
    async def _run() -> None:
        sm = StructuredMemory(str(tmp_path / "mem_scope.sqlite3"))
        vm = _FakeVM(_FakeColl())
        async with await _client() as c:
            h_a, uid_a = await _consented(c, f"mems_a_{uuid.uuid4().hex[:8]}")
            h_b, uid_b = await _consented(c, f"mems_b_{uuid.uuid4().hex[:8]}")
            _insert_fact(sm, uid_a, "A 绑定给默认角色的事实")
            _insert_fact(sm, uid_a, "A 未绑定角色的事实")
            mem = SimpleNamespace(structured_memory=sm, vector_memory=vm)
            orch = SimpleNamespace(components={"memory": mem})
            monkeypatch.setattr("api.deps.deps.orch", orch)

            fact_bound = _fact_id(sm, uid_a, "A 绑定给默认角色的事实")
            bind = await c.post(
                f"{API_PREFIX}/memories/{fact_bound}/scope",
                headers=h_a,
                json={"character_id": "default"},
            )
            assert bind.status_code == 200, bind.text

            ra = await c.get(f"{API_PREFIX}/memories?kind=all", headers=h_a)
            assert ra.status_code == 200, ra.text
            items_a = ra.json()["items"]
            by_text = {it["text"]: it for it in items_a}
            assert by_text["A 绑定给默认角色的事实"]["scope_character_ids"] == ["default"]
            assert by_text["A 未绑定角色的事实"]["scope_character_ids"] == []

            # 跨用户：B 的 scope_map 不含 A 的绑定；B 列表为空，看不到 A 的关联
            assert mem_store.scope_map(uid_b) == {}
            rb = await c.get(f"{API_PREFIX}/memories?kind=all", headers=h_b)
            assert rb.status_code == 200, rb.text
            assert rb.json()["items"] == []

    asyncio.run(_run())
