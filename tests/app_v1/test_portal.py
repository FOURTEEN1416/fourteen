"""门户配置与设备列表契约测试（GET /portal/config、GET /devices）。

覆盖：
- 配置返回版本门、公告、能力开关与真实服务器时间；env 可覆盖最小版本/公告，缺省回落默认值；
- 设备注册后进入列表，字段齐全；重复注册刷新 last_seen 并回写版本；
- 设备列表按账号隔离，看不到他人设备。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.database import init_db

_EXPECTED_FEATURE_KEYS = {"voice", "group", "moments", "modules", "calls", "push"}


@pytest.fixture
async def client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    payload = {
        "email": f"portal_{tag}@example.com",
        "username": f"portal_{tag}",
        "password": "Passw0rd!123",
        "display_name": f"u{tag}",
    }
    r = await client.post("/api/auth/register", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


async def test_portal_config_version_gate_features_and_notice(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = await _register(client)

    # env 覆盖：最小版本与公告来自 APP_MIN_VERSION / APP_NOTICE
    monkeypatch.setenv("APP_MIN_VERSION", "1.0.9")
    monkeypatch.setenv("APP_NOTICE", "维护公告")
    resp = await client.get(
        "/api/app/v1/portal/config", headers=_auth(reg["access_token"])
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["server_name"] == "她的服务器"
    assert body["min_app_version"] == "1.0.9"
    assert body["latest_app_version"] == "1.8.0"
    assert body["force_update"] is False
    assert body["notice"] == "维护公告"
    assert isinstance(body["server_time"], int) and body["server_time"] > 0

    features = body["features"]
    assert set(features.keys()) == _EXPECTED_FEATURE_KEYS
    for value in features.values():
        assert isinstance(value, bool)
    # 未配置推送凭证时 push 必须为 False，不得硬编码 true
    assert features["push"] is False

    # env 缺省：回落默认版本与空公告
    monkeypatch.delenv("APP_MIN_VERSION", raising=False)
    monkeypatch.delenv("APP_NOTICE", raising=False)
    resp2 = await client.get(
        "/api/app/v1/portal/config", headers=_auth(reg["access_token"])
    )
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["min_app_version"] == "1.1.0"
    assert resp2.json()["notice"] == ""


async def test_devices_list_reflects_registration_and_isolated(
    client: httpx.AsyncClient,
) -> None:
    reg_a = await _register(client)
    token_a = reg_a["access_token"]

    body_a = {
        "device_id": "device_alpha_0001",
        "platform": "android",
        "push_token": "tok-alpha",
        "app_version": "1.1.0",
        "model": "Pixel",
    }
    post = await client.post(
        "/api/app/v1/devices", headers=_auth(token_a), json=body_a
    )
    assert post.status_code == 200, post.text

    listed = await client.get(
        "/api/app/v1/devices", headers=_auth(token_a)
    )
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert set(item.keys()) == {"device_id", "platform", "last_seen", "app_version"}
    assert item["device_id"] == "device_alpha_0001"
    assert item["platform"] == "android"
    assert item["app_version"] == "1.1.0"
    assert isinstance(item["last_seen"], int) and item["last_seen"] > 0

    # 重复注册：刷新 last_seen，回写新版本，不新增行
    body_a["app_version"] = "1.1.1"
    first_seen = item["last_seen"]
    await client.post("/api/app/v1/devices", headers=_auth(token_a), json=body_a)
    listed2 = await client.get(
        "/api/app/v1/devices", headers=_auth(token_a)
    )
    items2 = listed2.json()["items"]
    assert len(items2) == 1
    assert items2[0]["app_version"] == "1.1.1"
    assert items2[0]["last_seen"] >= first_seen

    # 另一账号看不到 A 的设备
    reg_b = await _register(client)
    listed_b = await client.get(
        "/api/app/v1/devices", headers=_auth(reg_b["access_token"])
    )
    assert listed_b.status_code == 200, listed_b.text
    assert listed_b.json()["items"] == []
