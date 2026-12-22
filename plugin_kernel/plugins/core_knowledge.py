"""核心插件：知识检索（character knowledge service，含 Rust scorer 分支）。

适配器真实调用 ``CharacterKnowledgeService.search``；检索失败由内核 capability
兜底返回错误，不编造知识条目。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_knowledge",
    "name": "知识检索",
    "version": "1.0.0",
    "description": "角色知识库检索（BM25/Rust scorer 分支），按角色隔离",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


class _KnowledgeBridge:
    def search(self, character_id: str, query: str, top_k: int = 3) -> dict[str, Any]:
        from shisi.knowledge.character_knowledge_service import get_knowledge_service

        svc = get_knowledge_service()
        result = svc.search(character_id, query, top_k=top_k)
        chunks = [
            {"content": c.content, "source": c.source, "source_id": c.source_id}
            for c in result.chunks[:top_k]
        ]
        return {"chunks": chunks, "available": True}


def setup(ctx: Context) -> None:
    ctx.provide("knowledge", _KnowledgeBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("knowledge")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("knowledge")
    if bridge is None:
        return {"ok": False, "error": "knowledge_unavailable", "data": None}
    if action == "search":
        character_id = str(params.get("character_id") or "default")
        query = str(params.get("query") or "").strip()
        top_k = int(params.get("top_k") or 3)
        if not query:
            return {"ok": False, "error": "query_required", "data": None}
        return {"ok": True, "data": bridge.search(character_id, query, top_k), "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
