"""核心插件：来源 / 工具状态 UI 卡契约。

产出 SSE / UI 事件描述契约（来源卡、工具状态卡），供后续 App 消费；本插件不改 App，
只在内核侧固化事件名与字段集。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_ui_contract",
    "name": "UI 事件契约",
    "version": "1.0.0",
    "description": "来源卡片 / 工具状态卡的 SSE/UI 事件契约描述",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}

CONTRACTS: list[dict[str, Any]] = [
    {
        "event": "ui:source_card",
        "title": "来源卡片",
        "fields": ["source", "source_id", "confidence", "ts"],
        "description": "知识 / 记忆检索结果来源卡片",
    },
    {
        "event": "ui:tool_status",
        "title": "工具状态",
        "fields": ["tool", "status", "detail", "ts"],
        "description": "工具调用进行中 / 成功 / 失败状态卡",
    },
]


def setup(ctx: Context) -> None:
    ctx.provide("ui_contract", CONTRACTS)


def dispose(ctx: Context) -> None:
    ctx.retract("ui_contract")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    contracts = ctx.get("ui_contract")
    if action == "contracts":
        return {"ok": True, "data": {"contracts": contracts}, "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
