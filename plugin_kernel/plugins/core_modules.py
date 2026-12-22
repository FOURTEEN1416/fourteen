"""核心插件：插件中心 / 能力开关（agent_modules 注册表投影）。

适配器真实读取 ``agent_modules.registry`` 的内置模块清单与预留能力声明。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_modules",
    "name": "插件中心",
    "version": "1.0.0",
    "description": "暴露能力模块清单与预留能力声明（agent_modules 注册表）",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


class _ModulesBridge:
    def items(self) -> list[dict[str, Any]]:
        from agent_modules import registry

        return registry.get_registry().public_items()

    def capabilities(self) -> list[dict[str, Any]]:
        from agent_modules import registry

        return registry.get_registry().capabilities()


def setup(ctx: Context) -> None:
    ctx.provide("modules", _ModulesBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("modules")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("modules")
    if bridge is None:
        return {"ok": False, "error": "modules_unavailable", "data": None}
    if action == "list":
        return {
            "ok": True,
            "data": {"items": bridge.items(), "capabilities": bridge.capabilities()},
            "error": "",
        }
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
