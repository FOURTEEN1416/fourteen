"""核心插件：记忆系统（结构化事实 + app_v18 收藏 / 角色投影）。

优先读编排器结构化记忆句柄；句柄不可用时回落 ``store_v18_memory`` 投影表
（按 user + character 隔离的关联 / 收藏），保证测试与轻量装配下也有真实数据通路。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_memory",
    "name": "记忆系统",
    "version": "1.0.0",
    "description": "结构化事实检索 + app_v18 收藏/角色投影，按 user+character 隔离",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


def _structured_memory() -> Any:
    orch = _orch()
    if orch is None:
        return None
    mem = orch.components.get("memory") if hasattr(orch, "components") else None
    return getattr(mem, "structured_memory", None) if mem is not None else None


def _orch() -> Any:
    try:
        from api.deps import deps

        return deps.orch
    except Exception:  # noqa: BLE001
        return None


class _MemoryBridge:
    def facts(self, user_id: int, character_id: str, keyword: str, limit: int = 20) -> dict[str, Any]:
        sm = _structured_memory()
        facts: list[dict[str, Any]] = []
        source = "structured"
        if sm is not None:
            try:
                rows = sm.search_facts(keyword, user_key=str(user_id), character_id=character_id)
                for row in rows[:limit]:
                    facts.append(
                        {
                            "fact": row.get("fact"),
                            "category": row.get("category"),
                            "confidence": row.get("confidence"),
                        }
                    )
            except Exception:  # noqa: BLE001 —— 结构化检索失败回落投影表
                sm = None
        if not facts:
            source = "projection"
            try:
                from api.app_v1 import store_v18_memory as mem_store

                for memory_id in list(mem_store.scope_memory_ids(user_id, character_id))[:limit]:
                    facts.append({"fact": memory_id, "category": "scope", "confidence": None})
            except Exception:  # noqa: BLE001 —— 投影表也不可用则如实返回空
                facts = []
        return {"facts": facts, "source": source, "available": True}


def setup(ctx: Context) -> None:
    ctx.provide("memory", _MemoryBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("memory")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("memory")
    if bridge is None:
        return {"ok": False, "error": "memory_unavailable", "data": None}
    if action == "facts":
        user_id = int(params.get("user_id") or 0)
        character_id = str(params.get("character_id") or "default")
        keyword = str(params.get("keyword") or "").strip()
        limit = int(params.get("limit") or 20)
        return {"ok": True, "data": bridge.facts(user_id, character_id, keyword, limit), "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
