"""关系域契约测试（GET /relationship/{cid}，DTO §2.2）。

覆盖：
- 无聊天记录时全 0 + 「初识」，不 500；
- 双向消息按 owner 过滤统计，他人会话不计入；
- 首次对话时刻、在一起天数与阶段阈值（初识/熟悉/亲近/离不开）。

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
from api.app_v1 import API_PREFIX, routes_relationship
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

BEIJING = timezone(timedelta(hours=8))


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_relationship.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[str, int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"rel_{tag}@example.com",
            "username": f"rel_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"rel_{tag}",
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


def _insert_chat(
    sm: StructuredMemory,
    *,
    uid: int,
    cid: str,
    age_days: int,
    role: str = "user",
    content: str = "在吗",
) -> None:
    ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
            "VALUES(?,?,?,?,?)",
            (role, content, f"{uid}:app", cid, ts),
        )


def test_relationship_fresh_degrades_to_zero() -> None:
    async def _run() -> None:
        async with await _client() as c:
            token, _uid = await _register(c)
            r = await c.get(
                f"{API_PREFIX}/relationship/default",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert set(body.keys()) == {
                "character_id",
                "days_together",
                "message_count",
                "first_chat_at",
                "stage",
                "description",
                "tags",
            }
            assert body["days_together"] == 0
            assert body["message_count"] == 0
            assert body["first_chat_at"] is None
            assert body["stage"] == "初识"
            assert body["description"] == ""
            assert body["tags"] == []

    asyncio.run(_run())


def test_relationship_counts_owned_both_roles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "rel.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                # 自己的双向消息：4 条 user + 1 条 assistant，20 天前
                for _ in range(4):
                    _insert_chat(sm, uid=uid, cid="default", age_days=20)
                _insert_chat(
                    sm, uid=uid, cid="default", age_days=20,
                    role="assistant", content="嗯。",
                )
                # 他人会话：不得计入
                _insert_chat(sm, uid=99999, cid="default", age_days=20)
                _stub_orch(monkeypatch, sm)

                r = await c.get(
                    f"{API_PREFIX}/relationship/default",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                body = r.json()
                assert body["message_count"] == 5
                assert body["days_together"] == 21
                assert body["first_chat_at"] is not None
                assert body["stage"] == "熟悉"

        asyncio.run(_run())
    finally:
        sm.close()


@pytest.mark.parametrize(
    "age_days,expected_stage",
    [(1, "初识"), (6, "熟悉"), (29, "亲近"), (89, "离不开")],
)
def test_relationship_stage_thresholds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, age_days: int, expected_stage: str
) -> None:
    sm = StructuredMemory(str(tmp_path / f"rel_{age_days}.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                token, uid = await _register(c)
                _insert_chat(sm, uid=uid, cid="default", age_days=age_days)
                _insert_chat(sm, uid=uid, cid="default", age_days=age_days)
                _stub_orch(monkeypatch, sm)

                r = await c.get(
                    f"{API_PREFIX}/relationship/default",
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert r.status_code == 200, r.text
                assert r.json()["stage"] == expected_stage

        asyncio.run(_run())
    finally:
        sm.close()
