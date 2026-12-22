"""插件注册表（能力层 H2）。

同时读取两个清单目录：

- ``config/modules/*.json``：v1 旧模块（零改动可用）；
- ``config/plugins/*.json``：v2 清单（``aiy.plugin/2``）。

条目运行态（``enabled`` / ``source`` / ``install_type`` / ``installed_at`` / ``policy``）
持久化在 ``config/plugins/.state.json``；清单文件本身不含运行态。按 id 去重（先到先得，
后到重复项记入 ``errors``，不覆盖已注册条目）。

预留能力（如 ``phone_control``）不在 ``items`` 里，只通过 ``capabilities`` 对外声明。
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_modules.manifest import ModuleManifest, parse_manifest
from utils.project_paths import project_path

logger = logging.getLogger("agent_modules.registry")

DEFAULT_MODULES_DIR: Path = project_path("config", "modules")
DEFAULT_PLUGINS_DIR: Path = project_path("config", "plugins")
STATE_FILE_NAME = ".state.json"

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


def _plugins_dir() -> Path:
    """插件清单目录（测试可用 ``AGF_PLUGINS_DIR`` 指到临时目录，不碰真实配置）。"""
    override = os.environ.get("AGF_PLUGINS_DIR", "").strip()
    return Path(override) if override else DEFAULT_PLUGINS_DIR


@dataclass
class Registry:
    """已校验通过的模块 / 插件集合 + 加载期结构化错误 + 运行态。"""

    modules: list[ModuleManifest] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    states: dict[str, dict[str, Any]] = field(default_factory=dict)

    def by_id(self, module_id: str) -> ModuleManifest | None:
        for module in self.modules:
            if module.id == module_id:
                return module
        return None

    def state(self, module_id: str) -> dict[str, Any]:
        return dict(self.states.get(module_id, {}))

    def is_enabled(self, module_id: str) -> bool:
        state = self.states.get(module_id)
        return True if state is None else bool(state.get("enabled", True))

    def public_items(self) -> list[dict[str, Any]]:
        """投影成 App 契约 DTO 列表（不含内部加载错误），合并运行态。"""
        return [self._entry(manifest) for manifest in self.modules]

    def capabilities(self) -> list[dict[str, Any]]:
        """预留能力声明（planned），不与 items 重复。"""
        return [dict(item) for item in PLANNED_CAPABILITIES]

    def _entry(self, manifest: ModuleManifest) -> dict[str, Any]:
        entry = manifest.public_dict()
        state = self.state(manifest.id)
        entry.update(
            {
                "enabled": self.is_enabled(manifest.id),
                "source": state.get("source", manifest.source or ""),
                "install_type": state.get("install_type", manifest.install_type or ""),
                "installed_at": state.get("installed_at", manifest.installed_at),
                "policy": state.get("policy", ""),
            }
        )
        return entry


# ── 清单 / 状态读写 ─────────────────────────────────────────


def _read_state() -> dict[str, dict[str, Any]]:
    path = _plugins_dir() / STATE_FILE_NAME
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("插件状态读取失败 %s: %s", path, exc)
        return {}


def _write_state(state: dict[str, dict[str, Any]]) -> None:
    directory = _plugins_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / STATE_FILE_NAME
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _load_from_dir(
    directory: Path,
    *,
    source: str,
    default_install_type: str,
    seen: set[str],
) -> tuple[list[ModuleManifest], dict[str, dict[str, Any]], list[str]]:
    modules: list[ModuleManifest] = []
    states: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    if not directory.exists():
        return modules, states, errors

    for path in sorted(directory.glob("*.json")):
        if path.name == STATE_FILE_NAME:
            continue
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

        manifest.source = source
        manifest.install_type = default_install_type
        modules.append(manifest)
        states[manifest.id] = {
            "enabled": True,
            "source": source,
            "install_type": default_install_type,
            "installed_at": None,
            "policy": "ask" if manifest.kind == "app_link" else "",
        }

    return modules, states, errors


def _build_registry() -> Registry:
    seen: set[str] = set()
    modules: list[ModuleManifest] = []
    states: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    for directory, source, install_type in (
        (DEFAULT_MODULES_DIR, "module", "builtin"),
        (_plugins_dir(), "plugin", "builtin"),
    ):
        dir_modules, dir_states, dir_errors = _load_from_dir(
            directory, source=source, default_install_type=install_type, seen=seen
        )
        modules.extend(dir_modules)
        states.update(dir_states)
        errors.extend(dir_errors)

    # 运行态覆盖：.state.json 里显式记录的 enabled / install_type / installed_at / policy。
    persisted = _read_state()
    for plugin_id, state in persisted.items():
        if plugin_id in states and isinstance(state, dict):
            states[plugin_id].update(
                {
                    "enabled": bool(state.get("enabled", True)),
                    "install_type": str(state.get("install_type") or states[plugin_id]["install_type"]),
                    "installed_at": state.get("installed_at"),
                    "policy": str(state.get("policy") or states[plugin_id]["policy"]),
                    "source": str(state.get("source") or states[plugin_id]["source"]),
                }
            )

    return Registry(modules=modules, errors=errors, states=states)


_registry: Registry | None = None


def get_registry() -> Registry:
    """取注册表单例（懒加载；清单文件后续热更请调用 :func:`reload_registry`）。"""
    global _registry
    if _registry is None:
        _registry = _build_registry()
        if _registry.errors:
            logger.warning("模块注册表加载存在 %d 条问题", len(_registry.errors))
    return _registry


def reload_registry() -> Registry:
    """强制重新扫描配置目录，返回新的注册表单例。"""
    global _registry
    _registry = _build_registry()
    return _registry


# ── 安装 / 启停 / 卸载 / 配置更新 ─────────────────────────


def _persist_state(plugin_id: str, state: dict[str, Any]) -> None:
    persisted = _read_state()
    persisted[plugin_id] = state
    _write_state(persisted)


def install_manifest(
    data: dict[str, Any],
    *,
    install_type: str,
    source: str = "market",
    config: dict[str, Any] | None = None,
) -> ModuleManifest:
    """校验并落盘一份 v2 清单；返回已注册 manifest。

    校验失败抛 :class:`ValueError`（结构化错误清单），不写半挂载状态。
    """
    result = parse_manifest(data)
    if result.manifest is None:
        raise ValueError("；".join(result.errors))

    manifest = result.manifest
    now = int(time.time())
    install = dict(manifest.install)
    install.setdefault("type", install_type)
    manifest.install = install
    manifest.source = source
    manifest.install_type = install_type
    manifest.installed_at = now
    if config is not None:
        manifest.config = dict(config)

    directory = _plugins_dir()
    directory.mkdir(parents=True, exist_ok=True)
    payload = manifest.public_dict()
    payload.pop("enabled", None)
    payload.pop("installed_at", None)
    (directory / f"{manifest.id}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    _persist_state(
        manifest.id,
        {
            "enabled": True,
            "source": source,
            "install_type": install_type,
            "installed_at": now,
            "policy": "ask" if manifest.kind == "app_link" else "",
        },
    )

    reload_registry()
    return manifest


def set_enabled(plugin_id: str, enabled: bool) -> bool:
    """持久化启停覆盖层；条目不存在返回 False。"""
    registry = get_registry()
    manifest = registry.by_id(plugin_id)
    if manifest is None:
        return False
    state = registry.state(plugin_id)
    state.update(
        {
            "enabled": bool(enabled),
            "source": state.get("source", manifest.source or ""),
            "install_type": state.get("install_type", manifest.install_type or ""),
            "installed_at": state.get("installed_at", manifest.installed_at),
            "policy": state.get("policy", "ask" if manifest.kind == "app_link" else ""),
        }
    )
    _persist_state(plugin_id, state)
    reload_registry()
    return True


def uninstall(plugin_id: str) -> bool:
    """删除清单文件并反注册运行态；条目不存在返回 False。"""
    registry = get_registry()
    if registry.by_id(plugin_id) is None:
        return False

    manifest_path = _plugins_dir() / f"{plugin_id}.json"
    if manifest_path.exists():
        manifest_path.unlink()

    persisted = _read_state()
    persisted.pop(plugin_id, None)
    _write_state(persisted)

    reload_registry()
    return True


def update_config(plugin_id: str, config: dict[str, Any]) -> dict[str, Any]:
    """合并写回插件配置；返回更新后的配置。条目不存在抛 :class:`KeyError`。"""
    registry = get_registry()
    manifest = registry.by_id(plugin_id)
    if manifest is None:
        raise KeyError(plugin_id)

    merged = dict(manifest.config)
    merged.update(config or {})
    manifest.config = merged

    manifest_path = _plugins_dir() / f"{plugin_id}.json"
    if manifest_path.exists():
        payload = manifest.public_dict()
        payload.pop("enabled", None)
        payload.pop("installed_at", None)
        manifest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    state = registry.state(plugin_id)
    state["installed_at"] = state.get("installed_at", manifest.installed_at)
    _persist_state(plugin_id, state)
    reload_registry()
    return merged
