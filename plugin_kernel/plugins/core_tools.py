"""核心插件：工具注册表（server / client / mcp 工具清单与真实执行）。

适配器真实调用 ``agent_runtime.registry``：清单投影、server 工具真实派发。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_tools",
    "name": "工具注册表",
    "version": "1.0.0",
    "description": "暴露 agent_runtime 工具注册表：server/client/mcp 工具清单与真实执行",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}

PROVIDED = ["tools"]


class _ToolsBridge:
    def list_specs(self, user_id: int) -> list[dict[str, Any]]:
        from agent_runtime import registry

        return registry.list_specs(user_id)

    def list_mcp_servers(self, user_id: int) -> list[dict[str, Any]]:
        from agent_runtime import registry

        return registry.list_mcp_servers(user_id)

    def execute(
        self, user_id: int, character_id: str, name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        from agent_runtime import registry

        ctx_tool = {"user_id": str(user_id), "character_id": character_id}
        return registry.execute_server(ctx_tool, name, args)


def setup(ctx: Context) -> None:
    ctx.provide("tools", _ToolsBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("tools")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("tools")
    if bridge is None:
        return {"ok": False, "error": "tools_unavailable", "data": None}
    user_id = int(params.get("user_id") or 0)
    character_id = str(params.get("character_id") or "default")

    if action == "list":
        return {"ok": True, "data": {"tools": bridge.list_specs(user_id)}, "error": ""}
    if action == "mcp_servers":
        return {"ok": True, "data": {"servers": bridge.list_mcp_servers(user_id)}, "error": ""}
    if action == "execute":
        name = str(params.get("name") or "")
        if not name:
            return {"ok": False, "error": "tool_name_required", "data": None}
        args = dict(params.get("args") or {})
        return bridge.execute(user_id, character_id, name, args)
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
