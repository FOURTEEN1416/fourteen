"""1.8.0 聊天记录管理 BFF 契约测试（P0-2）。

覆盖：
- 线程内搜索命中 + 游标分页；
- 单条转发到另一单聊 / 群，真实可读且带来源标注；
- 批量操作逐条回执（部分失败不阻断）；
- 收藏增 / 删 / 查；
- 按线程导出 json / md，空线程返回空文件；
- 清空记录不动 user_facts，且写审计；
- 隐藏单条后 helper 返回该消息 id。

链路：真实路由 + 真实 sqlite；假编排器只挂结构化记忆句柄，不跑 LLM。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_chat_manage_v18, store_v18_chat
from api.app_v1 import deps as app_deps
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    """假编排器：只暴露结构化记忆，不触发 LLM。"""

    def __init__(self, sm: StructuredMemory) -> None:
        self.components: dict[str, Any] = {"memory": _Memory(sm)}


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", _Orch(sm))


def _stub_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})


def _seed_rows(
    sm: StructuredMemory,
    uid: int,
    cid: str,
    pairs: list[tuple[str, str]],
    session_id: str = "",
) -> list[int]:
    sid = session_id or f"{uid}:app:seed0001"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    ids: list[int] = []
    with sm.get_connection(write=True) as conn:
        for role, content in pairs:
            cur = conn.execute(
                "INSERT INTO chat_history(role, content, session_id, character_id, created_at) VALUES(?,?,?,?,?)",
                (role, content, sid, cid, stamp),
            )
            ids.append(int(cur.lastrowid))
    return ids


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_chat_manage_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"mg_{tag}@example.com",
            "username": f"mg_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"mg_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    r = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert r.status_code == 200, r.text
    return headers, int(body["user"]["id"])


# ── 1. 线程内搜索 + 分页 ─────────────────────────────────


def test_thread_search_hits_and_pagination(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "search.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            pairs = [
                ("user", "今晚想吃番茄"),
                ("assistant", "番茄炒蛋挺好做"),
                ("user", "明天去爬山"),
                ("assistant", "山上风大记得带外套"),
            ]
            _seed_rows(sm, uid, "default", pairs)

            hit = await c.get(f"{API_PREFIX}/chat/default/messages/search?q=番茄", headers=headers)
            assert hit.status_code == 200, hit.text
            items = hit.json()["items"]
            assert len(items) == 2
            assert {i["role"] for i in items} == {"user", "assistant"}
            assert all("番茄" in i["snippet"] for i in items)

            # 分页：limit=1 → 一页一条，带游标；第二页不含第一条
            page1 = await c.get(
                f"{API_PREFIX}/chat/default/messages/search?q=番茄&limit=1",
                headers=headers,
            )
            assert page1.status_code == 200, page1.text
            body1 = page1.json()
            assert len(body1["items"]) == 1
            cursor = body1["next_cursor"]
            assert cursor

            page2 = await c.get(
                f"{API_PREFIX}/chat/default/messages/search?q=番茄&limit=1&cursor={cursor}",
                headers=headers,
            )
            assert page2.status_code == 200, page2.text
            body2 = page2.json()
            assert len(body2["items"]) == 1
            assert body2["items"][0]["message_id"] != body1["items"][0]["message_id"]

    asyncio.run(_run())


# ── 2. 转发到另一线程 / 群，真实可读 ──────────────────────


def test_forward_to_direct_and_group_readable(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "forward.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            row_ids = _seed_rows(sm, uid, "default", [("user", "记得买牛奶")])
            source_id = str(row_ids[0])

            # 转发到另一单聊线程
            fwd = await c.post(
                f"{API_PREFIX}/chat/default/messages/{source_id}/forward",
                headers=headers,
                json={"target_kind": "chat", "target_id": "shisi"},
            )
            assert fwd.status_code == 200, fwd.text
            body = fwd.json()
            assert body["message_id"]
            assert body["session_id"]

            thread = (await c.get(f"{API_PREFIX}/chat/shisi/thread?limit=10", headers=headers)).json()
            texts = [m["text"] for m in thread["messages"]]
            assert any("记得买牛奶" in t for t in texts)
            assert any("[转发自 我]" in t for t in texts)

            # 转发到群：先建房，再把原消息追加进群 transcript
            from group_runtime import service as group_service

            room = await group_service.create_room(uid, "她们", ["default", "shisi"])
            room_id = room["room_id"]
            fwd_g = await c.post(
                f"{API_PREFIX}/chat/default/messages/{source_id}/forward",
                headers=headers,
                json={"target_kind": "group", "target_id": room_id},
            )
            assert fwd_g.status_code == 200, fwd_g.text
            assert fwd_g.json()["message_id"]

            events = group_service.transcript(uid, room_id, limit=20)
            joined = "\n".join(e["text"] for e in events)
            assert "记得买牛奶" in joined
            assert "[转发自 我]" in joined

            # 目标不存在 → 404 信封
            missing = await c.post(
                f"{API_PREFIX}/chat/default/messages/{source_id}/forward",
                headers=headers,
                json={"target_kind": "group", "target_id": "g_not_exist"},
            )
            assert missing.status_code == 404, missing.text
            assert missing.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())


# ── 3. 批量操作逐条回执（部分失败）───────────────────────


def test_batch_partial_failure_receipts(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "batch.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            rows = _seed_rows(
                sm,
                uid,
                "default",
                [("user", "第一条"), ("assistant", "第二条")],
            )
            real1, real2 = str(rows[0]), str(rows[1])
            bogus = "999999"

            resp = await c.post(
                f"{API_PREFIX}/chat/default/messages/batch",
                headers=headers,
                json={"action": "favorite", "ids": [real1, real2, bogus]},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["ok_count"] == 2
            assert body["fail_count"] == 1
            results = body["results"]
            assert [r["id"] for r in results] == [real1, real2, bogus]
            assert results[0]["ok"] is True
            assert results[1]["ok"] is True
            assert results[2]["ok"] is False
            assert results[2]["error"]

            # 两条真实消息已落收藏
            fav = (await c.get(f"{API_PREFIX}/favorites", headers=headers)).json()
            fav_ids = {i["message_id"] for i in fav["items"]}
            assert fav_ids == {real1, real2}

    asyncio.run(_run())


# ── 4. 收藏增 / 删 / 查 ──────────────────────────────────


def test_favorite_add_list_remove(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "fav.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            rows = _seed_rows(sm, uid, "default", [("assistant", "收藏这条晚安")])
            mid = str(rows[0])

            add = await c.post(f"{API_PREFIX}/chat/default/messages/{mid}/favorite", headers=headers)
            assert add.status_code == 200, add.text
            assert add.json()["favorite"] is True

            fav = (await c.get(f"{API_PREFIX}/favorites", headers=headers)).json()
            assert len(fav["items"]) == 1
            item = fav["items"][0]
            assert item["message_id"] == mid
            assert item["text"] == "收藏这条晚安"
            assert item["role"] == "assistant"

            rm = await c.delete(f"{API_PREFIX}/favorites/{mid}", headers=headers)
            assert rm.status_code == 200, rm.text
            assert rm.json()["favorite"] is False

            fav2 = (await c.get(f"{API_PREFIX}/favorites", headers=headers)).json()
            assert fav2["items"] == []

            # 重复取消 → 404
            rm2 = await c.delete(f"{API_PREFIX}/favorites/{mid}", headers=headers)
            assert rm2.status_code == 404, rm2.text

    asyncio.run(_run())


# ── 5. 按线程导出 ────────────────────────────────────────


def test_export_json_md_and_empty_thread(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "export.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            _seed_rows(
                sm,
                uid,
                "default",
                [("user", "明天降温"), ("assistant", "多穿一件外套")],
            )

            js = await c.get(f"{API_PREFIX}/chat/default/export?format=json", headers=headers)
            assert js.status_code == 200, js.text
            data = js.json()
            assert len(data) == 2
            assert {m["role"] for m in data} == {"user", "assistant"}
            assert any(m["text"] == "明天降温" for m in data)

            md = await c.get(f"{API_PREFIX}/chat/default/export?format=md", headers=headers)
            assert md.status_code == 200, md.text
            assert "**我**" in md.text
            assert "**十四**" in md.text
            assert "明天降温" in md.text

            # 空线程：返回空文件，不报错
            empty = await c.get(f"{API_PREFIX}/chat/shisi/export?format=md", headers=headers)
            assert empty.status_code == 200, empty.text
            assert empty.text == ""

    asyncio.run(_run())


# ── 6. 清空记录不动 user_facts，写审计 ────────────────────


def test_clear_thread_keeps_facts_and_audits(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "clear.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            rows = _seed_rows(
                sm,
                uid,
                "default",
                [("user", "番茄炒蛋"), ("assistant", "加糖更好吃")],
            )
            with sm.get_connection(write=True) as conn:
                conn.execute(
                    "INSERT INTO user_facts(fact, category, confidence, source) VALUES(?,?,?,?)",
                    ("用户喜欢番茄", "general", 0.8, "test"),
                )

            cleared = await c.delete(f"{API_PREFIX}/chat/default/messages", headers=headers)
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["deleted"] == len(rows)

            # 历史行已删
            with sm.get_connection() as conn:
                left = conn.execute(
                    "SELECT COUNT(*) AS n FROM chat_history WHERE character_id=?",
                    ("default",),
                ).fetchone()["n"]
                facts = conn.execute(
                    "SELECT COUNT(*) AS n FROM user_facts WHERE fact=?",
                    ("用户喜欢番茄",),
                ).fetchone()["n"]
            assert left == 0
            assert facts == 1

            # 审计落库
            with store_v18_chat._connect() as conn:  # noqa: SLF001
                row = conn.execute(
                    "SELECT action, detail FROM app_v18_chat_audit WHERE user_id=? AND action=?",
                    (uid, "clear_thread"),
                ).fetchone()
            assert row is not None
            assert "deleted=2" in row["detail"]

    asyncio.run(_run())


# ── 7. 隐藏单条后 helper 返回 ─────────────────────────────


def test_hide_single_message_helper(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sm = StructuredMemory(str(tmp_path / "hide.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers, uid = await _register(c)

            rows = _seed_rows(
                sm,
                uid,
                "default",
                [("user", "要隐藏的消息"), ("assistant", "保留的消息")],
            )
            target = str(rows[0])
            keep = str(rows[1])

            hidden = await c.delete(f"{API_PREFIX}/chat/default/messages/{target}", headers=headers)
            assert hidden.status_code == 200, hidden.text
            assert hidden.json()["hidden"] is True

            sid = f"{uid}:app:seed0001"
            hidden_ids = store_v18_chat.hidden_message_ids(uid, sid)
            assert hidden_ids == {target}
            assert keep not in hidden_ids

    asyncio.run(_run())
