"""手机状态后端：偏好开关与最近设备上下文（按 user_id + device_id 隔离）。

- ``PUT /device/preferences``：落三类分区的同意开关；
- ``POST /device/context``：上报电量 / 位置 / 使用情况，consent 为 false 的分区
  直接丢弃不落库；位置只存城市与两位小数粗化坐标，使用情况只存摘要 top N；
- ``GET``：读取最近一条与当前同意开关，过期带 ``stale`` 标识。

前缀由 ``router.py`` 统一挂在 ``/api/app/v1``。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from api.app_v1 import deps, store_device
from api.app_v1.contracts import ERR_INPUT, AppError

router = APIRouter(tags=["app-v1-device"])


# ── 请求体 ──────────────────────────────────────────────────


class ConsentBody(BaseModel):
    battery: bool | None = True
    location: bool | None = True
    usage: bool | None = True


class PreferencesBody(BaseModel):
    device_id: str
    consent: ConsentBody


class BatteryBody(BaseModel):
    level: int | None = None
    charging: bool | None = None
    temperature_c: float | None = None


class LocationBody(BaseModel):
    lat: float | None = None
    lon: float | None = None
    city: str | None = None


class UsageAppBody(BaseModel):
    package: str
    label: str | None = None
    minutes: int = 0
    launches: int = 0


class UsageBody(BaseModel):
    window_minutes: int = 0
    total_minutes: int = 0
    top_apps: list[UsageAppBody] = []


class DeviceContextBody(BaseModel):
    device_id: str
    platform: str = ""
    consent: ConsentBody
    battery: BatteryBody | None = None
    location: LocationBody | None = None
    usage: UsageBody | None = None
    screen_on: bool | None = None
    network: str | None = None
    collected_at: int | None = None


# ── 偏好 ─────────────────────────────────────────────────────


@router.put("/device/preferences")
async def put_preferences(
    body: PreferencesBody,
    user: Any = Depends(deps.require_consent),
) -> dict[str, Any]:
    if not body.device_id.strip():
        raise AppError(ERR_INPUT, "device_id 不能为空", retryable=False)
    prefs = store_device.save_prefs(
        int(user.id), body.device_id.strip(), body.consent.model_dump()
    )
    return {"ok": True, "saved": True, "consent": prefs, "updated_at": int(time.time())}


@router.get("/device/preferences")
async def get_preferences(
    device_id: str = Query(...),
    user: Any = Depends(deps.current_user),
) -> dict[str, Any]:
    return {
        "ok": True,
        "consent": store_device.get_prefs(int(user.id), device_id.strip()),
    }


# ── 设备上下文 ────────────────────────────────────────────────


@router.post("/device/context")
async def post_context(
    body: DeviceContextBody,
    user: Any = Depends(deps.require_consent),
) -> dict[str, Any]:
    if not body.device_id.strip():
        raise AppError(ERR_INPUT, "device_id 不能为空", retryable=False)
    consent = body.consent.model_dump()

    battery: dict[str, Any] | None = None
    if body.battery is not None and consent.get("battery"):
        battery = body.battery.model_dump()
        level = battery.get("level")
        if isinstance(level, (int, float)):
            battery["level"] = max(0, min(100, int(level)))

    location: dict[str, Any] | None = None
    if body.location is not None and consent.get("location"):
        location = store_device.coerce_location(body.location.model_dump())

    usage: dict[str, Any] | None = None
    if body.usage is not None and consent.get("usage"):
        usage = store_device.coerce_usage(body.usage.model_dump())

    store_device.save_context(
        int(user.id),
        body.device_id.strip(),
        platform=body.platform,
        battery=battery,
        location=location,
        usage=usage,
        screen_on=body.screen_on,
        network=body.network,
        collected_at=body.collected_at or int(time.time()),
    )
    return {"ok": True, "saved": True, "updated_at": int(time.time())}


@router.get("/device/context")
async def get_context(
    device_id: str = Query(...),
    user: Any = Depends(deps.current_user),
) -> dict[str, Any]:
    uid = int(user.id)
    ctx = store_device.get_context(uid, device_id.strip())
    prefs = store_device.get_prefs(uid, device_id.strip())
    return {"ok": True, "context": ctx, "consent": prefs}
