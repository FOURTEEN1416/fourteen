"""Wave8 integration tickets / 结果回写 / SSE 契约测试（指南 §3.4、§9.3）。

覆盖：
- 票据签发：一次性、绑定 user_id、TTL 600、深链 URI 含 problem/ticket/src；
- 兑换：一次性兑换即作废；不存在 / 过期 / 重复兑换各有明确错误码；
- 结果回写：重复写 ``RESULT_CONFLICT``；未关联问题 ``PROBLEM_NOT_FOUND``；
- SSE：当前用户收到 ``integration.result``；跨用户隔离；
- 目标应用缺失 ``TARGET_APP_MISSING``。

时钟经 ``routes_integration._now`` 注入，过期用例可控 TTL；离线可跑。
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pytest  # noqa: E402

from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX, routes_integration  # noqa: E402
from api.database import init_db  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_integration_state() -> Any:
    routes_integration._state.clear()  # noqa: SLF001
    routes_integration._subscribers.clear()  # noqa: SLF001
    yield


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_integration.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"wave8int_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave8int_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave8int_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    login = await client.post(
        "/api/auth/login",
        json={"login": email, "password": "Passw0rd!123"},
    )
    assert login.status_code == 200, login.text
    body = login.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, int(body["user"]["id"])


def _error_code(resp: httpx.Response) -> str:
    return resp.json().get("error_code", "")


def test_ticket_issue_redeem_once() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            issue = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"problem_id": "p-1", "src_session": "s1"},
            )
            assert issue.status_code == 200, issue.text
            body = issue.json()
            ticket = body["ticket"]
            assert body["launch_uri"].startswith("aiy_test://open?")
            assert "problem=p-1" in body["launch_uri"]
            assert f"ticket={ticket}" in body["launch_uri"]
            assert "src=aiy" in body["launch_uri"]
            assert body["expires_at"] > 0

            redeem = await client.get(f"{API_PREFIX}/integration/tickets/{ticket}")
            assert redeem.status_code == 200, redeem.text
            redeemed = redeem.json()
            assert redeemed == {"problem_id": "p-1", "user_id": uid, "src_session": "s1"}

            again = await client.get(f"{API_PREFIX}/integration/tickets/{ticket}")
            assert again.status_code == 410
            assert _error_code(again) == "TICKET_USED"

    asyncio.run(_run())


def test_ticket_not_found() -> None:
    async def _run() -> None:
        async with await _client() as client:
            resp = await client.get(f"{API_PREFIX}/integration/tickets/does-not-exist")
            assert resp.status_code == 404
            assert _error_code(resp) == "TICKET_NOT_FOUND"

    asyncio.run(_run())


def test_ticket_expired_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = 1_700_000_000.0
    monkeypatch.setattr(routes_integration, "_now", lambda: fixed)

    async def _run() -> None:
        async with await _client() as client:
            headers, _uid = await _login(client)
            issue = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"problem_id": "p-expired"},
            )
            assert issue.status_code == 200, issue.text
            ticket = issue.json()["ticket"]

            monkeypatch.setattr(routes_integration, "_now", lambda: fixed + 601)
            redeem = await client.get(f"{API_PREFIX}/integration/tickets/{ticket}")
            assert redeem.status_code == 410
            assert _error_code(redeem) == "TICKET_EXPIRED"

            result = await client.post(
                f"{API_PREFIX}/integration/results",
                json={"ticket": ticket, "judge_result": {"score": 90}},
            )
            assert result.status_code == 410
            assert _error_code(result) == "TICKET_EXPIRED"

    asyncio.run(_run())


def test_result_conflict_and_problem_required() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, _uid = await _login(client)
            issue = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"problem_id": "p-2"},
            )
            ticket = issue.json()["ticket"]

            first = await client.post(
                f"{API_PREFIX}/integration/results",
                json={"ticket": ticket, "judge_result": {"score": 88}},
            )
            assert first.status_code == 200, first.text

            second = await client.post(
                f"{API_PREFIX}/integration/results",
                json={"ticket": ticket, "judge_result": {"score": 99}},
            )
            assert second.status_code == 409
            assert _error_code(second) == "RESULT_CONFLICT"

            # 未关联问题的票据回写被拒。
            bare = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={},
            )
            bare_ticket = bare.json()["ticket"]
            missing = await client.post(
                f"{API_PREFIX}/integration/results",
                json={"ticket": bare_ticket, "judge_result": {"score": 70}},
            )
            assert missing.status_code == 404
            assert _error_code(missing) == "PROBLEM_NOT_FOUND"

    asyncio.run(_run())


def test_stream_endpoint_registered_protected_sse() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            # 未带 JWT 访问受保护流端点应被拒（短请求，不挂长连接）。
            anon = await client.get(f"{API_PREFIX}/integration/stream")
            assert anon.status_code in (401, 403)

            # 直接调 handler：应返回 text/event-stream 的 SSE 响应。
            class _StubUser:
                def __init__(self, user_id: int) -> None:
                    self.id = user_id

            resp = await routes_integration.integration_stream(user=_StubUser(uid))  # noqa: SLF001
            assert resp.media_type == "text/event-stream"
            routes_integration._subscribers.pop(uid, None)  # noqa: SLF001

    asyncio.run(_run())


def test_publish_delivers_to_owner_only() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers_a, uid_a = await _login(client)
            headers_b, uid_b = await _login(client)
            assert uid_a != uid_b

            sub_a = routes_integration._subscribe(uid_a)  # noqa: SLF001
            sub_b = routes_integration._subscribe(uid_b)  # noqa: SLF001
            try:
                event = {"ticket": "t-a", "judge_result": {"score": 95}, "problem_id": "p-a"}
                routes_integration._publish(uid_a, event)  # noqa: SLF001

                delivered_a = sub_a.get_nowait()
                assert delivered_a == event
                assert sub_b.empty()
            finally:
                routes_integration._unsubscribe(uid_a, sub_a)  # noqa: SLF001
                routes_integration._unsubscribe(uid_b, sub_b)  # noqa: SLF001

    asyncio.run(_run())


def test_target_app_missing_rejected() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, _uid = await _login(client)
            resp = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"scheme": "", "host": ""},
            )
            assert resp.status_code == 404
            assert _error_code(resp) == "TARGET_APP_MISSING"

    asyncio.run(_run())
