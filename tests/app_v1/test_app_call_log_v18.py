"""1.8.0 通话记录 BFF（P0-5）：结束即落库 / 列表分页 / 详情 / 删除 / 重拨 / 隔离。

口径：HTTP 全链真实落库——
* 开始通话写记录，结束按真实时间戳算时长（时长 > 0）；语音与视频都覆盖；
* 列表 keyset 分页；详情字段齐全；删除不影响聊天；重拨返回 character_id/kind/mode；
* 跨用户隔离：他人看不到本账号记录。

离线：替身编排器 / 卡片，不连真实 LLM、不写 data/。
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import deps as app_deps
from api.database import init_db


@pytest.fixture(autouse=True)
def _stub_cards(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
    yield


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient, tag: str) -> dict[str, str]:
    from api.consent import CURRENT_AGREEMENT_VERSION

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
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _start_and_end(
    c: httpx.AsyncClient, h: dict[str, str], mode: str, sleep_sec: float = 0.05
) -> str:
    start = await c.post(
        f"{API_PREFIX}/calls",
        headers=h,
        json={"character_id": "default", "mode": mode},
    )
    assert start.status_code == 200, start.text
    call_id = start.json()["call_id"]
    await asyncio.sleep(sleep_sec)
    ended = await c.post(f"{API_PREFIX}/calls/{call_id}/end", headers=h)
    assert ended.status_code == 200, ended.text
    return call_id


# ── 结束即落库：语音 + 视频，时长真实 > 0 ─────────────────────


def test_call_log_persisted_on_end_voice_and_video() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h = await _consented(c, f"cl_{uuid.uuid4().hex[:8]}")
            await _start_and_end(c, h, "audio")
            await _start_and_end(c, h, "video")

            listing = await c.get(f"{API_PREFIX}/calls?limit=20", headers=h)
            assert listing.status_code == 200, listing.text
            items = listing.json()["items"]
            assert len(items) == 2, items

            by_kind = {it["kind"]: it for it in items}
            assert set(by_kind) == {"voice", "video"}
            for it in items:
                assert it["character_id"] == "default"
                assert it["name"] == "十四"
                assert it["direction"] == "out"
                assert it["result"] == "completed"
                assert it["started_at"] > 0
                assert it["duration_ms"] > 0, it

            video = by_kind["video"]
            detail = await c.get(f"{API_PREFIX}/calls/{video['id']}", headers=h)
            assert detail.status_code == 200, detail.text
            d = detail.json()
            assert d["kind"] == "video"
            assert d["ended_at"] is not None
            assert d["session_id"]

    _run(_main())


# ── 列表分页 ──────────────────────────────────────────────────


def test_call_list_pagination() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h = await _consented(c, f"cp_{uuid.uuid4().hex[:8]}")
            await _start_and_end(c, h, "audio")
            await _start_and_end(c, h, "video")

            page1 = await c.get(f"{API_PREFIX}/calls?limit=1", headers=h)
            assert page1.status_code == 200, page1.text
            p1 = page1.json()
            assert len(p1["items"]) == 1
            assert p1["next_cursor"]

            page2 = await c.get(
                f"{API_PREFIX}/calls?limit=1&cursor={p1['next_cursor']}", headers=h
            )
            assert page2.status_code == 200, page2.text
            p2 = page2.json()
            assert len(p2["items"]) == 1
            assert p2["next_cursor"] is None
            page_ids = {p1["items"][0]["id"], p2["items"][0]["id"]}
            assert len(page_ids) == 2

    _run(_main())


# ── 删除 + 重拨 ────────────────────────────────────────────────


def test_delete_call_log_and_redial() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h = await _consented(c, f"cd_{uuid.uuid4().hex[:8]}")
            await _start_and_end(c, h, "video")
            listing = await c.get(f"{API_PREFIX}/calls?limit=20", headers=h)
            target = listing.json()["items"][0]

            redial = await c.post(f"{API_PREFIX}/calls/{target['id']}/redial", headers=h)
            assert redial.status_code == 200, redial.text
            rd = redial.json()
            assert rd["character_id"] == "default"
            assert rd["kind"] == "video"
            assert rd["mode"] == "video"

            deleted = await c.delete(f"{API_PREFIX}/calls/{target['id']}", headers=h)
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["deleted"] is True

            gone = await c.get(f"{API_PREFIX}/calls/{target['id']}", headers=h)
            assert gone.status_code == 404, gone.text
            listing2 = await c.get(f"{API_PREFIX}/calls?limit=20", headers=h)
            assert listing2.json()["items"] == []

    _run(_main())


# ── 跨用户隔离 ────────────────────────────────────────────────


def test_call_log_cross_user_isolation() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h = await _consented(c, f"ci_{uuid.uuid4().hex[:8]}")
            await _start_and_end(c, h, "audio")
            mine = await c.get(f"{API_PREFIX}/calls?limit=20", headers=h)
            target = mine.json()["items"][0]

            other = await _consented(c, f"co_{uuid.uuid4().hex[:8]}")
            other_list = await c.get(f"{API_PREFIX}/calls?limit=20", headers=other)
            assert other_list.status_code == 200, other_list.text
            assert other_list.json()["items"] == []

            other_detail = await c.get(
                f"{API_PREFIX}/calls/{target['id']}", headers=other
            )
            assert other_detail.status_code == 404, other_detail.text
            other_delete = await c.delete(
                f"{API_PREFIX}/calls/{target['id']}", headers=other
            )
            assert other_delete.status_code == 404, other_delete.text

    _run(_main())
