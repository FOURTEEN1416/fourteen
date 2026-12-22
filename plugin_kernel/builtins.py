"""内置核心插件注册表：显式登记适配器插件，保证启动时真实挂载到内核。"""

from __future__ import annotations

import logging

from plugin_kernel.descriptor import PluginDescriptor
from plugin_kernel.kernel import Kernel, _ModulePlugin
from plugin_kernel.manifest import PluginManifest
from plugin_kernel.plugins import (
    core_device,
    core_device_bridge,
    core_knowledge,
    core_llm,
    core_memory,
    core_modules,
    core_observer,
    core_tools,
    core_ui_contract,
    core_world,
    ext_dsh,
)

logger = logging.getLogger("plugin_kernel.builtins")

_MODULES = [
    core_tools,
    core_modules,
    core_llm,
    core_memory,
    core_knowledge,
    core_world,
    core_device,
    core_device_bridge,
    core_observer,
    core_ui_contract,
    ext_dsh,
]


def register_all(kernel: Kernel) -> None:
    for module in _MODULES:
        raw = module.MANIFEST
        manifest = raw if isinstance(raw, PluginManifest) else PluginManifest.from_dict(raw)
        descriptor = PluginDescriptor(
            manifest=manifest,
            factory=lambda m=module: _ModulePlugin(m),
            source="builtin",
        )
        kernel.register(descriptor)
