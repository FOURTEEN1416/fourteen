"""1.8.0 多端同步 BFF 测试（P1-11）。

覆盖：
- 会话偏好写入 / 读取；
- LWW 合并：新时间戳写覆盖旧值，未传字段保留；陈旧写（ts ≤ 服务端 ts）原样保留；
- 跨用户隔离：A 的偏好不进 B 的拉齐结果；
- 会话偏好删除；
- 头像覆盖写入 / 读取 / 跨用户隔离。
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_account_v18, routes_sync_v18
from api.database import init_db


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_account_v18.router, prefix=API_PREFIX)
    app.include_router(routes_sync_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(c: httpx.AsyncClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    r = await c.post(
        f"{API_PREFIX}/account/register",
        json={
            "login": f"sync_{tag}@example.com",
            "username": f"sync_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"sync_{tag}",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_thread_prefs_write_read_and_lww_merge() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            # 首写：置顶 + 草稿
            put1 = await c.put(
                f"{API_PREFIX}/sync/threads/t1",
                headers=headers,
                json={"pinned": True, "muted": False, "draft": "草稿一", "updated_at": 1000},
            )
            assert put1.status_code == 200, put1.text
            t1 = put1.json()["thread"]
            assert t1["thread_id"] == "t1"
            assert t1["pinned"] is True
            assert t1["muted"] is False
            assert t1["draft"] == "草稿一"
            assert t1["alert"] is True
            assert t1["background"] == ""
            assert t1["updated_at"] == 1000
            assert t1["version"] == 1
            assert t1["deleted"] is False
            assert t1["stale"] is False

            # 拉齐读到同一条
            listed = await c.get(f"{API_PREFIX}/sync/threads", headers=headers)
            assert listed.status_code == 200, listed.text
            threads = listed.json()["threads"]
            assert len(threads) == 1
            assert threads[0]["draft"] == "草稿一"

            # 新时间戳只改草稿：置顶保留，草稿更新
            put2 = await c.put(
                f"{API_PREFIX}/sync/threads/t1",
                headers=headers,
                json={"draft": "草稿二", "updated_at": 2000},
            )
            t2 = put2.json()["thread"]
            assert t2["pinned"] is True
            assert t2["draft"] == "草稿二"
            assert t2["updated_at"] == 2000

            # 陈旧写（ts 1500 ≤ 服务端 2000）：服务端值原样保留
            put3 = await c.put(
                f"{API_PREFIX}/sync/threads/t1",
                headers=headers,
                json={"pinned": False, "updated_at": 1500},
            )
            t3 = put3.json()["thread"]
            assert t3["pinned"] is True
            assert t3["draft"] == "草稿二"
            assert t3["updated_at"] == 2000

    asyncio.run(_run())


def test_thread_prefs_alert_and_background_roundtrip() -> None:
    """提醒 / 聊天背景：新建行默认提醒开、背景空；写入后回读一致，未传字段保留。"""

    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            first = await c.put(
                f"{API_PREFIX}/sync/threads/chat:default",
                headers=headers,
                json={"alert": False, "background": "warm", "updated_at": 1000},
            )
            assert first.status_code == 200, first.text
            t = first.json()["thread"]
            assert t["alert"] is False
            assert t["background"] == "warm"
            # 未传 pinned / muted / draft：默认关闭与空草稿
            assert t["pinned"] is False and t["muted"] is False and t["draft"] == ""

            # 只改置顶：提醒与背景保留
            second = await c.put(
                f"{API_PREFIX}/sync/threads/chat:default",
                headers=headers,
                json={"pinned": True, "updated_at": 2000},
            )
            t2 = second.json()["thread"]
            assert t2["pinned"] is True
            assert t2["alert"] is False
            assert t2["background"] == "warm"

            # 恢复默认背景（空串）与提醒开
            third = await c.put(
                f"{API_PREFIX}/sync/threads/chat:default",
                headers=headers,
                json={"alert": True, "background": "", "updated_at": 3000},
            )
            t3 = third.json()["thread"]
            assert t3["alert"] is True
            assert t3["background"] == ""

    asyncio.run(_run())


def test_thread_prefs_isolated_by_user_and_delete() -> None:
    async def _run() -> None:
        async with await _client() as c:
            a = await _register(c)
            b = await _register(c)
            ha, hb = _auth(a["access_token"]), _auth(b["access_token"])

            await c.put(
                f"{API_PREFIX}/sync/threads/thread-a",
                headers=ha,
                json={"pinned": True, "draft": "A 的草稿", "updated_at": 1000},
            )
            await c.put(
                f"{API_PREFIX}/sync/threads/thread-b",
                headers=hb,
                json={"muted": True, "draft": "B 的草稿", "updated_at": 1000},
            )

            list_a = await c.get(f"{API_PREFIX}/sync/threads", headers=ha)
            ids_a = {t["thread_id"] for t in list_a.json()["threads"]}
            assert ids_a == {"thread-a"}

            list_b = await c.get(f"{API_PREFIX}/sync/threads", headers=hb)
            ids_b = {t["thread_id"] for t in list_b.json()["threads"]}
            assert ids_b == {"thread-b"}

            # A 删除自己的线程偏好，不影响 B
            deleted = await c.delete(
                f"{API_PREFIX}/sync/threads/thread-a", headers=ha
            )
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["deleted"] is True
            list_a2 = await c.get(f"{API_PREFIX}/sync/threads", headers=ha)
            assert list_a2.json()["threads"] == []
            list_b2 = await c.get(f"{API_PREFIX}/sync/threads", headers=hb)
            assert len(list_b2.json()["threads"]) == 1

    asyncio.run(_run())


def test_avatar_override_put_get_and_isolation() -> None:
    async def _run() -> None:
        async with await _client() as c:
            a = await _register(c)
            b = await _register(c)
            ha, hb = _auth(a["access_token"]), _auth(b["access_token"])

            put = await c.put(
                f"{API_PREFIX}/sync/avatars",
                headers=ha,
                json={"character_id": "default", "media_id": "media-avatar-1"},
            )
            assert put.status_code == 200, put.text
            av = put.json()["avatars"]
            assert len(av) == 1
            assert av[0]["character_id"] == "default"
            assert av[0]["media_id"] == "media-avatar-1"
            assert av[0]["version"] == 1
            assert av[0]["deleted"] is False

            list_a = await c.get(f"{API_PREFIX}/sync/avatars", headers=ha)
            items_a = list_a.json()["avatars"]
            assert len(items_a) == 1
            assert items_a[0]["media_id"] == "media-avatar-1"

            # B 看不到 A 的头像覆盖
            list_b = await c.get(f"{API_PREFIX}/sync/avatars", headers=hb)
            assert list_b.json()["avatars"] == []

    asyncio.run(_run())
