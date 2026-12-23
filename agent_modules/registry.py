"""插件注册表（能力层 H2）。

同时读取两个清单目录：

- ``config/modules/*.json``：v1 旧模块（零改动可用）；
- ``config/plugins/*.json``：v2 清单（``aiy.plugin/2``）。

运行态分两层持久化：

- 全局内置条目运行态（``enabled`` / ``source`` / ``install_type`` / ``installed_at`` /
  ``policy``）在 ``config/plugins/.state.json``；
- 每用户覆盖层（启停 / 隐藏 / 自装清单 / 私有 config）在
  ``.state.user-<id>.json`` 与 ``.installed.user-<id>.json``，只影响该用户。

清单文件本身不含运行态。按 id 去重（先到先得，后到重复项记入 ``errors``，
不覆盖已注册条目）。预留能力（如 ``phone_control``）不在 ``items`` 里，
只通过 ``capabilities`` 对外声明。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import suppress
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

    def by_id(self, module_id: str, user_id: int | None = None) -> ModuleManifest | None:
        # 用户自装清单（含自定义 config/version/install 字段）优先于同名全局条目；
        # 全局清单再作为回落。
        if user_id is not None:
            for module in self._user_modules(int(user_id)):
                if module.id == module_id:
                    return module
        for module in self.modules:
            if module.id == module_id:
                return module
        return None

    def state(self, module_id: str) -> dict[str, Any]:
        return dict(self.states.get(module_id, {}))

    def is_user_installed(self, module_id: str, user_id: int) -> bool:
        return module_id in _read_user_installs(int(user_id))

    def is_enabled(self, module_id: str, user_id: int | None = None) -> bool:
        if user_id is not None:
            uid = int(user_id)
            override = _read_user_state(uid).get(module_id)
            if isinstance(override, dict) and "enabled" in override:
                return bool(override.get("enabled", True))
            # 用户自己安装的条目默认开启，不受同名全局 .state.json 的 disabled 污染。
            if self.is_user_installed(module_id, uid):
                return True
        state = self.states.get(module_id)
        return True if state is None else bool(state.get("enabled", True))

    def is_hidden(self, module_id: str, user_id: int) -> bool:
        override = _read_user_state(int(user_id)).get(module_id)
        return bool(isinstance(override, dict) and override.get("hidden"))

    def _user_modules(self, user_id: int) -> list[ModuleManifest]:
        """读取该用户独立安装的 v2 清单（不写全局 config/plugins）。"""
        result: list[ModuleManifest] = []
        for plugin_id, raw in _read_user_installs(user_id).items():
            payload = raw.get("manifest") if isinstance(raw, dict) else None
            if not isinstance(payload, dict):
                continue
            parsed = parse_manifest(payload)
            if parsed.manifest is None:
                logger.warning("用户插件清单损坏 user=%s id=%s", user_id, plugin_id)
                continue
            manifest = parsed.manifest
            manifest.source = str(raw.get("source") or "market")
            manifest.install_type = str(raw.get("install_type") or manifest.install.get("type") or "deep_link")
            manifest.installed_at = raw.get("installed_at")
            result.append(manifest)
        return result

    def public_items(self, user_id: int | None = None) -> list[dict[str, Any]]:
        """投影成 App 契约 DTO 列表（不含内部加载错误），按用户覆盖层合并运行态。"""
        items: dict[str, dict[str, Any]] = {}
        for manifest in self.modules:
            if user_id is not None and self.is_hidden(manifest.id, int(user_id)):
                continue
            items[manifest.id] = self._entry(manifest, user_id=user_id)
        if user_id is not None:
            for manifest in self._user_modules(int(user_id)):
                if self.is_hidden(manifest.id, int(user_id)):
                    continue
                items[manifest.id] = self._entry(manifest, user_id=user_id)
        return list(items.values())

    def capabilities(self) -> list[dict[str, Any]]:
        """预留能力声明（planned），不与 items 重复。"""
        return [dict(item) for item in PLANNED_CAPABILITIES]

    def _user_install_record(self, module_id: str, user_id: int) -> dict[str, Any] | None:
        raw = _read_user_installs(int(user_id)).get(module_id)
        return raw if isinstance(raw, dict) else None

    def _entry(self, manifest: ModuleManifest, user_id: int | None = None) -> dict[str, Any]:
        entry = manifest.public_dict()
        state = self.state(manifest.id)
        # 用户自装条目：source/install_type/installed_at 取其用户安装记录，
        # 不取全局 state（全局可能缺记录或与同名条目串用）。
        user_record: dict[str, Any] | None = None
        if user_id is not None:
            user_record = self._user_install_record(manifest.id, int(user_id))
        if user_record is not None:
            source = str(user_record.get("source") or manifest.source or "")
            install_type = str(
                user_record.get("install_type") or manifest.install_type or ""
            )
            installed_at = user_record.get("installed_at", manifest.installed_at)
        else:
            source = state.get("source", manifest.source or "")
            install_type = state.get("install_type", manifest.install_type or "")
            installed_at = state.get("installed_at", manifest.installed_at)
        installed_flag = True if user_id is None else user_record is not None or manifest.id in self.states
        entry.update(
            {
                "enabled": self.is_enabled(manifest.id, user_id=user_id),
                "source": source,
                "install_type": install_type,
                "installed_at": installed_at,
                "policy": state.get("policy", "ask" if manifest.kind == "app_link" else ""),
                # 当前用户视角：该条目已安装 / 可见可用（自装或内置全局条目）。
                "installed": installed_flag,
            }
        )
        if user_id is not None:
            override = _read_user_state(int(user_id)).get(manifest.id)
            if isinstance(override, dict) and isinstance(override.get("config"), dict):
                entry["config"] = {**dict(entry.get("config") or {}), **override["config"]}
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


_USER_STATE_LOCK = threading.Lock()


def _user_state_path(user_id: int) -> Path:
    return _plugins_dir() / f".state.user-{int(user_id)}.json"


def _read_user_state(user_id: int) -> dict[str, dict[str, Any]]:
    path = _user_state_path(user_id)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("用户插件状态读取失败 %s: %s", path, exc)
        return {}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """临时文件 + ``os.replace`` 原子落盘：进程崩溃不会留下半写目标文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def _write_user_state(user_id: int, state: dict[str, dict[str, Any]]) -> None:
    _atomic_write_json(_user_state_path(user_id), state)


def _user_installs_path(user_id: int) -> Path:
    return _plugins_dir() / f".installed.user-{int(user_id)}.json"


def _read_user_installs(user_id: int) -> dict[str, dict[str, Any]]:
    path = _user_installs_path(user_id)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("用户插件安装清单读取失败 %s: %s", path, exc)
        return {}


def _write_user_installs(user_id: int, installs: dict[str, dict[str, Any]]) -> None:
    _atomic_write_json(_user_installs_path(user_id), installs)


def _write_state(state: dict[str, dict[str, Any]]) -> None:
    _atomic_write_json(_plugins_dir() / STATE_FILE_NAME, state)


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
        if path.name.startswith("."):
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
    user_id: int | None = None,
) -> ModuleManifest:
    """校验并落盘一份 v2 清单；返回已注册 manifest。

    传入 ``user_id`` 时仅写入该用户独立安装清单，不影响其他用户；
    缺省保持旧全局行为（管理/测试用）。校验失败抛 :class:`ValueError`。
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
    if user_id is not None:
        uid = int(user_id)
        with _USER_STATE_LOCK:
            installs = _read_user_installs(uid)
            installs[manifest.id] = {
                "manifest": payload,
                "source": source,
                "install_type": install_type,
                "installed_at": now,
            }
            _write_user_installs(uid, installs)
            user_state = _read_user_state(uid)
            state = user_state.setdefault(manifest.id, {})
            # 重装：清掉旧的隐藏标记与停用态；旧配置保留未被新清单覆盖的键。
            old_config = state.get("config") if isinstance(state.get("config"), dict) else {}
            merged_config = {**old_config, **dict(payload.get("config") or {})}
            if merged_config:
                state["config"] = merged_config
                payload["config"] = merged_config
            state["enabled"] = True
            state.pop("hidden", None)
            _write_user_state(uid, user_state)
        return manifest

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


def set_enabled(plugin_id: str, enabled: bool, *, user_id: int | None = None) -> bool:
    """持久化启停覆盖层；条目不存在返回 False。

    传入 ``user_id`` 时写入该用户独立覆盖层（``.state.user-<id>.json``），
    不改变其他用户的启停状态；缺省保持旧全局行为（管理/测试用）。
    """
    registry = get_registry()
    manifest = registry.by_id(plugin_id, user_id=user_id)
    if manifest is None:
        if user_id is not None:
            from plugin_kernel import get_kernel

            if plugin_id in get_kernel()._descriptors:  # noqa: SLF001
                with _USER_STATE_LOCK:
                    user_state = _read_user_state(user_id)
                    state = user_state.setdefault(plugin_id, {})
                    state["enabled"] = bool(enabled)
                    if enabled:
                        state.pop("hidden", None)
                    _write_user_state(user_id, user_state)
                return True
        return False
    if user_id is not None:
        with _USER_STATE_LOCK:
            user_state = _read_user_state(user_id)
            state = user_state.setdefault(plugin_id, {})
            state["enabled"] = bool(enabled)
            if enabled:
                state.pop("hidden", None)
            _write_user_state(user_id, user_state)
        return True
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


def hide_plugin(plugin_id: str, user_id: int) -> None:
    """对单个用户隐藏内置/内核插件（卸载不删除共享清单文件）。

    合并写：保留该用户已有的 ``enabled`` / ``config``，仅置 ``hidden=True``，
    不把旧覆盖层整体抹掉。
    """
    with _USER_STATE_LOCK:
        uid = int(user_id)
        user_state = _read_user_state(uid)
        state = user_state.setdefault(plugin_id, {})
        state["hidden"] = True
        _write_user_state(uid, user_state)


def uninstall(plugin_id: str, *, user_id: int | None = None) -> bool:
    """删除清单文件并反注册运行态；条目不存在返回 False。

    传入 ``user_id`` 时只移除该用户安装的清单或对该用户隐藏内置条目，
    不改动全局文件与其他用户视图。
    """
    registry = get_registry()
    if user_id is not None:
        uid = int(user_id)
        user_installed = plugin_id in _read_user_installs(uid)
        global_exists = registry.by_id(plugin_id) is not None
        if not user_installed and not global_exists:
            from plugin_kernel import get_kernel

            if plugin_id not in get_kernel()._descriptors:  # noqa: SLF001
                return False
        with _USER_STATE_LOCK:
            if user_installed:
                installs = _read_user_installs(uid)
                installs.pop(plugin_id, None)
                _write_user_installs(uid, installs)
            user_state = _read_user_state(uid)
            if global_exists and not user_installed:
                # 内置条目按用户隐藏：保留已有 config/enabled，仅置 hidden。
                state = user_state.setdefault(plugin_id, {})
                state["hidden"] = True
            else:
                user_state.pop(plugin_id, None)
            _write_user_state(uid, user_state)
        return True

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


def update_config(
    plugin_id: str,
    config: dict[str, Any],
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    """合并插件配置；传 user_id 时只写该用户覆盖层并返回合并结果。"""
    registry = get_registry()
    manifest = registry.by_id(plugin_id, user_id=user_id)
    if manifest is None:
        raise KeyError(plugin_id)
    if user_id is not None:
        with _USER_STATE_LOCK:
            user_state = _read_user_state(user_id)
            current = dict(user_state.get(plugin_id, {}).get("config") or {})
            current.update(config or {})
            entry = user_state.setdefault(plugin_id, {})
            entry["config"] = current
            _write_user_state(user_id, user_state)
        return {**dict(manifest.config), **current}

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
