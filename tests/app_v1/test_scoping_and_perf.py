"""跨用户隔离与性能回归测试（2026-12-15 优化轮）。

覆盖这一轮修掉的「先在 Python 里截断再筛归属」类缺陷：
- 单聊历史分页：别的用户在同一角色下有很多新消息时，本人旧消息不能被挤出窗口；
- 撞句式检测 `_recent_assistant_texts` 只读当前会话 / 本人回复；
- 跨线程引用、跨线程撤回必须被拒（APP_INVALID_INPUT / 422）；
- bootstrap 最近一条消息不被其他用户的新消息顶掉；
- 关系统计只算本人消息；
- 朋友圈列表单条 SQL 返回 liked / comment_count 仍正确。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_chat, routes_identity, routes_relationship
from api.app_v1 import deps as app_deps
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

BEIJING = timezone(timedelta(hours=8))


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    def __init__(self, sm: StructuredMemory) -> None:
        self.components: dict[str, Any] = {"memory": _Memory(sm)}


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", _Orch(sm))


def _insert_chat(
    sm: StructuredMemory,
    *,
    session_id: str,
    content: str,
    role: str = "user",
    cid: str = "default",
    ts: datetime | None = None,
) -> None:
    stamp = (ts or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")
    with sm.get_connection() as conn:
        conn.execute(
            "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
            "VALUES(?,?,?,?,?)",
            (role, content, session_id, cid, stamp),
        )


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"sc_{tag}@example.com",
            "username": f"sc_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"sc_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, int(body["user"]["id"])


async def _consent(c: httpx.AsyncClient, headers: dict[str, str]) -> None:
    from api.consent import CURRENT_AGREEMENT_VERSION

    r = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert r.status_code == 200, r.text


# ── 单聊历史分页：跨用户不串、不被挤出窗口 ────────────────


def test_thread_history_ignores_other_users_newer_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "scope.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            h1, uid1 = await _register(c)
            h2, uid2 = await _register(c)
            base = datetime.now(timezone.utc) - timedelta(hours=2)
            for i in range(3):
                _insert_chat(
                    sm,
                    session_id=f"{uid1}:app:test",
                    content=f"u1-msg-{i + 1}",
                    ts=base + timedelta(minutes=i),
                )
            # 另一个用户在同一角色下有 60 条更新消息
            for i in range(60):
                _insert_chat(
                    sm,
                    session_id=f"{uid2}:app:test",
                    content=f"u2-msg-{i + 1}",
                    ts=base + timedelta(minutes=10 + i),
                )

            r = await c.get(f"{API_PREFIX}/chat/default/thread?limit=2", headers=h1)
            assert r.status_code == 200, r.text
            body = r.json()
            texts = [m["text"] for m in body["messages"]]
            assert texts == ["u1-msg-2", "u1-msg-3"], texts
            assert all("u2-msg" not in t for t in texts)
            assert body["next_before_id"] is not None

            older = await c.get(
                f"{API_PREFIX}/chat/default/thread?limit=2&before_id={body['next_before_id']}",
                headers=h1,
            )
            assert [m["text"] for m in older.json()["messages"]] == ["u1-msg-1"]

            # 用户 2 看到的是自己的
            r2 = await c.get(f"{API_PREFIX}/chat/default/thread?limit=2", headers=h2)
            assert all("u1-msg" not in m["text"] for m in r2.json()["messages"])
            assert r2.json()["messages"][-1]["text"] == "u2-msg-60"

    asyncio.run(_run())


# ── 撞句式检测：只读本人 / 当前会话 ──────────────────────


def test_recent_assistant_texts_scoped_to_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "recent.sqlite3"))
    _stub_orch(monkeypatch, sm)
    uid1, uid2 = 8801, 8802
    _insert_chat(sm, session_id=f"{uid1}:app:s1", role="assistant", content="我的回复一")
    _insert_chat(sm, session_id=f"{uid1}:app:s1", role="assistant", content="我的回复二")
    _insert_chat(sm, session_id=f"{uid2}:app:s2", role="assistant", content="别人的回复")

    assert routes_chat._recent_assistant_texts(uid1, "default", f"{uid1}:app:s1") == [
        "我的回复一",
        "我的回复二",
    ]
    # 没传 session_id 时也只回本人会话，不读别人的
    assert routes_chat._recent_assistant_texts(uid1, "default") == [
        "我的回复一",
        "我的回复二",
    ]
    # 别的会话（同用户不同 session）不串
    assert routes_chat._recent_assistant_texts(uid1, "default", f"{uid1}:app:other") == []


# ── 跨线程引用 / 撤回必须被拒 ───────────────────────────


def test_quote_rejects_cross_thread_meta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from api.app_v1 import threads
    from api.app_v1.contracts import AppError

    sm = StructuredMemory(str(tmp_path / "quote.sqlite3"))
    _stub_orch(monkeypatch, sm)
    uid = 8811
    _insert_chat(sm, session_id=f"{uid}:app:s", content="原文一句")
    with sm.get_connection() as conn:
        row_id = str(
            conn.execute("SELECT id FROM chat_history ORDER BY id DESC LIMIT 1").fetchone()["id"]
        )
    threads.put_meta(uid, row_id, client_msg_id="c_quote_x", thread="chat:default")
    # 引用解析的是被引消息的正文（回查历史行），不是 meta 里那条消息自己的引用信息。
    ok = routes_chat._resolve_quote(uid, "default", "c_quote_x", "她")
    assert ok == {"text": "原文一句", "sender": "我"}

    with pytest.raises(AppError) as exc:
        routes_chat._resolve_quote(uid, "cid_b", "c_quote_x", "她")
    assert exc.value.code == "APP_INVALID_INPUT"


def test_recall_rejects_cross_thread_meta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from api.app_v1 import threads

    sm = StructuredMemory(str(tmp_path / "recall.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            monkeypatch.setattr(
                app_deps, "character_card", lambda cid: {"id": cid, "name": "她"}
            )
            headers, uid = await _register(c)
            await _consent(c, headers)
            _insert_chat(sm, session_id=f"{uid}:app:s", content="我的消息", role="user")
            with sm.get_connection() as conn:
                row_id = str(
                    conn.execute("SELECT id FROM chat_history ORDER BY id DESC LIMIT 1").fetchone()["id"]
                )
            threads.put_meta(uid, row_id, client_msg_id="c_recall_x", thread="chat:default")
            bad = await c.post(
                f"{API_PREFIX}/chat/other/messages/c_recall_x/recall", headers=headers
            )
            assert bad.status_code == 422, bad.text
            assert bad.json()["error_code"] == "APP_INVALID_INPUT"
            # 原线程里仍然可以撤，且墓碑打在真实历史行 id 上
            good = await c.post(
                f"{API_PREFIX}/chat/default/messages/c_recall_x/recall", headers=headers
            )
            assert good.status_code == 200, good.text
            assert good.json()["message_id"] == row_id
            assert int(threads.meta_of(uid, [row_id])[row_id]["recalled_at"]) > 0

    asyncio.run(_run())


# ── bootstrap 最近一条：不被其他用户顶掉 ─────────────────


def test_bootstrap_last_message_not_pushed_out_by_other_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "last.sqlite3"))
    _stub_orch(monkeypatch, sm)
    uid1, uid2 = 8821, 8822
    base = datetime.now(timezone.utc) - timedelta(hours=1)
    _insert_chat(sm, session_id=f"{uid1}:app:x", content="我的最后一条", ts=base)
    for i in range(60):
        _insert_chat(
            sm,
            session_id=f"{uid2}:app:x",
            content=f"别人的第{i + 1}条",
            ts=base + timedelta(seconds=i + 1),
        )
    out = routes_identity._last_messages_sync(uid1, ["default"], {"default": {"name": "她"}})
    assert out.get("default", {}).get("text") == "我的最后一条"


# ── 关系统计：只算本人 ──────────────────────────────────


def test_relationship_stats_scoped_to_owner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "rel.sqlite3"))
    _stub_orch(monkeypatch, sm)
    uid1, uid2 = 8831, 8832
    for i in range(2):
        _insert_chat(sm, session_id=f"{uid1}:app:x", content=f"mine-{i}")
    for i in range(30):
        _insert_chat(sm, session_id=f"{uid2}:app:x", content=f"other-{i}")
    count, first = routes_relationship._chat_stats(uid1, "default")
    assert count == 2
    assert first is not None


# ── 朋友圈列表：单 SQL 仍正确带出 liked / comment_count ──


def test_moments_listing_carries_liked_and_comment_count() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            await _consent(c, headers)
            listed = await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)
            assert listed.status_code == 200, listed.text
            item = listed.json()["items"][0]
            assert item["liked"] is False and item["comment_count"] == 0

            mid = item["id"]
            liked = await c.post(
                f"{API_PREFIX}/moments/{mid}/like", headers=headers, json={"on": True}
            )
            assert liked.status_code == 200, liked.text
            await c.post(
                f"{API_PREFIX}/moments/{mid}/comments",
                headers=headers,
                json={"text": "好看"},
            )
            again = await c.get(f"{API_PREFIX}/moments?cid=default", headers=headers)
            hit = next(x for x in again.json()["items"] if x["id"] == mid)
            assert hit["liked"] is True
            assert hit["likes"] == item["likes"] + 1
            assert hit["comment_count"] == 1

    asyncio.run(_run())
