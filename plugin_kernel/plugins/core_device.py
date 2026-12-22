"""核心插件：设备上下文（store_device 最近上报与偏好）。

适配器真实读取设备状态存储：最近一条上下文、上下文列表、偏好开关。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_device",
    "name": "设备上下文",
    "version": "1.0.0",
    "description": "手机状态上下文：最近上报、上下文列表、同意偏好，按 user 隔离",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


class _DeviceBridge:
    def latest(self, user_id: int) -> dict[str, Any]:
        from api.app_v1 import store_device

        context = store_device.latest_context(user_id)
        return {"context": context, "available": True}

    def contexts(self, user_id: int) -> dict[str, Any]:
        from api.app_v1 import store_device

        return {"contexts": store_device.list_contexts(user_id), "available": True}


def setup(ctx: Context) -> None:
    ctx.provide("device", _DeviceBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("device")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("device")
    if bridge is None:
        return {"ok": False, "error": "device_unavailable", "data": None}
    user_id = int(params.get("user_id") or 0)
    if action == "latest":
        return {"ok": True, "data": bridge.latest(user_id), "error": ""}
    if action == "contexts":
        return {"ok": True, "data": bridge.contexts(user_id), "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
