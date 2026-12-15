"""登录三条硬链路：成功 / 失败 / 刷新（App 与 Web 同一账号）。

这些用例直接打真实 FastAPI 应用（create_api_app），不 mock 认证，因为
「App 登录必须与 Web 一致」是产品契约，只能用真端点验证。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.database import init_db


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _unique() -> tuple[str, str]:
    tag = uuid.uuid4().hex[:10]
    return f"appv1_{tag}", f"appv1_{tag}@example.com"


async def _register(c: httpx.AsyncClient, username: str, email: str, password: str) -> dict:
    return (
        await c.post(
            "/api/auth/register",
            json={"email": email, "username": username, "password": password, "display_name": username},
        )
    ).json()


def test_login_success_and_me():
    async def _run() -> None:
        async with await _client() as c:
            username, email = _unique()
            reg = await _register(c, username, email, "Passw0rd!123")
            assert reg["access_token"]
            # 用同一个 login 字段（用户名或邮箱）都能登，与 Web 完全一致
            for login_field in (username, email):
                r = await c.post("/api/auth/login", json={"login": login_field, "password": "Passw0rd!123"})
                assert r.status_code == 200, r.text
                data = r.json()
                assert data["token_type"] == "bearer"
                assert data["access_token"] and data["refresh_token"]
                assert data["user"]["username"] == username
                me = await c.get("/api/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"})
                assert me.status_code == 200
                assert me.json()["id"] == data["user"]["id"]

    asyncio.run(_run())


def test_login_wrong_password_is_401_without_leaking_which_field():
    async def _run() -> None:
        async with await _client() as c:
            username, email = _unique()
            await _register(c, username, email, "Passw0rd!123")
            r = await c.post("/api/auth/login", json={"login": username, "password": "wrong-password"})
            assert r.status_code == 401
            body = r.json()
            assert "Invalid login credentials" in str(body)
            # 不存在的账号与密码错误的文案必须一致，避免账号枚举
            r2 = await c.post("/api/auth/login", json={"login": f"nobody_{uuid.uuid4().hex[:8]}", "password": "x"})
            assert r2.status_code == 401
            assert r2.json()["detail"] == body["detail"]

    asyncio.run(_run())


def test_refresh_rotates_and_revokes_old_token():
    async def _run() -> None:
        async with await _client() as c:
            username, email = _unique()
            reg = await _register(c, username, email, "Passw0rd!123")
            old_refresh = reg["refresh_token"]

            r1 = await c.post("/api/auth/refresh", json={"refresh_token": old_refresh})
            assert r1.status_code == 200, r1.text
            new_access = r1.json()["access_token"]
            new_refresh = r1.json()["refresh_token"]
            assert new_refresh != old_refresh

            # 新 access 可用
            me = await c.get("/api/auth/me", headers={"Authorization": f"Bearer {new_access}"})
            assert me.status_code == 200

            # 旧 refresh 已被轮换作废（防重放）
            r2 = await c.post("/api/auth/refresh", json={"refresh_token": old_refresh})
            assert r2.status_code == 401

    asyncio.run(_run())


def test_app_login_then_bootstrap_uses_same_user():
    """App 侧真正用的链路：/api/auth/login → /api/app/v1/bootstrap，同 user_id。"""

    async def _run() -> None:
        async with await _client() as c:
            username, email = _unique()
            await _register(c, username, email, "Passw0rd!123")
            login = await c.post("/api/auth/login", json={"login": email, "password": "Passw0rd!123"})
            assert login.status_code == 200
            token = login.json()["access_token"]
            boot = await c.get("/api/app/v1/bootstrap", headers={"Authorization": f"Bearer {token}"})
            assert boot.status_code == 200, boot.text
            body = boot.json()
            assert body["user"]["id"] == login.json()["user"]["id"]
            assert body["user"]["username"] == username
            assert body["needs_consent"] in (True, False)
            assert isinstance(body["characters"], list)
            assert "features" in body and body["features"]["webrtc"] is False

    asyncio.run(_run())
