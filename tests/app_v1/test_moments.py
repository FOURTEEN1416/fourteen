"""朋友圈域契约测试（GET /moments、POST /moments/{id}/like，DTO §2.2）。

覆盖：
- 首次查看幂等播种 6 条日常动态，字段齐全、image_key 取值合法、likes 稳定；
- 重复 GET 不重复播种；
- 点赞 / 取消点赞回写最新计数与 liked 状态；
- 点赞不存在的动态 → 404 信封；
- before_ts 分页只取更早的动态。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_moments
from api.database import init_db

ALLOWED_IMAGE_KEYS = {"life-tomato", "life-desk", "life-dusk", None}
_MOMENT_KEYS = {
    "id", "character_id", "text", "image_key", "image_url", "ts", "likes", "liked",
    "place", "mood",
    # 契约扩展（P0-4）：作者类型 + 评论数
    "author_kind", "comment_count",
    # 2026-12-15 微信朋友圈化：评论内联 + 点赞名单
    "comments", "likers",
}


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_moments.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _auth(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"mom_{tag}@example.com",
            "username": f"mom_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mom_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def test_moments_seed_six_and_idempotent() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _auth(c)

            first = await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)
            assert first.status_code == 200, first.text
            items = first.json()["items"]
            assert len(items) == 6

            for m in items:
                assert set(m.keys()) == _MOMENT_KEYS
                assert m["character_id"] == "default"
                assert isinstance(m["text"], str) and m["text"].strip()
                assert m["image_key"] in ALLOWED_IMAGE_KEYS
                if m["image_key"]:
                    assert m["image_url"].endswith(
                        f"/static/characters/shisi/{m['image_key']}.jpg"
                    )
                    assert m["image_url"].startswith("http://test/")
                else:
                    assert m["image_url"] is None
                assert 0 <= m["likes"] <= 5
                assert m["liked"] is False
                assert isinstance(m["ts"], int) and m["ts"] > 0

            # 重复 GET：幂等，不重复播种
            second = await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)
            assert second.status_code == 200, second.text
            assert len(second.json()["items"]) == 6
            first_ids = [m["id"] for m in items]
            second_ids = [m["id"] for m in second.json()["items"]]
            assert sorted(first_ids) == sorted(second_ids)

    asyncio.run(_run())


def test_moments_like_toggle_and_404() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _auth(c)
            items = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            target = items[0]
            likes0 = target["likes"]

            on = await c.post(
                f"{API_PREFIX}/moments/{target['id']}/like",
                headers=headers,
                json={"on": True},
            )
            assert on.status_code == 200, on.text
            body = on.json()
            assert body == {"moment_id": target["id"], "likes": likes0 + 1, "liked": True}

            # 重复点赞不重复计数
            on_again = await c.post(
                f"{API_PREFIX}/moments/{target['id']}/like",
                headers=headers,
                json={"on": True},
            )
            assert on_again.status_code == 200, on_again.text
            assert on_again.json()["likes"] == likes0 + 1

            off = await c.post(
                f"{API_PREFIX}/moments/{target['id']}/like",
                headers=headers,
                json={"on": False},
            )
            assert off.status_code == 200, off.text
            assert off.json() == {"moment_id": target["id"], "likes": likes0, "liked": False}

            # 不存在的动态 → 404 信封
            missing = await c.post(
                f"{API_PREFIX}/moments/seed_not_exist/like",
                headers=headers,
                json={"on": True},
            )
            assert missing.status_code == 404, missing.text
            assert missing.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())


def test_static_assets_and_image_urls_reachable() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _auth(c)

            # 静态目录直接可达：头像 200 且 content-type 为 image/jpeg。
            avatar = await c.get("/static/characters/shisi/avatar.jpg")
            assert avatar.status_code == 200, avatar.text
            assert avatar.headers["content-type"].split(";")[0] == "image/jpeg"

            items = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            for m in items:
                if not m["image_url"]:
                    continue
                resp = await c.get(m["image_url"])
                assert resp.status_code == 200, f"{m['image_url']} -> {resp.status_code}"
                assert resp.headers["content-type"].split(";")[0] == "image/jpeg"

    asyncio.run(_run())


def test_moments_before_ts_pagination() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _auth(c)
            items = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            newest = max(items, key=lambda m: m["ts"])

            page = await c.get(
                f"{API_PREFIX}/moments?cid=default&before_ts={newest['ts']}",
                headers=headers,
            )
            assert page.status_code == 200, page.text
            rest = page.json()["items"]
            assert len(rest) == 5
            assert all(m["id"] != newest["id"] for m in rest)
            assert all(m["ts"] < newest["ts"] for m in rest)

    asyncio.run(_run())


def test_moments_carry_inline_comments_and_likers() -> None:
    """微信朋友圈化：动态列表内联评论，并按点赞数给出点赞人名单（自己排第一）。"""

    async def _run() -> None:
        async with await _client() as c:
            headers = await _auth(c)
            from api.consent import CURRENT_AGREEMENT_VERSION

            consent = await c.post(
                f"{API_PREFIX}/me/consent",
                headers=headers,
                json={"agreement_version": CURRENT_AGREEMENT_VERSION},
            )
            assert consent.status_code == 200, consent.text
            items = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            first = items[0]
            assert first["comments"] == []
            assert len(first["likers"]) == first["likes"]
            assert all(isinstance(n, str) and n.strip() for n in first["likers"])

            on = await c.post(
                f"{API_PREFIX}/moments/{first['id']}/like", headers=headers, json={"on": True}
            )
            assert on.status_code == 200, on.text
            liked_items = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            hit = next(m for m in liked_items if m["id"] == first["id"])
            assert hit["liked"] is True
            assert len(hit["likers"]) == hit["likes"] == first["likes"] + 1
            assert hit["likers"][0].startswith("mom_")

            posted = await c.post(
                f"{API_PREFIX}/moments/{first['id']}/comments",
                headers=headers,
                json={"text": "好看"},
            )
            assert posted.status_code == 200, posted.text
            assert posted.json()["author_name"].startswith("mom_")
            after = (await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)).json()["items"]
            hit2 = next(m for m in after if m["id"] == first["id"])
            assert hit2["comment_count"] == 1
            assert [x["text"] for x in hit2["comments"]] == ["好看"]

    asyncio.run(_run())
