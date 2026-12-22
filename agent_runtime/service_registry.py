"""宿主服务注册表与插件生命周期钩子（Cordis 风格 seam）。

插件通过 ``inject`` 声明依赖的宿主服务；依赖未就绪时插件不激活。注册表维护
八类宿主服务（tools / knowledge / reminder / world / memory / llm / mcp / persona）
的就绪状态，并提供四个生命周期钩子：

- ``on_enable``：插件被启用 / 挂载后；
- ``on_disable``：插件被禁用时（清理注册项）；
- ``on_uninstall``：插件卸载时；
- ``on_config_change``：插件配置变更后。

钩子回调签名为 ``(plugin_id: str, ctx: Any) -> Any``；未注册的钩子直接跳过。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("agent_runtime.service_registry")

SERVICE_NAMES: frozenset[str] = frozenset(
    {"tools", "knowledge", "reminder", "world", "memory", "llm", "mcp", "persona"}
)

HOOK_NAMES: tuple[str, ...] = (
    "on_enable",
    "on_disable",
    "on_uninstall",
    "on_config_change",
)

HookFn = Callable[[str, Any], Any]


class ServiceRegistry:
    """进程内服务就绪表 + 插件钩子注册表。"""

    def __init__(self) -> None:
        self._services: dict[str, dict[str, Any]] = {}
        self._hooks: dict[str, dict[str, HookFn]] = {}

    # ── 服务就绪 ──────────────────────────────────────────

    def register(self, name: str, *, ready: bool = True, meta: dict[str, Any] | None = None) -> None:
        """登记一类宿主服务；未知服务名抛 :class:`ValueError`。"""
        if name not in SERVICE_NAMES:
            raise ValueError(f"unknown_service: {name}")
        self._services[name] = {"ready": bool(ready), "meta": dict(meta or {})}

    def mark_ready(self, name: str, ready: bool) -> None:
        if name in self._services:
            self._services[name]["ready"] = bool(ready)

    def ready(self, name: str) -> bool:
        service = self._services.get(name)
        return bool(service and service["ready"])

    def inject_ready(self, deps: list[str]) -> bool:
        """声明的依赖是否全部就绪；空依赖视为就绪。"""
        return all(self.ready(str(dep)) for dep in deps)

    # ── 生命周期钩子 ──────────────────────────────────────

    def set_hooks(self, plugin_id: str, hooks: dict[str, HookFn]) -> None:
        """登记插件钩子；只接受闭集钩子名，未知键抛 :class:`ValueError`。"""
        unknown = sorted(set(hooks) - set(HOOK_NAMES))
        if unknown:
            raise ValueError(f"unknown_hook: {', '.join(unknown)}")
        self._hooks[plugin_id] = {name: fn for name, fn in hooks.items() if callable(fn)}

    def hooks(self, plugin_id: str) -> dict[str, HookFn]:
        return dict(self._hooks.get(plugin_id, {}))

    def fire(self, hook_name: str, plugin_id: str, ctx: Any = None) -> list[Any]:
        """触发某个钩子；单个钩子异常只记录不阻断其余，返回逐条结果。"""
        if hook_name not in HOOK_NAMES:
            raise ValueError(f"unknown_hook: {hook_name}")
        hook = self._hooks.get(plugin_id, {}).get(hook_name)
        if hook is None:
            return []
        try:
            result = hook(plugin_id, ctx)
            return [result]
        except Exception as exc:  # noqa: BLE001 —— 生命周期回滚路径不得单点失败中断
            logger.warning("钩子 %s 执行失败 plugin=%s: %s", hook_name, plugin_id, exc)
            return [{"ok": False, "error": str(exc)}]

    def cleanup(self, plugin_id: str) -> None:
        """卸载插件时清理其钩子注册项（禁用清理由 on_disable 钩子自行收口）。"""
        self._hooks.pop(plugin_id, None)


_registry: ServiceRegistry | None = None


def get_service_registry() -> ServiceRegistry:
    """取服务注册表单例（懒加载，进程内只此一份）。"""
    global _registry
    if _registry is None:
        _registry = ServiceRegistry()
    return _registry
