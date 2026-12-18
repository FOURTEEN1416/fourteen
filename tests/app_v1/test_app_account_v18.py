"""1.8.0 账号自服务 BFF 测试（P0-1）。

覆盖：
- 改密成功后旧密码失效；旧密码错误返回 App 信封；
- 邀请码注册 / 开放注册两条路径；无效邀请码、重复账号信封；
- 同意状态读取、撤回、重新同意往返；
- 注销受理回执字段（与 `api.lifecycle.self_service_delete` 一致）；
- 导出清单分区计数与聊天分页；
- 设备列表、当前设备标记与单设备注销。

不联网、不打真实 LLM；结构化记忆落临时 sqlite，不碰 data/ 真实库。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_account_v18, routes_identity, routes_sync_v18
from api.database import InviteCode, init_db
from shisi.memory.legacy.structured_memory import StructuredMemory

UTC = timezone.utc


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_account_v18.router, prefix=API_PREFIX)
    app.include_router(routes_sync_v18.router, prefix=API_PREFIX)
    app.include_router(routes_identity.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register_bff(
    client: httpx.AsyncClient,
    *,
    invite_code: str | None = None,
    password: str = "Passw0rd!123",
) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    payload: dict[str, Any] = {
        "login": f"acct_{tag}@example.com",
        "username": f"acct_{tag}",
        "password": password,
        "display_name": f"acct_{tag}",
    }
    if invite_code is not None:
        payload["invite_code"] = invite_code
    r = await client.post(f"{API_PREFIX}/account/register", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


async def _make_invite_code() -> str:
    from api.database import _async_session

    code = uuid.uuid4().hex[:8]
    async with _async_session() as db:
        db.add(
            InviteCode(
                code=code,
                created_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
        )
        await db.commit()
    return code


# ── 改密 ──────────────────────────────────────────────


def test_change_password_success_then_old_password_fails() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            token = reg["access_token"]
            uid = int(reg["user"]["id"])

            ok = await c.post(
                f"{API_PREFIX}/account/password",
                headers=_auth(token),
                json={"old_password": "Passw0rd!123", "new_password": "NewPassw0rd!456"},
            )
            assert ok.status_code == 200, ok.text

            # 新密码可登录；旧密码 401
            login_new = await c.post(
                "/api/auth/login",
                json={"login": reg["user"]["username"], "password": "NewPassw0rd!456"},
            )
            assert login_new.status_code == 200, login_new.text
            login_old = await c.post(
                "/api/auth/login",
                json={"login": reg["user"]["username"], "password": "Passw0rd!123"},
            )
            assert login_old.status_code == 401

            # 改密后旧 access 被撤销
            me = await c.get("/api/auth/me", headers=_auth(token))
            assert me.status_code == 401

            # 账号仍在库里
            from api.database import User

            async with _session() as db:
                user = await db.get(User, uid)
                assert user is not None

    asyncio.run(_run())


def test_change_password_wrong_old_returns_input_envelope() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            r = await c.post(
                f"{API_PREFIX}/account/password",
                headers=_auth(reg["access_token"]),
                json={"old_password": "wrong-old-pass", "new_password": "AnotherPass!789"},
            )
            assert r.status_code == 422, r.text
            envelope = r.json()
            assert envelope["error_code"] == "APP_INVALID_INPUT"
            assert envelope["retryable"] is False

    asyncio.run(_run())


# ── 注册 ──────────────────────────────────────────────


def test_register_with_invite_code() -> None:
    async def _run() -> None:
        async with await _client() as c:
            code = await _make_invite_code()
            reg = await _register_bff(c, invite_code=code)
            assert reg["access_token"]
            assert reg["user"]["is_verified"] is True
            assert reg["needs_consent"] is True

            from api.database import InviteCode

            async with _session() as db:
                invite = await db.get(InviteCode, code)
                assert invite is not None
                assert invite.used_by == reg["user"]["id"]

    asyncio.run(_run())


def test_register_open_without_invite_code() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            assert reg["access_token"]
            # 开放注册口径：未走邀请码，is_verified 为 False（与 /api/auth/register 一致）
            assert reg["user"]["is_verified"] is False

    asyncio.run(_run())


def test_register_invalid_invite_and_duplicate_envelope() -> None:
    async def _run() -> None:
        async with await _client() as c:
            # 无效邀请码
            bad = await c.post(
                f"{API_PREFIX}/account/register",
                json={
                    "login": f"dup_{uuid.uuid4().hex[:8]}@example.com",
                    "username": f"dup_{uuid.uuid4().hex[:8]}",
                    "password": "Passw0rd!123",
                    "invite_code": "not-a-real-code",
                },
            )
            assert bad.status_code == 422, bad.text
            assert bad.json()["error_code"] == "APP_INVALID_INPUT"

            # 重复邮箱
            reg = await _register_bff(c)
            dup = await c.post(
                f"{API_PREFIX}/account/register",
                json={
                    "login": reg["user"]["email"],
                    "username": f"other_{uuid.uuid4().hex[:8]}",
                    "password": "Passw0rd!123",
                },
            )
            assert dup.status_code == 400, dup.text
            assert dup.json()["error_code"] == "APP_DUPLICATE"

    asyncio.run(_run())


# ── 协议同意 ────────────────────────────────────────────


def test_consent_withdraw_and_reconsent_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            headers = _auth(reg["access_token"])

            # 新用户：未同意
            status = await c.get(f"{API_PREFIX}/account/consent", headers=headers)
            assert status.status_code == 200, status.text
            body = status.json()
            assert body["agreed"] is False
            assert body["agreement_version"] == "1.0.0"
            assert body["agreed_at"] is None

            # 同意（转记到上游协议表）
            accept = await c.post(
                f"{API_PREFIX}/me/consent",
                headers=headers,
                json={"agreement_version": "1.0.0"},
            )
            assert accept.status_code == 200, accept.text
            status2 = await c.get(f"{API_PREFIX}/account/consent", headers=headers)
            body2 = status2.json()
            assert body2["agreed"] is True
            assert body2["agreed_at"] is not None

            # 撤回
            withdraw = await c.delete(f"{API_PREFIX}/account/consent", headers=headers)
            assert withdraw.status_code == 200, withdraw.text
            assert withdraw.json()["status"] == "withdrawn"
            status3 = await c.get(f"{API_PREFIX}/account/consent", headers=headers)
            assert status3.json()["agreed"] is False

            # 重新同意可用
            accept2 = await c.post(
                f"{API_PREFIX}/me/consent",
                headers=headers,
                json={"agreement_version": "1.0.0"},
            )
            assert accept2.status_code == 200, accept2.text
            status4 = await c.get(f"{API_PREFIX}/account/consent", headers=headers)
            assert status4.json()["agreed"] is True

    asyncio.run(_run())


# ── 注销 ──────────────────────────────────────────────


def test_delete_account_acknowledgement_fields() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            uid = int(reg["user"]["id"])

            # 空确认文案 → 422
            empty = await c.request(
                "DELETE",
                f"{API_PREFIX}/account",
                headers=_auth(reg["access_token"]),
                json={"confirm_text": "   "},
            )
            assert empty.status_code == 422, empty.text

            # 受理回执字段照抄 lifecycle._public_job
            ack = await c.request(
                "DELETE",
                f"{API_PREFIX}/account",
                headers=_auth(reg["access_token"]),
                json={"confirm_text": "注销我的账号"},
            )
            assert ack.status_code == 200, ack.text
            body = ack.json()
            assert set(body.keys()) == {"job_id", "user_id", "status", "completed", "steps"}
            assert str(body["job_id"]).startswith("acct-")
            assert body["user_id"] == uid
            assert body["status"] in {"queued", "completed", "failed"}
            assert isinstance(body["completed"], bool)
            assert isinstance(body["steps"], dict)

    asyncio.run(_run())


# ── 数据导出 ────────────────────────────────────────────


def test_export_manifest_and_chat_pagination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "mem.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                reg = await _register_bff(c)
                headers = _auth(reg["access_token"])
                uid = int(reg["user"]["id"])
                session_key = f"{uid}:app"

                # 注入 5 条聊天记录到临时结构化记忆
                with sm.get_connection() as conn:
                    for i in range(5):
                        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
                        conn.execute(
                            "INSERT INTO chat_history(role, content, emotion_tag, session_id, "
                            "character_id, user_key, turn_id, importance, channel, created_at) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (
                                "user" if i % 2 == 0 else "assistant",
                                f"导出消息 {i}",
                                "",
                                session_key,
                                "default",
                                f"{uid}:app",
                                f"turn-{i}",
                                0.0,
                                "app",
                                ts,
                            ),
                        )

                from api import lifecycle

                monkeypatch.setattr(lifecycle, "_export_sm", lambda _sm, _db: sm)

                manifest = await c.get(f"{API_PREFIX}/account/export", headers=headers)
                assert manifest.status_code == 200, manifest.text
                mbody = manifest.json()
                assert isinstance(mbody["sections"], list)
                chats = next(s for s in mbody["sections"] if s["key"] == "chats")
                assert chats["count"] == 5
                assert chats["name"] == "聊天记录"
                assert isinstance(mbody["generated_at"], str)
                assert session_key in mbody["session_keys"]

                # 第一页：limit=2
                page1 = await c.get(
                    f"{API_PREFIX}/account/export/chat",
                    headers=headers,
                    params={"session_key": session_key, "limit": 2},
                )
                assert page1.status_code == 200, page1.text
                p1 = page1.json()
                assert len(p1["messages"]) == 2
                first = p1["messages"][0]
                assert {"message_id", "role", "created_at", "content"} <= set(first.keys())
                assert first["content"].startswith("导出消息")
                assert p1["next_cursor"] is not None

                # 第二页：cursor 翻到剩余 3 条
                page2 = await c.get(
                    f"{API_PREFIX}/account/export/chat",
                    headers=headers,
                    params={
                        "session_key": session_key,
                        "cursor": p1["next_cursor"],
                        "limit": 2,
                    },
                )
                p2 = page2.json()
                assert len(p2["messages"]) == 2
                ids1 = {m["message_id"] for m in p1["messages"]}
                ids2 = {m["message_id"] for m in p2["messages"]}
                assert ids1.isdisjoint(ids2)

                # 不属于本账号的会话键 → 404 信封
                forbidden = await c.get(
                    f"{API_PREFIX}/account/export/chat",
                    headers=headers,
                    params={"session_key": "99999:app"},
                )
                assert forbidden.status_code == 404, forbidden.text

        asyncio.run(_run())
    finally:
        sm.close()


# ── 设备 ──────────────────────────────────────────────


def test_devices_list_current_mark_and_remove() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register_bff(c)
            headers = _auth(reg["access_token"])

            body = {
                "device_id": "device_alpha_0001",
                "platform": "android",
                "push_token": "tok-alpha",
                "app_version": "1.8.0",
                "model": "Pixel",
            }
            posted = await c.post(f"{API_PREFIX}/devices", headers=headers, json=body)
            assert posted.status_code == 200, posted.text

            # 带 X-Device-Id：命中当前设备
            listed = await c.get(
                f"{API_PREFIX}/devices",
                headers={**headers, "X-Device-Id": "device_alpha_0001"},
            )
            assert listed.status_code == 200, listed.text
            lbody = listed.json()
            assert len(lbody["items"]) == 1
            assert lbody["current_device_id"] == "device_alpha_0001"
            item = lbody["items"][0]
            assert set(item.keys()) == {"device_id", "platform", "last_seen", "app_version"}
            assert isinstance(item["last_seen"], int) and item["last_seen"] > 0

            # 注销单台设备
            removed = await c.delete(
                f"{API_PREFIX}/devices/device_alpha_0001", headers=headers
            )
            assert removed.status_code == 200, removed.text
            assert removed.json()["deleted"] is True

            listed2 = await c.get(f"{API_PREFIX}/devices", headers=headers)
            assert listed2.json()["items"] == []
            assert listed2.json()["current_device_id"] is None

    asyncio.run(_run())


# ── 辅助 ──────────────────────────────────────────────


def _session():
    from api.database import _async_session

    return _async_session()
