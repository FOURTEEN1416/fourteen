"""核心插件：LLM Provider 选择（经编排器组件句柄，不可用时如实降级）。

适配器不自行构造模型；从编排器组件取 ``llm`` 句柄并投影当前提供商。
编排器未装配 / 句柄为空时返回 ``available=false`` 与原因，不假装已接通。
"""

from __future__ import annotations

from typing import Any

from plugin_kernel.context import Context

MANIFEST: dict[str, Any] = {
    "id": "core_llm",
    "name": "LLM 提供商",
    "version": "1.0.0",
    "description": "经编排器句柄暴露当前 LLM 提供商；不可用时如实降级",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


def _orch() -> Any:
    try:
        from api.deps import deps

        return deps.orch
    except Exception:  # noqa: BLE001 —— 编排器句柄缺失按不可用处理
        return None


class _LlmBridge:
    def status(self) -> dict[str, Any]:
        orch = _orch()
        if orch is None:
            return {"available": False, "reason": "编排器未装配，LLM 组件不可用", "provider": None}
        llm = orch.components.get("llm") if hasattr(orch, "components") else None
        if llm is None:
            return {"available": False, "reason": "LLM 组件句柄为空", "provider": None}
        provider_key = getattr(llm, "current_provider_key", None)
        current: Any = None
        if callable(provider_key):
            try:
                current = provider_key()
            except Exception:  # noqa: BLE001 —— 提供商探测失败不抛异常
                current = None
        return {"available": True, "provider": current, "type": type(llm).__name__}


def setup(ctx: Context) -> None:
    ctx.provide("llm", _LlmBridge())


def dispose(ctx: Context) -> None:
    ctx.retract("llm")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    bridge = ctx.get("llm")
    if bridge is None:
        return {"ok": False, "error": "llm_unavailable", "data": None}
    if action == "status":
        return {"ok": True, "data": bridge.status(), "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
