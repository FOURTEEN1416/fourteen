"""1.8.0 心理 / 情绪 / 成就 / 日记 BFF 测试（P1-8）。

覆盖：
- 情绪趋势序列结构（date / score / label）；
- 心理快照 proxy persona_extractor 真实服务字段；不可用时 unavailable；
- 成就列表（解锁状态 / 进度 / 目标 / 解锁时间）；
- 日记分页与详情；不存在 → 404。

编排器与记忆管线用替身；不联网、不连真实 LLM。
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_insight_v18
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import init_db


class _FakeEmotion:
    def __init__(self, history: list[dict]) -> None:
        self._history = history

    def get_history(self) -> list[dict]:
        return list(self._history)


class _FakeDs:
    def __init__(self, summaries: dict[str, str]) -> None:
        self._summaries = summaries

    def get_all_summaries(self) -> dict[str, str]:
        return dict(self._summaries)


class _FakeMem:
    def __init__(self, ds: _FakeDs) -> None:
        self.structured_memory = None
        self.ds = ds


class _FakePeBank:
    def __init__(self, scopes: list[str]) -> None:
        self._scopes = scopes

    def list_persona_scopes(self) -> list[str]:
        return list(self._scopes)


class _FakePe:
    def __init__(self, scopes: list[str]) -> None:
        self.bank = _FakePeBank(scopes)

    def profile_summary(self, scope: str, scope_count: int) -> dict:
        return {
            "scope": scope,
            "scope_count": scope_count,
            "status": "stable",
            "ocean": {"O": 0.6, "C": 0.5},
        }


class _FakeOrch:
    def __init__(self, emotion: _FakeEmotion, mem: _FakeMem, pe: _FakePe | None) -> None:
        self._emotion = emotion
        self.components: dict[str, object] = {"memory": mem}
        if pe is not None:
            self.components["persona_extractor"] = pe


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_insight_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"insight_{tag}@example.com",
            "username": f"insight_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"insight_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(reg.json()["user"]["id"])


def test_emotion_trend_structure(monkeypatch, tmp_path) -> None:
    async def _run() -> None:
        from shisi.memory.legacy.structured_memory import StructuredMemory
        from utils.local_time import now_utc_naive

        sm = StructuredMemory(str(tmp_path / "emotion.sqlite3"))
        async with await _client() as c:
            headers, uid = await _register(c)
            stamp = now_utc_naive().strftime("%Y-%m-%d %H:%M:%S")
            with sm.get_connection() as conn:
                for i, tag in enumerate(("开心", "开心")):
                    conn.execute(
                        "INSERT INTO chat_history(role, content, emotion_tag, "
                        "session_id, user_key, created_at) VALUES(?,?,?,?,?,?)",
                        (
                            "assistant",
                            f"reply-{i}",
                            tag,
                            f"{uid}:app:ses{i}",
                            f"{uid}:app:ses{i}",
                            stamp,
                        ),
                    )
            orch = SimpleNamespace(
                components={
                    "memory": SimpleNamespace(structured_memory=sm, ds=_FakeDs({}))
                }
            )
            monkeypatch.setattr("api.deps.deps.orch", orch)
            resp = await c.get(f"{API_PREFIX}/insights/emotion/trend?days=7", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["days"] == 7
            items = body["items"]
            assert len(items) >= 1
            for item in items:
                assert {"date", "score", "label"} <= set(item)
                assert isinstance(item["score"], float)
                assert 0.0 <= item["score"] <= 1.0
                assert item["label"]

    asyncio.run(_run())


def test_psych_snapshot_proxy(monkeypatch) -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            pe = _FakePe([f"{uid}:app:s1"])
            orch = _FakeOrch(_FakeEmotion([]), _FakeMem(_FakeDs({})), pe)
            monkeypatch.setattr("api.deps.deps.orch", orch)
            monkeypatch.setattr(
                "api.routers.personality_routes.scope_owner_uid", lambda scope: uid
            )

            resp = await c.get(f"{API_PREFIX}/insights/psych/snapshot", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["scope"] == f"{uid}:app:s1"
            assert body["status"] == "stable"
            assert body["ocean"] == {"O": 0.6, "C": 0.5}

    asyncio.run(_run())


def test_psych_snapshot_unavailable(monkeypatch) -> None:
    async def _run() -> None:
        monkeypatch.setattr("api.deps.deps.orch", None)
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/insights/psych/snapshot", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["status"] == "unavailable"
            assert body["snapshots"] == 0

    asyncio.run(_run())


def test_achievements_list(monkeypatch) -> None:
    async def _run() -> None:
        monkeypatch.setattr("api.deps.deps.orch", None)
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/insights/achievements", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            items = body["items"]
            assert body["total"] == len(items)
            assert body["unlocked_count"] == sum(1 for i in items if i["unlocked"])
            for item in items:
                assert {"achievement_id", "name", "description", "category", "target",
                        "progress", "unlocked", "unlocked_at"} <= set(item)

    asyncio.run(_run())


def test_diary_list_and_detail(monkeypatch) -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            summaries = {
                f"{uid}:default|2026-12-18": "今天聊了很多",
                f"{uid}:default|2026-12-17": "昨天的回顾",
            }
            orch = _FakeOrch(_FakeEmotion([]), _FakeMem(_FakeDs(summaries)), None)
            monkeypatch.setattr("api.deps.deps.orch", orch)
            # 补丁在客户端构建后生效

            resp = await c.get(f"{API_PREFIX}/insights/diary?limit=20", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            items = body["items"]
            assert len(items) == 2
            assert items[0]["date"] == "2026-12-18"
            assert items[0]["character_id"] == "default"

            detail = await c.get(
                f"{API_PREFIX}/insights/diary/{items[0]['id']}", headers=headers
            )
            assert detail.status_code == 200, detail.text
            assert detail.json()["item"]["summary"] == "今天聊了很多"

    asyncio.run(_run())


def test_diary_detail_missing_returns_404(monkeypatch) -> None:
    async def _run() -> None:
        async with await _client() as c:
            orch = _FakeOrch(_FakeEmotion([]), _FakeMem(_FakeDs({})), None)
            monkeypatch.setattr("api.deps.deps.orch", orch)
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/insights/diary/nope-id", headers=headers)
            assert resp.status_code == 404, resp.text

    asyncio.run(_run())
