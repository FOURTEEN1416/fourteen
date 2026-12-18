"""记忆域契约测试（GET /memories，DTO §2.2）。

覆盖：
- 无事实记忆时返回空 items，不 500；
- category 归一到 偏好/习惯/关系/经历/约定，无法判断归「经历」；
- 按 created_at 倒序、limit 上限、按 owner 过滤（他人事实不计入）。

编排器由测试内桩注入，结构化记忆落到临时 sqlite，不碰 data/ 真实库。
"""

from __future__ import annotations

import asyncio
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
            "email": f"mem_{tag}@example.com",
            "username": f"mem_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mem_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    return body["access_token"], int(body["user"]["id"])


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    class _Memory:
        structured_memory = sm

    class _Orch:
        components: dict[str, Any] = {"memory": _Memory()}

    monkeypatch.setattr(core_deps, "orch", _Orch())


def _insert_fact(
    sm: StructuredMemory,
    *,
    uid: int,
    category: str,
    fact: str,
    confidence: float = 0.8,
    age_days: int = 1,
    user_key: str | None = None,
) -> None:
    ts = (datetime.now(UTC) - timedelta(days=age_days)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO user_facts(fact, category, confidence, user_key, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (fact, category, confidence, user_key or f"{uid}:app", ts, ts),
        )


def test_memories_fresh_returns_empty() -> None:
    async def _run() -> None:
        async with await _client() as c:
            token, _uid = await _register(c)
            r = await c.get(
                f"{API_PREFIX}/memories?cid=default",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 200, r.text
            assert r.json() == {
                "items": [],
                "total": 0,
                "counts": {"facts": 0, "episodes": 0},
            }

    asyncio.run(_run())


def test_memories_category_mapping_order_and_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                # 自己的事实：类别覆盖五档；age 越小越新，列表应倒序。
                _insert_fact(sm, uid=uid, category="preference", fact="你不吃香菜", age_days=5, confidence=0.92)
                _insert_fact(sm, uid=uid, category="habit", fact="你习惯晚睡", age_days=4)
                _insert_fact(sm, uid=uid, category="relationship", fact="你把她当很亲的人", age_days=3)
                _insert_fact(sm, uid=uid, category="commitment", fact="说好了周末一起吃饭", age_days=2)
                _insert_fact(sm, uid=uid, category="general", fact="你上个月去过杭州", age_days=1)
                # 无法判断的旧类别 → 经历
                _insert_fact(sm, uid=uid, category="work", fact="你在准备考试", age_days=0)
                # 他人事实：不得计入
                _insert_fact(sm, uid=99999, category="preference", fact="对方爱吃辣", age_days=0)
                _stub_orch(monkeypatch, sm)

                r = await c.get(
                    f"{API_PREFIX}/memories?cid=default",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                items = r.json()["items"]
                assert len(items) == 6

                by_fact = {item["fact"]: item for item in items}
                assert by_fact["你不吃香菜"]["category"] == "偏好"
                assert by_fact["你习惯晚睡"]["category"] == "习惯"
                assert by_fact["你把她当很亲的人"]["category"] == "关系"
                assert by_fact["说好了周末一起吃饭"]["category"] == "约定"
                assert by_fact["你上个月去过杭州"]["category"] == "经历"
                assert by_fact["你在准备考试"]["category"] == "经历"
                assert "对方爱吃辣" not in by_fact

                # 倒序：最新的一条排在最前
                assert items[0]["fact"] == "你在准备考试"
                for item in items:
                    # 契约扩展：保留原有 5 个字段，新增 editable/source（C06/C07）
                    assert {
                        "id", "fact", "category", "created_at", "confidence",
                    } <= set(item.keys())
                    assert isinstance(item["created_at"], int)
                    assert 0.0 <= item["confidence"] <= 1.0

        asyncio.run(_run())
    finally:
        sm.close()


def test_memories_limit_capped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem_limit.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                for i in range(6):
                    _insert_fact(sm, uid=uid, category="general", fact=f"记忆 {i}", age_days=i)
                _stub_orch(monkeypatch, sm)

                r = await c.get(
                    f"{API_PREFIX}/memories?cid=default&limit=3",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                items = r.json()["items"]
                assert len(items) == 3
                # 取最新三条
                assert {item["fact"] for item in items} == {"记忆 0", "记忆 1", "记忆 2"}

        asyncio.run(_run())
    finally:
        sm.close()
