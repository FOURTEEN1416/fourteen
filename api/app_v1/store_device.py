"""手机状态偏好与最近上下文持久化（app_v1 共享 sqlite，user_id + device_id 隔离）。

同意边界由路由层先过滤：``consent`` 为 false 的分区不落库；位置只存城市与
两位小数粗化坐标，使用情况只存摘要 top N。本模块只做读写与轻量规整。
"""

from __future__ import annotations

import json
import time
from typing import Any

from api.app_v1 import store

# 上下文视为新鲜的最大秒数；超过则 GET 带 stale 标识。
CONTEXT_STALE_SECONDS = 1800
_USAGE_TOP_N = 5


def _bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    return bool(value)


def save_prefs(user_id: int, device_id: str, consent: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time())
    battery = 1 if _bool(consent.get("battery"), True) else 0
    location = 1 if _bool(consent.get("location"), True) else 0
    usage = 1 if _bool(consent.get("usage"), True) else 0
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO app_device_prefs(user_id,device_id,battery,location,usage,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,device_id) DO UPDATE SET "
            "battery=excluded.battery, location=excluded.location, usage=excluded.usage, "
            "updated_at=excluded.updated_at",
            (user_id, device_id, battery, location, usage, now),
        )
    return get_prefs(user_id, device_id)


def get_prefs(user_id: int, device_id: str) -> dict[str, Any]:
    with store.connect() as conn:
        row = conn.execute(
            "SELECT battery,location,usage FROM app_device_prefs "
            "WHERE user_id=? AND device_id=?",
            (user_id, device_id),
        ).fetchone()
    if row is None:
        return {"battery": True, "location": True, "usage": True}
    return {
        "battery": bool(row["battery"]),
        "location": bool(row["location"]),
        "usage": bool(row["usage"]),
    }


def coerce_location(location: dict[str, Any] | None) -> dict[str, Any] | None:
    """只保留城市与两位小数粗化坐标；丢弃精确经纬度。"""
    if not isinstance(location, dict):
        return None
    city = str(location.get("city") or "").strip()
    lat = location.get("lat")
    lon = location.get("lon")
    out: dict[str, Any] = {}
    if city:
        out["city"] = city
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        out["lat"] = round(float(lat), 2)
        out["lon"] = round(float(lon), 2)
    return out or None


def coerce_usage(usage: dict[str, Any] | None) -> dict[str, Any] | None:
    """只存摘要：总时长 + top N 应用（包名 / 标签 / 时长 / 启动次数）。"""
    if not isinstance(usage, dict):
        return None
    apps = usage.get("top_apps") or []
    if not isinstance(apps, list):
        apps = []
    trimmed: list[dict[str, Any]] = []
    for app in apps[:_USAGE_TOP_N]:
        if not isinstance(app, dict):
            continue
        trimmed.append(
            {
                "package": str(app.get("package") or ""),
                "label": str(app.get("label") or ""),
                "minutes": int(app.get("minutes") or 0),
                "launches": int(app.get("launches") or 0),
            }
        )
    total = usage.get("total_minutes")
    out: dict[str, Any] = {"top_apps": trimmed}
    if isinstance(total, (int, float)):
        out["total_minutes"] = int(total)
    window = usage.get("window_minutes")
    if isinstance(window, (int, float)):
        out["window_minutes"] = int(window)
    return out


def save_context(
    user_id: int,
    device_id: str,
    *,
    platform: str,
    battery: dict[str, Any] | None,
    location: dict[str, Any] | None,
    usage: dict[str, Any] | None,
    screen_on: bool | None,
    network: str | None,
    collected_at: int,
) -> dict[str, Any]:
    now = int(time.time())
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO app_device_context(user_id,device_id,platform,battery_json,"
            "location_json,usage_json,screen_on,network,collected_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,device_id) DO UPDATE SET "
            "platform=excluded.platform, battery_json=excluded.battery_json, "
            "location_json=excluded.location_json, usage_json=excluded.usage_json, "
            "screen_on=excluded.screen_on, network=excluded.network, "
            "collected_at=excluded.collected_at, updated_at=excluded.updated_at",
            (
                user_id,
                device_id,
                platform,
                json.dumps(battery, ensure_ascii=False) if battery is not None else "null",
                json.dumps(location, ensure_ascii=False) if location is not None else "null",
                json.dumps(usage, ensure_ascii=False) if usage is not None else "null",
                None if screen_on is None else (1 if screen_on else 0),
                str(network or ""),
                int(collected_at or now),
                now,
            ),
        )
    return get_context(user_id, device_id) or {}


def list_contexts(user_id: int) -> list[dict[str, Any]]:
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT platform,battery_json,location_json,usage_json,screen_on,network,"
            "collected_at,updated_at,device_id FROM app_device_context "
            "WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        ctx = get_context(user_id, row["device_id"])
        if ctx is not None:
            out.append(ctx)
    return out


def latest_context(user_id: int) -> dict[str, Any] | None:
    rows = list_contexts(user_id)
    return rows[0] if rows else None


def get_context(user_id: int, device_id: str) -> dict[str, Any] | None:
    with store.connect() as conn:
        row = conn.execute(
            "SELECT platform,battery_json,location_json,usage_json,screen_on,network,"
            "collected_at,updated_at FROM app_device_context "
            "WHERE user_id=? AND device_id=?",
            (user_id, device_id),
        ).fetchone()
    if row is None:
        return None

    def _load(raw: str) -> Any:
        try:
            return json.loads(raw) if raw and raw != "null" else None
        except (TypeError, ValueError):
            return None

    collected_at = int(row["collected_at"] or 0)
    stale = (int(time.time()) - collected_at) > CONTEXT_STALE_SECONDS
    return {
        "device_id": device_id,
        "platform": row["platform"],
        "battery": _load(row["battery_json"]),
        "location": _load(row["location_json"]),
        "usage": _load(row["usage_json"]),
        "screen_on": None if row["screen_on"] is None else bool(row["screen_on"]),
        "network": row["network"],
        "collected_at": collected_at,
        "stale": stale,
    }
