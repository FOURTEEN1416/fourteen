"""服务上下文：provide/inject、父子作用域、可逆 effect 栈。

对标 Cordis ``ctx``：插件 setup 时通过 ``ctx.provide(key, value)`` 暴露服务，
依赖方按 key 解析；``ctx.effect(dispose)`` 登记可逆注册，卸载 / 热替换时按**逆序**
自动 rollback。子上下文解析不到的服务向父上下文回溯。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("plugin_kernel.context")

Disposer = Callable[[], None]


class Context:
    """一棵可回溯的服务树 + 一个逆序执行的 dispose 栈。"""

    def __init__(self, parent: Context | None = None, name: str = "root") -> None:
        self._parent = parent
        self.name = name
        self._services: dict[str, Any] = {}
        self._effects: list[Disposer] = []
        self.children: list[Context] = []

    # ── 服务注册 / 解析 ──────────────────────────────────────

    def provide(self, key: str, value: Any) -> None:
        """注册一个服务（同 key 后注册覆盖先注册）。"""
        self._services[key] = value

    def retract(self, key: str) -> None:
        """撤回本上下文注册的服务（卸载 / 热替换回滚用）。"""
        self._services.pop(key, None)

    def has(self, key: str) -> bool:
        if key in self._services:
            return True
        return self._parent.has(key) if self._parent is not None else False

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._services:
            return self._services[key]
        if self._parent is not None:
            return self._parent.get(key, default)
        return default

    def scope(self, name: str) -> Context:
        """派生一个子作用域（插件隔离用）。"""
        child = Context(parent=self, name=name)
        self.children.append(child)
        return child

    # ── 可逆注册 ─────────────────────────────────────────────

    def effect(self, dispose: Disposer) -> None:
        """登记可逆 dispose；``rollback`` 时后进先出执行。"""
        if not callable(dispose):
            raise TypeError("context.effect 需要可调用的 dispose")
        self._effects.append(dispose)

    def rollback(self) -> list[dict[str, Any]]:
        """逆序执行全部 effect；单个 dispose 失败不阻断其余，返回逐条结果。"""
        results: list[dict[str, Any]] = []
        while self._effects:
            dispose = self._effects.pop()
            try:
                dispose()
                results.append({"ok": True, "error": ""})
            except Exception as exc:  # noqa: BLE001 —— 回滚路径不得因单点失败中断
                logger.warning("effect dispose 失败: %s", exc)
                results.append({"ok": False, "error": str(exc)})
        return results

    def provided_keys(self) -> list[str]:
        return list(self._services.keys())
