"""核心插件：设备桥 / 客户端工具（App 执行的 client tools + MCP 服务器清单）。

适配器真实投影 ``agent_runtime.registry`` 中 kind=client 的工具与 MCP 服务器；
客户端工具由 App 执行并回执，本插件只暴露契约清单，不代执行敏感操作。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_device_bridge",
    "name": "设备桥",
    "version": "1.0.0",
    "description": "客户端工具清单与 MCP 服务器清单（App 执行回执）",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


class _DeviceBridge:
    def client_tools(self, user_id: int) -> list[dict[str, Any]]:
        from agent_runtime import registry

        return [spec for spec in registry.list_specs(user_id) if spec["kind"] == "client"]

    def mcps(self, user_id: int) -> list[dict[str, Any]]:
        from agent_runtime import registry

        return registry.list_mcp_servers(user_id)


def setup(ctx: Context) -> None:
    ctx.provide("device_bridge", _DeviceBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("device_bridge")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("device_bridge")
    if bridge is None:
        return {"ok": False, "error": "device_bridge_unavailable", "data": None}
    user_id = int(params.get("user_id") or 0)
    if action == "client_tools":
        return {"ok": True, "data": {"tools": bridge.client_tools(user_id)}, "error": ""}
    if action == "mcps":
        return {"ok": True, "data": {"servers": bridge.mcps(user_id)}, "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
