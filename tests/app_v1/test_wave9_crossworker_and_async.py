"""Wave9：跨 worker 票据一致性 + 短 TTL 缓存收敛 + async 线程池隔离测试。

覆盖：
- 票据签发 / 兑换以 DB 为准：清空进程内缓存后由「另一个 worker」兑换仍成功，
  一次性消费（二次兑换 ``TICKET_USED``）、过期拒绝、跨 user 隔离；
- 结果回写落库后，跨 worker 订阅轮询能读到结果；
- 隐藏消息 / 记忆 scope / 风格 / 会话绑定缓存：TTL 内本进程读旧值，TTL 归零后
  收敛到库内新值；本进程写路径即时失效；
- 身份 bootstrap 的会话绑定合并为同步辅助函数，一次 ``to_thread`` 完成。

时钟经 ``routes_integration._now`` 注入；DB 走 conftest 的 tmp_path 隔离库，不碰真实 data/。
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
from api.app_v1 import (  # noqa: E402
    API_PREFIX,
    routes_identity,
    routes_integration,
    store_v18_chat,
    store_v18_memory,
    threads,
)
from api.app_v1.contracts import AppError  # noqa: E402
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
    email = f"wave9_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave9_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave9_{tag}",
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


# ── B1：跨 worker 票据 ────────────────────────────────────


def test_ticket_redeem_once_cross_worker() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            issue = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"problem_id": "p-1", "src_session": "s1"},
            )
            assert issue.status_code == 200, issue.text
            ticket = issue.json()["ticket"]

            # 模拟另一个 worker：清空本进程字典缓存，兑换处理器直接读 DB。
            routes_integration._state.clear()  # noqa: SLF001
            redeem = await routes_integration.redeem_ticket(ticket)
            assert redeem == {"problem_id": "p-1", "user_id": uid, "src_session": "s1"}

            with pytest.raises(AppError) as exc:
                await routes_integration.redeem_ticket(ticket)
            assert exc.value.code == "TICKET_USED"

    asyncio.run(_run())


def test_ticket_not_found() -> None:
    async def _run() -> None:
        with pytest.raises(AppError) as exc:
            await routes_integration.redeem_ticket("does-not-exist")
        assert exc.value.code == "TICKET_NOT_FOUND"

    asyncio.run(_run())


def test_ticket_expired_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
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
            with pytest.raises(AppError) as exc:
                await routes_integration.redeem_ticket(ticket)
            assert exc.value.code == "TICKET_EXPIRED"

    asyncio.run(_run())


def test_result_persisted_readable_cross_worker() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            issue = await client.post(
                f"{API_PREFIX}/integration/tickets",
                headers=headers,
                json={"problem_id": "p-2"},
            )
            ticket = issue.json()["ticket"]

            posted = await client.post(
                f"{API_PREFIX}/integration/results",
                json={"ticket": ticket, "judge_result": {"score": 90}},
            )
            assert posted.status_code == 200, posted.text

            # 模拟另一个 worker：清空本进程订阅队列，靠 DB 轮询兜底读到结果。
            routes_integration._subscribers.clear()  # noqa: SLF001
            events = routes_integration._poll_done_events(uid, set())  # noqa: SLF001
            assert len(events) == 1
            assert events[0]["ticket"] == ticket
            assert events[0]["judge_result"] == {"score": 90}
            assert events[0]["problem_id"] == "p-2"

    asyncio.run(_run())


# ── B2/B3/B4：短 TTL 缓存收敛 ─────────────────────────────


def test_hidden_cache_ttl_convergence(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = 1
    store_v18_chat.hide_message(uid, "m1", "chat:c1")
    assert store_v18_chat.hidden_message_ids(uid, "chat:c1") == {"m1"}

    # 直接写库模拟其他 worker 新增一条隐藏消息。
    with store_v18_chat._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_message_hidden"
            "(user_id, message_id, thread_id, created_at) VALUES(?,?,?,?)",
            (uid, "m2", "chat:c1", 1),
        )
    # TTL 内本进程仍读旧值。
    assert store_v18_chat.hidden_message_ids(uid, "chat:c1") == {"m1"}

    # TTL 归零后收敛到库内新值。
    monkeypatch.setattr(store_v18_chat, "_HIDDEN_TTL_SEC", 0.0)
    assert store_v18_chat.hidden_message_ids(uid, "chat:c1") == {"m1", "m2"}

    # 本进程写路径即时失效，不等待 TTL。
    store_v18_chat.hide_message(uid, "m3", "chat:c1")
    assert store_v18_chat.hidden_message_ids(uid, "chat:c1") == {"m1", "m2", "m3"}


def test_scope_cache_ttl_convergence(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = 1
    store_v18_memory.bind_scope(uid, "mem1", "fact", "c1")
    assert store_v18_memory.scope_map(uid) == {"mem1": ["c1"]}  # 先填满进程缓存
    with store_v18_memory._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT OR REPLACE INTO app_v18_memory_scope"
            "(user_id, memory_id, kind, character_id, created_at) VALUES(?,?,?,?,?)",
            (uid, "mem2", "fact", "c1", 1),
        )
    assert "mem2" not in store_v18_memory.scope_map(uid)

    monkeypatch.setattr(store_v18_memory, "_SCOPE_TTL_SEC", 0.0)
    scope = store_v18_memory.scope_map(uid)
    assert set(scope.keys()) == {"mem1", "mem2"}


def test_style_cache_ttl_convergence(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = 1
    threads.put_style(uid, "c1", {"tone": "x"})
    assert threads.get_style(uid, "c1") == {"tone": "x"}

    with threads._connect() as conn:  # noqa: SLF001
        conn.execute(
            "UPDATE app_style_profile SET payload=? WHERE user_id=? AND character_id=?",
            ('{"tone": "y"}', uid, "c1"),
        )
    assert threads.get_style(uid, "c1") == {"tone": "x"}

    monkeypatch.setattr(threads, "_STYLE_TTL_SEC", 0.0)
    assert threads.get_style(uid, "c1") == {"tone": "y"}


def test_session_cache_ttl_convergence(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = 1
    threads.get_or_create(uid, "direct", "c1")
    cached = threads.get_session(uid, "direct", "c1")
    assert cached

    with threads._connect() as conn:  # noqa: SLF001
        conn.execute(
            "UPDATE app_thread SET session_id=? WHERE user_id=? AND kind=? AND target=?",
            ("sid-other", uid, "direct", "c1"),
        )
    assert threads.get_session(uid, "direct", "c1") == cached

    monkeypatch.setattr(threads, "_SESSION_TTL_SEC", 0.0)
    assert threads.get_session(uid, "direct", "c1") == "sid-other"


# ── A8：bootstrap 会话绑定合并为同步辅助函数 ─────────────────


def test_bind_threads_sync_is_sync_binding() -> None:
    cards = {"c1": {"name": "她"}}
    ready, sessions = routes_identity._bind_threads_sync(1, cards, [])  # noqa: SLF001
    assert ready == {"c1"}
    assert len(sessions) == 1
    assert sessions[0]["thread_id"] == "chat:c1"
    assert sessions[0]["session_id"]
    # 同步函数：不在事件循环外返回协程。
    assert not asyncio.iscoroutinefunction(routes_identity._bind_threads_sync)  # noqa: SLF001
