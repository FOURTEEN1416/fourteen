"""世界书 / 关系网编辑 BFF（1.8.0，P1-3）契约测试。

覆盖：关系描述/标签读写回读；世界书条目 CRUD 与 keys 过滤；跨用户隔离；
不可见角色 404。写库落临时 sqlite（conftest 隔离），不连真实 LLM。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_relationship, routes_world
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import init_db

CID = "default"


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_world.router, prefix=API_PREFIX)
    app.include_router(routes_relationship.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"we_{tag}@example.com",
            "username": f"we_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"we_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(body["user"]["id"])


# ── 关系描述 / 标签 ─────────────────────────────────────────────────────


def test_relationship_description_tags_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)

            put = await c.put(
                f"{API_PREFIX}/relationship/{CID}",
                headers=headers,
                json={"description": "青梅竹马，住隔壁单元", "tags": ["邻居", "童年"]},
            )
            assert put.status_code == 200, put.text
            body = put.json()
            assert body["description"] == "青梅竹马，住隔壁单元"
            assert body["tags"] == ["邻居", "童年"]

            got = await c.get(f"{API_PREFIX}/relationship/{CID}", headers=headers)
            assert got.status_code == 200, got.text
            fetched = got.json()
            assert fetched["description"] == "青梅竹马，住隔壁单元"
            assert fetched["tags"] == ["邻居", "童年"]

            # 局部更新：只改标签，描述保留
            put2 = await c.put(
                f"{API_PREFIX}/relationship/{CID}",
                headers=headers,
                json={"tags": ["挚友"]},
            )
            assert put2.status_code == 200, put2.text
            assert put2.json()["tags"] == ["挚友"]
            assert put2.json()["description"] == "青梅竹马，住隔壁单元"

    asyncio.run(_run())


def test_relationship_cross_user_isolation() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers_a, _a = await _register(c)
            headers_b, _b = await _register(c)

            await c.put(
                f"{API_PREFIX}/relationship/{CID}",
                headers=headers_a,
                json={"description": "只有 A 知道的关系", "tags": ["秘密"]},
            )
            got_b = await c.get(f"{API_PREFIX}/relationship/{CID}", headers=headers_b)
            assert got_b.status_code == 200, got_b.text
            assert got_b.json()["description"] == ""
            assert got_b.json()["tags"] == []

    asyncio.run(_run())


# ── 世界书条目 ──────────────────────────────────────────────────────────


def test_bible_crud_and_key_filter() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)

            e1 = (await c.post(
                f"{API_PREFIX}/world/{CID}/bible/entries",
                headers=headers,
                json={"title": "星轨学院", "content": "海边的天文学院", "keys": ["学院", "海边"],
                      "enabled": True, "priority": 10},
            )).json()
            e2 = (await c.post(
                f"{API_PREFIX}/world/{CID}/bible/entries",
                headers=headers,
                json={"title": "巷口奶茶店", "content": "放学常去", "keys": ["奶茶"],
                      "enabled": True, "priority": 5},
            )).json()
            assert e1["id"].startswith("wb_")
            assert e1["keys"] == ["学院", "海边"]
            assert e1["enabled"] is True
            assert e1["priority"] == 10
            assert e1["created_at"] > 0

            all_entries = await c.get(f"{API_PREFIX}/world/{CID}/bible/entries", headers=headers)
            assert all_entries.status_code == 200, all_entries.text
            entries = all_entries.json()["entries"]
            assert {e["id"] for e in entries} == {e1["id"], e2["id"]}
            # priority 高的在前
            assert entries[0]["id"] == e1["id"]

            # keys 过滤：命中「海边」只剩 e1
            f1 = await c.get(
                f"{API_PREFIX}/world/{CID}/bible/entries", headers=headers, params={"key": "海边"}
            )
            assert f1.status_code == 200, f1.text
            f1_ids = [e["id"] for e in f1.json()["entries"]]
            assert f1_ids == [e1["id"]]

            f2 = await c.get(
                f"{API_PREFIX}/world/{CID}/bible/entries", headers=headers, params={"key": "奶茶"}
            )
            assert [e["id"] for e in f2.json()["entries"]] == [e2["id"]]

            # 更新条目
            upd = await c.put(
                f"{API_PREFIX}/world/{CID}/bible/entries/{e1['id']}",
                headers=headers,
                json={"title": "星轨大学", "content": "改后正文", "keys": ["学院", "日落"],
                      "enabled": False, "priority": 20},
            )
            assert upd.status_code == 200, upd.text
            after = upd.json()
            assert after["title"] == "星轨大学"
            assert after["content"] == "改后正文"
            assert after["keys"] == ["学院", "日落"]
            assert after["enabled"] is False
            assert after["priority"] == 20

            # 删除 e2
            deleted = await c.delete(
                f"{API_PREFIX}/world/{CID}/bible/entries/{e2['id']}", headers=headers
            )
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["deleted"] is True
            assert deleted.json()["id"] == e2["id"]

            remaining = await c.get(f"{API_PREFIX}/world/{CID}/bible/entries", headers=headers)
            remain_ids = [e["id"] for e in remaining.json()["entries"]]
            assert remain_ids == [e1["id"]]

    asyncio.run(_run())


def test_bible_cross_user_isolation() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers_a, _a = await _register(c)
            headers_b, _b = await _register(c)

            await c.post(
                f"{API_PREFIX}/world/{CID}/bible/entries",
                headers=headers_a,
                json={"title": "A 的设定", "content": "只有 A 可见", "keys": ["专属"]},
            )
            got_b = await c.get(f"{API_PREFIX}/world/{CID}/bible/entries", headers=headers_b)
            assert got_b.status_code == 200, got_b.text
            assert got_b.json()["entries"] == []

    asyncio.run(_run())


def test_bible_unknown_character_returns_404() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            r = await c.get(
                f"{API_PREFIX}/world/nobody-character-xyz/bible/entries", headers=headers
            )
            assert r.status_code == 404, r.text
            assert r.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())
