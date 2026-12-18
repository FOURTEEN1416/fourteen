"""1.8.0 群聊管理 BFF（P0-4）：群资料 / 成员 / 改名 / 退群 / @ 解析。

口径：不是「有字段就算通」，而是 HTTP 全链真实落库——
* 群资料与成员列表从 group_runtime 真实房间投影；
* 改名写回权威房间并回读一致；越权用户 404，不泄露存在性；
* 退群后房间在权威存储与本地索引一并移除，再拉群消息 404；
* @ 只保留群内成员，不存在的 id 剔除并在 ack 响应标注；
* 跨用户隔离：他人看不到本账号的群。

离线：假模型 + tmp 库，不连真实 LLM、不写 data/。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.database import init_db

MEMBERS = ["default", "alan", "xiaoman"]


@pytest.fixture(autouse=True)
def _fix_seed_roster(monkeypatch: pytest.MonkeyPatch):
    """产品固定班底（十四/阿岚/小满）靠这个开关才在可见名单里。"""
    monkeypatch.setenv("APP_CAST_ONLY", "default,alan,xiaoman")
    yield


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient, tag: str) -> tuple[dict[str, str], int]:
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
    uid = int(reg.json()["user"]["id"])
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, uid


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


def _run(coro: Any) -> Any:
    return asyncio.run(coro)  # noqa: PLR0117


# ── 群资料 / 成员列表 ──────────────────────────────────────────


def test_group_detail_and_members() -> None:
    async def _main() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h, uid = await _consented(c, f"gm_{tag}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "周末晚饭局", "member_ids": MEMBERS},
            )
            assert created.status_code == 200, created.text
            rid = created.json()["room_id"]

            detail = await c.get(f"{API_PREFIX}/groups/{rid}", headers=h)
            assert detail.status_code == 200, detail.text
            info = detail.json()
            assert info["id"] == rid
            assert info["name"] == "周末晚饭局"
            assert info["member_count"] == 3
            assert info["owner"] == str(uid)
            assert info["created_at"] > 0
            assert [m["character_id"] for m in info["members"]] == MEMBERS
            for m in info["members"]:
                assert m["name"]
                assert m["avatar"]

            members = await c.get(f"{API_PREFIX}/groups/{rid}/members", headers=h)
            assert members.status_code == 200, members.text
            body = members.json()
            assert [m["character_id"] for m in body["members"]] == MEMBERS
            assert body["member_count"] == 3

    _run(_main())


# ── 改名 + 越权 404 ──────────────────────────────────────────


def test_rename_group_and_cross_user_forbidden() -> None:
    async def _main() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h, _ = await _consented(c, f"gr_{tag}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "旧群名", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]

            renamed = await c.patch(
                f"{API_PREFIX}/groups/{rid}",
                headers=h,
                json={"name": "新群名"},
            )
            assert renamed.status_code == 200, renamed.text
            assert renamed.json()["name"] == "新群名"

            detail = await c.get(f"{API_PREFIX}/groups/{rid}", headers=h)
            assert detail.json()["name"] == "新群名"

            # 另一个用户：资料 404、改名 404，不泄露存在性
            other, _ = await _consented(c, f"go_{tag}")
            other_detail = await c.get(f"{API_PREFIX}/groups/{rid}", headers=other)
            assert other_detail.status_code == 404, other_detail.text
            other_rename = await c.patch(
                f"{API_PREFIX}/groups/{rid}",
                headers=other,
                json={"name": "别人的群"},
            )
            assert other_rename.status_code == 404, other_rename.text

            # 不存在的群也 404
            missing = await c.patch(
                f"{API_PREFIX}/groups/g_nope",
                headers=h,
                json={"name": "改名"},
            )
            assert missing.status_code == 404, missing.text

    _run(_main())


# ── @ 解析：群内成员保留，不存在成员剔除并标注 ──────────────────


def test_mentions_resolved_against_members() -> None:
    async def _main() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h, _ = await _consented(c, f"gt_{tag}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "@ 测试群", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]

            sent = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers=h,
                json={
                    "client_msg_id": f"m-{tag}",
                    "text": "@alan 你到哪了",
                    "mentions": ["alan", "ghost"],
                },
            )
            assert sent.status_code == 200, sent.text
            events = _parse_sse(sent.text)
            ack = next(e for e in events if e.get("type") == "ack")
            assert ack["mentions"] == ["alan"]
            assert ack["dropped_mentions"] == ["ghost"]

            # 落库：用户消息的 mentions 结构化存进事件元数据
            hist = await c.get(f"{API_PREFIX}/groups/{rid}/transcript", headers=h)
            user_evt = next(
                e for e in hist.json()["events"] if str(e["sender_id"]).startswith("user:")
            )
            assert "alan" in user_evt["mentions"]
            assert "ghost" not in user_evt["mentions"]

    _run(_main())


# ── 退群：移除后再拉群消息 404 ────────────────────────────────


def test_leave_group_removes_room() -> None:
    async def _main() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h, _ = await _consented(c, f"gl_{tag}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "待退群", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]

            left = await c.delete(f"{API_PREFIX}/groups/{rid}/members/me", headers=h)
            assert left.status_code == 200, left.text
            assert left.json()["left"] is True

            # 退群后：资料、转写、流订阅一律 404
            detail = await c.get(f"{API_PREFIX}/groups/{rid}", headers=h)
            assert detail.status_code == 404, detail.text
            transcript = await c.get(f"{API_PREFIX}/groups/{rid}/transcript", headers=h)
            assert transcript.status_code == 404, transcript.text
            members = await c.get(f"{API_PREFIX}/groups/{rid}/members", headers=h)
            assert members.status_code == 404, members.text

            # 重复退群也 404
            again = await c.delete(f"{API_PREFIX}/groups/{rid}/members/me", headers=h)
            assert again.status_code == 404, again.text

    _run(_main())
