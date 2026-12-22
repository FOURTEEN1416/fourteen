"""Skills / MCP 扩展点注册中心。

每条扩展记录：kind（skill/mcp）、id、名称、描述、handler、setup/dispose 生命周期、
启用状态与元数据。支持注册 / 列举 / 启停 / 真实调用；卸载条目时回调 dispose。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("plugin_kernel.ext")

SetupFn = Callable[[dict[str, Any]], Any]
DisposeFn = Callable[[], None]


class ExtensionRegistry:
    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {}

    def register(
        self,
        kind: str,
        entry_id: str,
        *,
        name: str,
        description: str = "",
        handler: Callable[..., Any] | None = None,
        setup: SetupFn | None = None,
        dispose: DisposeFn | None = None,
        enabled: bool = True,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self._items[f"{kind}:{entry_id}"] = {
            "kind": kind,
            "id": entry_id,
            "name": name,
            "description": description,
            "handler": handler,
            "setup": setup,
            "dispose": dispose,
            "enabled": enabled,
            "meta": dict(meta or {}),
        }

    def unregister(self, kind: str, entry_id: str) -> bool:
        key = f"{kind}:{entry_id}"
        item = self._items.pop(key, None)
        if item is None:
            return False
        dispose = item.get("dispose")
        if callable(dispose):
            try:
                dispose()
            except Exception as exc:  # noqa: BLE001 —— 退订路径不阻断其余清理
                logger.warning("扩展点 dispose 失败 %s: %s", key, exc)
        return True

    def get(self, kind: str, entry_id: str) -> dict[str, Any] | None:
        return self._items.get(f"{kind}:{entry_id}")

    def list(self, kind: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in self._items.values():
            if kind is not None and item["kind"] != kind:
                continue
            out.append(
                {
                    "kind": item["kind"],
                    "id": item["id"],
                    "name": item["name"],
                    "description": item["description"],
                    "enabled": bool(item["enabled"]),
                    "meta": dict(item["meta"]),
                }
            )
        return out

    def set_enabled(self, kind: str, entry_id: str, enabled: bool) -> bool:
        item = self.get(kind, entry_id)
        if item is None:
            return False
        item["enabled"] = enabled
        return True

    def call(self, kind: str, entry_id: str, params: dict[str, Any]) -> dict[str, Any]:
        item = self.get(kind, entry_id)
        if item is None:
            return {"ok": False, "error": "extension_not_found", "data": None}
        if not item["enabled"]:
            return {"ok": False, "error": "extension_disabled", "data": None}
        handler = item.get("handler")
        if not callable(handler):
            return {"ok": False, "error": "handler_not_callable", "data": None}
        try:
            data = handler(params)
            return {"ok": True, "data": data, "error": ""}
        except Exception as exc:  # noqa: BLE001
            logger.warning("扩展点调用失败 %s/%s: %s", kind, entry_id, exc)
            return {"ok": False, "error": str(exc), "data": None}
