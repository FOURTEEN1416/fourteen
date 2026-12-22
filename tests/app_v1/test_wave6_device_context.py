"""Wave6 手机状态后端与设备上下文提示块（2.0.0）。

覆盖：
1. 偏好开关 PUT/GET，按 user + device 隔离；
2. 上下文上报：consent 为 false 的分区丢弃不落库；位置只存城市 + 两位小数粗化；
   使用情况只存摘要 top N；
3. 跨用户隔离：B 读不到 A 的设备上下文；
4. 提示块：不同上下文块真变化；consent=false 分区不出现；精确坐标不进块。
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, store_device
from api.database import init_db
from orchestrator.device_context import device_context_block


async def _consented(client: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": f"w6_{tag}@example.com",
            "username": f"w6_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"w6_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await client.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


@pytest.fixture
async def client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ── 偏好 ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_preferences_put_get_and_isolation(client: httpx.AsyncClient) -> None:
    a = await _consented(client)
    b = await _consented(client)

    r = await client.put(
        f"{API_PREFIX}/device/preferences",
        headers=a,
        json={"device_id": "dev-A", "consent": {"battery": True, "location": False, "usage": True}},
    )
    assert r.status_code == 200, r.text
    prefs = r.json()["consent"]
    assert prefs == {"battery": True, "location": False, "usage": True}

    r = await client.get(f"{API_PREFIX}/device/preferences?device_id=dev-A", headers=a)
    assert r.status_code == 200
    assert r.json()["consent"]["location"] is False

    # B 读 A 的设备：偏好回落默认，不串扰。
    r = await client.get(f"{API_PREFIX}/device/preferences?device_id=dev-A", headers=b)
    assert r.status_code == 200
    assert r.json()["consent"] == {"battery": True, "location": True, "usage": True}


# ── 上下文上报与同意边界 ──────────────────────────────────────


@pytest.mark.asyncio
async def test_context_consent_false_partition_dropped(client: httpx.AsyncClient) -> None:
    a = await _consented(client)
    body = {
        "device_id": "dev-C",
        "platform": "android",
        "consent": {"battery": True, "location": False, "usage": False},
        "battery": {"level": 23, "charging": False, "temperature_c": 31.5},
        "location": {"lat": 25.0389, "lon": 102.7183, "city": "昆明"},
        "usage": {"window_minutes": 30, "total_minutes": 18,
                  "top_apps": [{"package": "com.tencent.mm", "label": "微信",
                                "minutes": 12, "launches": 3}]},
        "screen_on": True,
        "network": "wifi",
        "collected_at": 1_700_000_000,
    }
    r = await client.post(f"{API_PREFIX}/device/context", headers=a, json=body)
    assert r.status_code == 200, r.text

    r = await client.get(f"{API_PREFIX}/device/context?device_id=dev-C", headers=a)
    assert r.status_code == 200
    ctx = r.json()["context"]
    assert ctx["battery"] == {"level": 23, "charging": False, "temperature_c": 31.5}
    # location / usage 同意为 false：分区不落库。
    assert ctx["location"] is None
    assert ctx["usage"] is None
    assert ctx["screen_on"] is True and ctx["network"] == "wifi"


@pytest.mark.asyncio
async def test_location_coarsened_and_usage_top_n(client: httpx.AsyncClient) -> None:
    a = await _consented(client)
    apps = [
        {"package": f"pkg.{i}", "label": f"应用{i}", "minutes": i, "launches": i}
        for i in range(8)
    ]
    body = {
        "device_id": "dev-D",
        "platform": "android",
        "consent": {"battery": True, "location": True, "usage": True},
        "battery": {"level": 88, "charging": True},
        "location": {"lat": 25.0389123, "lon": 102.7183456, "city": "昆明"},
        "usage": {"window_minutes": 60, "total_minutes": 40, "top_apps": apps},
        "screen_on": False,
        "network": "4g",
        "collected_at": 1_700_000_000,
    }
    r = await client.post(f"{API_PREFIX}/device/context", headers=a, json=body)
    assert r.status_code == 200, r.text

    r = await client.get(f"{API_PREFIX}/device/context?device_id=dev-D", headers=a)
    assert r.status_code == 200
    ctx = r.json()["context"]
    assert ctx is not None
    loc = ctx["location"]
    assert loc["city"] == "昆明"
    # 两位小数粗化，不存精确坐标。
    assert loc["lat"] == round(25.0389123, 2)
    assert loc["lon"] == round(102.7183456, 2)
    assert "25.0389" not in str(loc)
    usage = ctx["usage"]
    assert usage["total_minutes"] == 40
    assert len(usage["top_apps"]) == store_device._USAGE_TOP_N


@pytest.mark.asyncio
async def test_context_user_isolation(client: httpx.AsyncClient) -> None:
    a = await _consented(client)
    b = await _consented(client)
    body = {
        "device_id": "dev-E",
        "platform": "android",
        "consent": {"battery": True, "location": True, "usage": True},
        "battery": {"level": 50, "charging": False},
        "location": {"lat": 25.0, "lon": 102.7, "city": "昆明"},
        "usage": {"window_minutes": 20, "total_minutes": 10, "top_apps": []},
        "screen_on": True,
        "network": "wifi",
        "collected_at": 1_700_000_000,
    }
    ra = await client.post(f"{API_PREFIX}/device/context", headers=a, json=body)
    assert ra.status_code == 200, ra.text

    rb = await client.get(f"{API_PREFIX}/device/context?device_id=dev-E", headers=b)
    assert rb.status_code == 200
    assert rb.json()["context"] is None


# ── 提示块 ──────────────────────────────────────────────────


def test_device_block_differs_by_context_and_hides_consent_false() -> None:
    store_device.save_context(
        91, "block-1", platform="android",
        battery={"level": 15, "charging": False},
        location={"city": "昆明", "lat": 25.04, "lon": 102.72},
        usage={"window_minutes": 30, "total_minutes": 12,
               "top_apps": [{"package": "com.tencent.mm", "label": "微信",
                             "minutes": 12, "launches": 2}]},
        screen_on=True, network="wifi", collected_at=1_700_000_000,
    )
    store_device.save_context(
        92, "block-2", platform="android",
        battery={"level": 90, "charging": True},
        location=None, usage=None,
        screen_on=False, network="4g", collected_at=1_700_000_000,
    )
    store_device.save_prefs(92, "block-2", {"battery": True, "location": False, "usage": False})

    block_low = device_context_block(91)
    block_high = device_context_block(92)
    assert block_low and block_high
    # 两块内容真不同。
    assert block_low != block_high
    assert "15%" in block_low and "偏低" in block_low
    assert "90%" in block_high and "正在充电" in block_high
    # block-2 位置 / 使用同意为 false：不出现城市与应用摘要。
    assert "昆明" not in block_high
    assert "微信" not in block_high
    # 精确坐标永不进提示块。
    assert "25.0389" not in block_low and "102.7183" not in block_low
