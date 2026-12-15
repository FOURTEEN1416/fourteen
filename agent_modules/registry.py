"""模块注册表（能力层 H2）。

加载 ``config/modules/*.json``，逐条走 manifest 校验，按 id 去重（先到先得，
后到的重复项记入 ``errors``，不覆盖已注册模块）。导出只读 :class:`Registry`。

预留能力（如 ``phone_control``）不在 ``items`` 里，只通过 ``capabilities`` 对外声明。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_modules.manifest import ModuleManifest, parse_manifest
from utils.project_paths import project_path

logger = logging.getLogger("agent_modules.registry")

DEFAULT_MODULES_DIR: Path = project_path("config", "modules")

# 预留能力声明：本轮只占位，不实现，不出现在 items 中。
PLANNED_CAPABILITIES: list[dict[str, Any]] = [
    {
        "id": "phone_control",
        "name": "替你操作手机",
        "status": "planned",
        "description": "无障碍操作手机（下一阶段）",
        "permissions": ["phone_control"],
    }
]


@dataclass
class Registry:
    """已校验通过的模块集合 + 加载期结构化错误。"""

    modules: list[ModuleManifest] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def by_id(self, module_id: str) -> ModuleManifest | None:
        for module in self.modules:
            if module.id == module_id:
                return module
        return None

    def public_items(self) -> list[dict[str, Any]]:
        """投影成 App 契约 DTO 列表（不含内部加载错误）。"""
        return [module.public_dict() for module in self.modules]

    def capabilities(self) -> list[dict[str, Any]]:
        """预留能力声明（planned），不与 items 重复。"""
        return [dict(item) for item in PLANNED_CAPABILITIES]


def _load_from_dir(directory: Path) -> Registry:
    modules: list[ModuleManifest] = []
    errors: list[str] = []
    seen: set[str] = set()

    if not directory.exists():
        return Registry(modules=[], errors=[f"模块目录不存在: {directory}"])

    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path.name}: 读取失败（{exc}）")
            continue

        result = parse_manifest(data)
        if result.manifest is None:
            errors.extend(f"{path.name}: {msg}" for msg in result.errors)
            continue

        manifest = result.manifest
        if manifest.id in seen:
            errors.append(f"{path.name}: id 重复 {manifest.id}，已跳过")
            continue
        seen.add(manifest.id)
        modules.append(manifest)

    return Registry(modules=modules, errors=errors)


_registry: Registry | None = None


def get_registry() -> Registry:
    """取注册表单例（懒加载；模块文件后续热更请调用 :func:`reload_registry`）。"""
    global _registry
    if _registry is None:
        _registry = _load_from_dir(DEFAULT_MODULES_DIR)
        if _registry.errors:
            logger.warning("模块注册表加载存在 %d 条问题", len(_registry.errors))
    return _registry


def reload_registry() -> Registry:
    """强制重新扫描配置目录，返回新的注册表单例。"""
    global _registry
    _registry = _load_from_dir(DEFAULT_MODULES_DIR)
    return _registry
