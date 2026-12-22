"""Cordis 风格插件内核：注册 / 加载 / 启停 / 热插拔 / 事件总线 / 扩展点。

职责：

- 持有根 :class:`Context` 与 :class:`EventBus`；
- 登记插件描述符，解析 ``depends`` 依赖；缺依赖禁用插件并记录原因；
- 加载：插件 setup 注册服务 / 事件 / 扩展点；卸载：dispose + effect 逆序回滚；
- 热替换：reload 先卸旧实例，新实例失败则回滚恢复旧实例；
- 按 user + character 维护启停覆盖层；能力调用前校验覆盖层与加载状态。
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Any

from plugin_kernel import persistence
from plugin_kernel.context import Context
from plugin_kernel.descriptor import PluginDescriptor, PluginInstance
from plugin_kernel.events import EventBus
from plugin_kernel.extension_points import ExtensionRegistry
from plugin_kernel.manifest import PluginManifest

logger = logging.getLogger("plugin_kernel.kernel")

SYSTEM_USER = 0


class _ModulePlugin(PluginInstance):
    """把暴露 ``MANIFEST/setup/dispose/capability`` 的模块包成插件实例。"""

    def __init__(self, module: Any) -> None:
        self._module = module

    def setup(self, ctx: Context) -> None:
        setup = getattr(self._module, "setup", None)
        if callable(setup):
            setup(ctx)

    def dispose(self, ctx: Context) -> None:
        dispose = getattr(self._module, "dispose", None)
        if callable(dispose):
            dispose(ctx)

    def capability(self, ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
        capability = getattr(self._module, "capability", None)
        if not callable(capability):
            return {"ok": False, "error": "no_capability", "data": None}
        return capability(ctx, action, params)


class Kernel:
    def __init__(self) -> None:
        self.root = Context(name="root")
        self.bus = EventBus()
        self.extensions = ExtensionRegistry()
        self.root.provide("bus", self.bus)
        self._descriptors: dict[str, PluginDescriptor] = {}
        self._loaded: dict[str, PluginInstance] = {}

    # ── 注册 / 发现 ─────────────────────────────────────────

    def register(self, descriptor: PluginDescriptor) -> None:
        descriptor.manifest.ensure_valid()
        self._descriptors[descriptor.manifest.id] = descriptor

    def discover(self, plugin_dir: Path) -> list[str]:
        """扫描目录下子包：模块需暴露 ``MANIFEST``（dict 或 PluginManifest）。"""
        found: list[str] = []
        if not plugin_dir.is_dir():
            return found
        for child in sorted(plugin_dir.iterdir()):
            if not child.is_dir() or child.name.startswith(("_", ".")):
                continue
            module_name = f"plugin_kernel.plugins.{child.name}"
            try:
                module = importlib.import_module(module_name)
                raw = getattr(module, "MANIFEST", None)
                manifest = PluginManifest.from_dict(raw) if isinstance(raw, dict) else raw
                if not isinstance(manifest, PluginManifest):
                    continue
                if manifest.id in self._descriptors:
                    continue  # 内置已登记，目录发现不覆盖
                descriptor = PluginDescriptor(
                    manifest=manifest,
                    factory=lambda m=module: _ModulePlugin(m),
                    source=f"dir:{child.name}",
                )
                self.register(descriptor)
                found.append(manifest.id)
            except Exception as exc:  # noqa: BLE001 —— 单目录失败不阻断其余发现
                logger.warning("插件目录发现失败 %s: %s", child.name, exc)
        return found

    # ── 加载 / 卸载 / 热替换 ─────────────────────────────────

    def load_all(self) -> dict[str, str]:
        return {plugin_id: self.load(plugin_id) for plugin_id in self._descriptors}

    def load(self, plugin_id: str) -> str:
        desc = self._descriptors.get(plugin_id)
        if desc is None:
            return "unknown_plugin"
        if plugin_id in self._loaded:
            return "already_loaded"

        missing = [dep for dep in desc.manifest.depends if not self.root.has(dep)]
        if missing:
            reason = f"缺少依赖服务: {', '.join(missing)}"
            desc.load_error = reason
            desc.active = False
            persistence.record_audit(SYSTEM_USER, "", plugin_id, "disabled", reason, level="warn")
            return reason

        child_ctx = self.root.scope(plugin_id)
        try:
            instance = desc.factory()
            instance.setup(child_ctx)
        except Exception as exc:  # noqa: BLE001 —— setup 失败回滚 effects，不留下半挂载状态
            child_ctx.rollback()
            reason = f"setup 失败: {exc}"
            desc.load_error = reason
            desc.active = False
            persistence.record_audit(SYSTEM_USER, "", plugin_id, "error", reason, level="error")
            logger.warning("插件加载失败 %s: %s", plugin_id, exc)
            return reason

        # 子上下文 setup 注册的服务镜像到根上下文，供依赖方按 key 解析；
        # 卸载时按 provided_services 逐条撤回。
        provided = child_ctx.provided_keys()
        desc.provided_services = list(provided)
        for key in provided:
            self.root.provide(key, child_ctx.get(key))

        desc.instance = instance
        desc.active = True
        desc.load_error = ""
        self._loaded[plugin_id] = instance
        persistence.record_audit(SYSTEM_USER, "", plugin_id, "loaded", "插件已挂载")
        return "loaded"

    def unload(self, plugin_id: str) -> str:
        desc = self._descriptors.get(plugin_id)
        if desc is None:
            return "unknown_plugin"
        instance = self._loaded.pop(plugin_id, None)
        if instance is None:
            return "not_loaded"

        child_ctx = next((c for c in self.root.children if c.name == plugin_id), None)
        try:
            instance.dispose(child_ctx or self.root)
        except Exception as exc:  # noqa: BLE001 —— dispose 异常仍继续回滚 effects
            logger.warning("插件 dispose 失败 %s: %s", plugin_id, exc)
        if child_ctx is not None:
            child_ctx.rollback()
        for key in desc.provided_services:
            self.root.retract(key)

        desc.instance = None
        desc.active = False
        desc.provided_services = []
        persistence.record_audit(SYSTEM_USER, "", plugin_id, "unloaded", "插件已卸载")
        return "unloaded"

    def reload(self, plugin_id: str) -> str:
        """热替换：先卸旧实例再加载；新实例失败则回滚恢复旧实例。"""
        desc = self._descriptors.get(plugin_id)
        if desc is None:
            return "unknown_plugin"
        previous = self._loaded.get(plugin_id)
        previous_ctx = next((c for c in self.root.children if c.name == plugin_id), None)
        self.unload(plugin_id)
        status = self.load(plugin_id)
        if status not in {"loaded", "already_loaded"} and previous is not None:
            try:
                previous.setup(previous_ctx or self.root)
                self._loaded[plugin_id] = previous
                desc.instance = previous
                desc.active = True
                persistence.record_audit(
                    SYSTEM_USER, "", plugin_id, "rollback", "热替换失败，已恢复旧实例", level="warn"
                )
                return "rolled_back"
            except Exception as exc:  # noqa: BLE001 —— 回滚也失败，如实记录
                desc.load_error = str(exc)
                persistence.record_audit(
                    SYSTEM_USER, "", plugin_id, "error", f"回滚失败: {exc}", level="error"
                )
                return f"rollback_failed: {exc}"
        return status

    # ── 用户覆盖层 ───────────────────────────────────────────

    def is_active(self, user_id: int, character_id: str, plugin_id: str) -> bool:
        if plugin_id not in self._loaded:
            return False
        state = persistence.get_state(user_id, character_id, plugin_id)
        if state is None:
            return True
        return bool(state["enabled"])

    def set_enabled(self, user_id: int, character_id: str, plugin_id: str, enabled: bool) -> dict[str, Any]:
        if plugin_id not in self._descriptors:
            raise KeyError(plugin_id)
        state = persistence.set_state(user_id, character_id, plugin_id, enabled)
        persistence.record_audit(
            user_id,
            character_id,
            plugin_id,
            "enabled" if enabled else "disabled",
            f"用户{'启用' if enabled else '禁用'}该插件",
        )
        return state

    def list_plugins(self, user_id: int, character_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for plugin_id, desc in self._descriptors.items():
            state = persistence.get_state(user_id, character_id, plugin_id)
            overlay = None if state is None else bool(state["enabled"])
            out.append(
                {
                    **desc.manifest.to_dict(),
                    "active": self.is_active(user_id, character_id, plugin_id),
                    "loaded": plugin_id in self._loaded,
                    "overlay": overlay,
                    "load_error": desc.load_error,
                    "provided_services": list(desc.provided_services),
                    "source": desc.source,
                    "extensions": {
                        "skills": len(self.extensions.list("skill")),
                        "mcps": len(self.extensions.list("mcp")),
                    },
                }
            )
        return out

    def capability(
        self,
        user_id: int,
        character_id: str,
        plugin_id: str,
        action: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        if plugin_id not in self._descriptors:
            return {"ok": False, "error": "plugin_not_found", "data": None}
        if not self.is_active(user_id, character_id, plugin_id):
            return {"ok": False, "error": "plugin_disabled_or_unloaded", "data": None}
        instance = self._loaded.get(plugin_id)
        if instance is None:
            return {"ok": False, "error": "plugin_not_loaded", "data": None}
        try:
            return instance.capability(self.root, action, params)
        except Exception as exc:  # noqa: BLE001 —— 能力调用异常不外泄堆栈
            logger.warning("插件 capability 失败 %s/%s: %s", plugin_id, action, exc)
            return {"ok": False, "error": str(exc), "data": None}

    # ── 审计直通 ─────────────────────────────────────────────

    def audit(self, user_id: int, limit: int = 100) -> list[dict[str, Any]]:
        return persistence.list_audit(user_id, limit=limit)
