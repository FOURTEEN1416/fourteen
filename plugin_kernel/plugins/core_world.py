"""核心插件：世界 / 生活账本（world.service 只读视图）。

适配器真实读取世界账本：此刻视图、上下文段、生活视图、关系网。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_world",
    "name": "世界账本",
    "version": "1.0.0",
    "description": "世界状态 / 生活视图 / 关系网只读投影，按 user+character 隔离",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


class _WorldBridge:
    def now(self, user_id: int, character_id: str) -> dict[str, Any]:
        from world import service as ws

        return {
            "view": ws.now_view(user_id, character_id),
            "prompt_block": ws.prompt_block(user_id, character_id),
            "available": True,
        }

    def life(self, user_id: int, character_id: str) -> dict[str, Any]:
        from world import service as ws

        return {
            "life": ws.life_view(user_id, character_id),
            "relations": ws.relation_web(user_id, character_id),
            "available": True,
        }


def setup(ctx: Context) -> None:
    ctx.provide("world", _WorldBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("world")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("world")
    if bridge is None:
        return {"ok": False, "error": "world_unavailable", "data": None}
    user_id = int(params.get("user_id") or 0)
    character_id = str(params.get("character_id") or "default")
    if action == "now":
        return {"ok": True, "data": bridge.now(user_id, character_id), "error": ""}
    if action == "life":
        return {"ok": True, "data": bridge.life(user_id, character_id), "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
