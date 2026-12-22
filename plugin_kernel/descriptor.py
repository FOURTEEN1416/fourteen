"""插件描述符：manifest + 生命周期实例 + 提供的服务清单。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from plugin_kernel.context import Context
from plugin_kernel.manifest import PluginManifest


class PluginInstance:
    """适配器插件生命周期协议（鸭子类型；显式基类便于类型注解）。"""

    def setup(self, ctx: Context) -> None: ...

    def dispose(self, ctx: Context) -> None: ...

    def capability(self, ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]: ...


Factory = Callable[[], PluginInstance]


@dataclass
class PluginDescriptor:
    manifest: PluginManifest
    factory: Factory
    source: str = "builtin"
    instance: PluginInstance | None = None
    active: bool = False
    load_error: str = ""
    provided_services: list[str] = field(default_factory=list)
