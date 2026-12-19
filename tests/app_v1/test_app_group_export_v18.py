"""1.8.1 群聊记录导出端点回归（GET /groups/{room_id}/export）。

口径与单聊导出 `/chat/{cid}/export` 对齐：
- md：含消息文本与发言人（我 / 角色名 / 系统）；
- json：可解析，结构含 message_id / sender_id / role / speaker / text / ts；
- 鉴权与归属同 transcript：非成员、不存在的群一律 404，不泄露存在性与他人消息；
- 未知 format 与单聊导出一致（422 信封）。

离线：tmp 库 + 替身编排器，不连真实 LLM。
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


def test_group_export_md_contains_text_and_speaker() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h, _uid = await _consented(c, f"gex_{uuid.uuid4().hex[:8]}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "导出测试群", "member_ids": MEMBERS},
            )
            assert created.status_code == 200, created.text
            rid = created.json()["room_id"]

            sent = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers=h,
                json={"client_msg_id": f"gex-{uuid.uuid4().hex[:8]}", "text": "晚上一起吃饭吗"},
            )
            assert sent.status_code == 200, sent.text

            resp = await c.get(f"{API_PREFIX}/groups/{rid}/export?format=md", headers=h)
            assert resp.status_code == 200, resp.text
            body = resp.text
            assert "晚上一起吃饭吗" in body
            assert "**我**" in body
            assert "群聊记录" in body
            disposition = resp.headers.get("content-disposition", "")
            assert f"group-{rid}.md" in disposition

    _run(_main())


def test_group_export_json_is_valid_and_typed() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h, _uid = await _consented(c, f"gexj_{uuid.uuid4().hex[:8]}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "导出 JSON 群", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]

            sent = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers=h,
                json={"client_msg_id": f"gexj-{uuid.uuid4().hex[:8]}", "text": "周末去爬山吗"},
            )
            assert sent.status_code == 200, sent.text

            resp = await c.get(f"{API_PREFIX}/groups/{rid}/export?format=json", headers=h)
            assert resp.status_code == 200, resp.text
            rows = json.loads(resp.text)
            assert isinstance(rows, list) and rows
            user_row = next(r for r in rows if r["sender_id"].startswith("user:"))
            assert user_row["role"] == "user"
            assert user_row["speaker"] == "我"
            assert user_row["text"] == "周末去爬山吗"
            assert isinstance(user_row["ts"], int) and user_row["ts"] > 0
            for row in rows:
                assert {"message_id", "sender_id", "role", "speaker", "text", "ts"} <= set(row)
            disposition = resp.headers.get("content-disposition", "")
            assert f"group-{rid}.json" in disposition

    _run(_main())


def test_group_export_rejects_non_member_and_unknown_room() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h_a, _uid_a = await _consented(c, f"gexa_{uuid.uuid4().hex[:8]}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h_a,
                json={"name": "别人的群", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]

            # 另一用户：非成员 → 404，不泄露存在性
            h_b, _uid_b = await _consented(c, f"gexb_{uuid.uuid4().hex[:8]}")
            forbidden = await c.get(f"{API_PREFIX}/groups/{rid}/export?format=md", headers=h_b)
            assert forbidden.status_code == 404, forbidden.text

            # 不存在的群 → 404
            missing = await c.get(f"{API_PREFIX}/groups/g_nope/export?format=md", headers=h_a)
            assert missing.status_code == 404, missing.text

            # 未知 format：与单聊导出一致的 422 校验
            bad_fmt = await c.get(f"{API_PREFIX}/groups/{rid}/export?format=xml", headers=h_a)
            assert bad_fmt.status_code == 422, bad_fmt.text

    _run(_main())


def test_group_export_cross_user_no_leak() -> None:
    async def _main() -> None:
        async with await _client() as c:
            h_a, _uid_a = await _consented(c, f"gexc_{uuid.uuid4().hex[:8]}")
            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h_a,
                json={"name": "隔离群", "member_ids": MEMBERS},
            )
            rid = created.json()["room_id"]
            secret = f"秘密消息-{uuid.uuid4().hex[:8]}"
            sent = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers=h_a,
                json={"client_msg_id": f"gexc-{uuid.uuid4().hex[:8]}", "text": secret},
            )
            assert sent.status_code == 200, sent.text

            h_b, _uid_b = await _consented(c, f"gexd_{uuid.uuid4().hex[:8]}")
            resp_b = await c.get(f"{API_PREFIX}/groups/{rid}/export?format=json", headers=h_b)
            assert resp_b.status_code == 404, resp_b.text
            # 404 响应体不携带 A 的消息文本
            assert secret not in resp_b.text

    _run(_main())
