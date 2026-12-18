"""1.8.0 公告 / 通知中心 BFF 测试（P1-7、P2-3）。

覆盖：
- 公告列表与已读回执落库、已读状态回显、未读计数；
- 通知聚合（系统通知 / 主动消息事件）、未读计数、批量已读；
- 通知偏好（免打扰 / 角标）跨端落库往返；
- 公告不存在 → 404 信封。

外部依赖（主动运行时）取不到时返回空列表；v18 存储重定向到 tmp sqlite。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_notice_v18, store_v18_notice
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import Announcement, _async_session, init_db


@pytest.fixture(autouse=True)
def _isolate_v18_db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGF_APP_V18_DB", str(tmp_path / "v18.sqlite3"))


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_notice_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"notice_{tag}@example.com",
            "username": f"notice_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"notice_{tag}",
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


async def _seed_announcement(title: str = "测试公告") -> int:
    async with _async_session() as session:
        # 清理前序用例残留的同名公告，保证用例间数据隔离
        await session.execute(
            Announcement.__table__.delete().where(Announcement.title == title)
        )
        row = Announcement(
            type="banner",
            title=title,
            content_md="公告正文",
            enabled=True,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return int(row.id)


def test_notices_list_and_read_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            ann_id = await _seed_announcement()

            resp = await c.get(f"{API_PREFIX}/notices", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            items = body["items"]
            assert len(items) == 1
            assert items[0]["id"] == ann_id
            assert items[0]["read"] is False
            assert body["unread_count"] == 1

            read = await c.post(f"{API_PREFIX}/notices/{ann_id}/read", headers=headers)
            assert read.status_code == 200, read.text
            assert read.json()["status"] == "ok"

            resp2 = await c.get(f"{API_PREFIX}/notices", headers=headers)
            items2 = resp2.json()["items"]
            assert items2[0]["read"] is True
            assert resp2.json()["unread_count"] == 0

            async with _async_session() as session:
                row = await session.get(Announcement, ann_id)
                if row is not None:
                    await session.delete(row)
                    await session.commit()

    asyncio.run(_run())


def test_notifications_aggregate_unread_and_batch_read() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            store_v18_notice.upsert_notification(
                uid, "system:1", "system", "系统通知", "欢迎使用"
            )
            store_v18_notice.upsert_notification(
                uid, "proactive:1", "proactive", "她主动找你", "在干嘛"
            )

            resp = await c.get(f"{API_PREFIX}/notifications", headers=headers)
            assert resp.status_code == 200, resp.text
            items = resp.json()["items"]
            by_id = {x["id"]: x for x in items}
            assert {"system:1", "proactive:1"} <= set(by_id)
            for nid in ("system:1", "proactive:1"):
                assert by_id[nid]["read"] is False
                assert {"id", "kind", "title", "body", "ref_id", "created_at", "read"} <= set(by_id[nid])

            unread = await c.get(f"{API_PREFIX}/notifications/unread", headers=headers)
            assert unread.status_code == 200, unread.text
            ubody = unread.json()
            assert ubody["by_kind"]["system"] == 1
            assert ubody["by_kind"]["proactive"] == 1
            assert ubody["total"] >= 2

            marked = await c.post(
                f"{API_PREFIX}/notifications/read",
                headers=headers,
                json={"ids": ["system:1", "proactive:1"]},
            )
            assert marked.status_code == 200, marked.text
            assert marked.json()["marked"] == 2

            unread2 = await c.get(f"{API_PREFIX}/notifications/unread", headers=headers)
            body2 = unread2.json()
            assert body2["by_kind"].get("system", 0) == 0
            assert body2["by_kind"].get("proactive", 0) == 0

    asyncio.run(_run())


def test_notification_prefs_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)

            resp = await c.get(f"{API_PREFIX}/notifications/prefs", headers=headers)
            assert resp.status_code == 200, resp.text
            prefs = resp.json()["prefs"]
            assert prefs["dnd_enabled"] is False
            assert prefs["badge_enabled"] is True

            put = await c.put(
                f"{API_PREFIX}/notifications/prefs",
                headers=headers,
                json={
                    "dnd_enabled": True,
                    "dnd_start": "23:00",
                    "dnd_end": "07:30",
                    "badge_enabled": False,
                },
            )
            assert put.status_code == 200, put.text
            saved = put.json()["prefs"]
            assert saved["dnd_enabled"] is True
            assert saved["dnd_start"] == "23:00"
            assert saved["dnd_end"] == "07:30"
            assert saved["badge_enabled"] is False

            get2 = await c.get(f"{API_PREFIX}/notifications/prefs", headers=headers)
            assert get2.json()["prefs"] == saved

    asyncio.run(_run())


def test_notice_read_missing_returns_404() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.post(f"{API_PREFIX}/notices/999999/read", headers=headers)
            assert resp.status_code == 404, resp.text
            assert resp.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())
