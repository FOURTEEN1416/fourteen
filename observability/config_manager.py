from __future__ import annotations

import contextlib
import copy
import logging
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from observability.config_models import SystemConfig

logger = logging.getLogger("config_manager")
_ENV_VAR_PATTERN = re.compile(r"\$\{([^}]+)\}")
_MASKED_VALUE = "****"
_SENSITIVE_KEY_PARTS = ("api_key", "secret", "token", "password", "encryption_key")
_VERSION_KEY = "config_version"
def _resolve_env_vars(value: object) -> object:
    if isinstance(value, str):
        def _replace(match: re.Match) -> str:
            expr = match.group(1)
            if ":-" in expr:
                var, default = expr.split(":-", 1)
                return os.environ.get(var, default)
            return os.environ.get(expr, "")
        return _ENV_VAR_PATTERN.sub(_replace, value)
    if isinstance(value, dict):
        return {k: _resolve_env_vars(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_env_vars(item) for item in value]
    return value
def _apply_dot_env_overrides(data: dict) -> None:
    prefix = "AI_GF_"
    for env_key, env_val in os.environ.items():
        if not env_key.startswith(prefix):
            continue
        path = env_key[len(prefix):].lower().split("_")
        target = data
        for i, part in enumerate(path):
            if i == len(path) - 1:
                target[part] = env_val
            else:
                if part not in target or not isinstance(target[part], dict):
                    target[part] = {}
                target = target[part]
try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False
try:
    from watchfiles import watch
    HAS_WATCHFILES = True
except ImportError:
    HAS_WATCHFILES = False
class ConfigManager:
    def __init__(self, config_dir: str = "config"):
        self.config_dir = Path(os.path.abspath(config_dir))
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self._config: SystemConfig | None = None
        self._raw_config: dict[str, Any] | None = None
        self._lock = threading.Lock()
        self._watcher = None
        self._callbacks = []  # type: ignore[var-annotated]
        self._version_applied: int = 0
    @property
    def config(self) -> SystemConfig:
        with self._lock:
            if self._config is None:
                self._config = self._load()
            return self._config
    def get_config_dict(self, *, resolve_env: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._config is None or self._raw_config is None:
                self._config = self._load()
            assert self._raw_config is not None
            data = self._effective_data(self._raw_config, resolve_env=resolve_env)
            return copy.deepcopy(data)
    def _read_yaml(self, path: Path) -> dict[str, Any]:
        if not HAS_YAML or not path.exists():
            return {}
        with open(path, encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"Config file must contain a mapping: {path}")
        return loaded
    def _effective_data(
        self,
        raw_base: dict[str, Any],
        *,
        resolve_env: bool = True,
    ) -> dict[str, Any]:
        data = copy.deepcopy(raw_base)
        env = os.environ.get("AI_GF_ENV", str(data.get("env", "dev")))
        env_yaml = self.config_dir / f"system_{env}.yaml"
        data = self._deep_merge(data, self._read_yaml(env_yaml))
        if resolve_env:
            data = _resolve_env_vars(data)  # type: ignore[assignment]
            for key in SystemConfig.model_fields:
                env_val = os.environ.get(f"AI_GF_{key.upper()}")
                if env_val is not None:
                    data[key] = env_val
            _apply_dot_env_overrides(data)
        return data
    def _load(self) -> SystemConfig:
        try:
            raw, version = self._read_persisted()
        except Exception as e:  # noqa: BLE001
            logger.error("Config file could not be read, using defaults: %s", e)
            self._raw_config = {}
            self._version_applied = 0
            return SystemConfig()
        self._raw_config = raw
        self._version_applied = version
        try:
            return SystemConfig(**self._effective_data(raw))
        except Exception as e:  # noqa: BLE001
            logger.error("Config validation failed, using runtime defaults: %s", e)
            return SystemConfig()
    def _read_persisted(self) -> tuple[dict[str, Any], int]:
        raw = self._read_yaml(self.config_dir / "system.yaml")
        try:
            version = int(raw.get(_VERSION_KEY, 0))
        except (TypeError, ValueError):
            version = 0
        return raw, version
    @staticmethod
    def _without_masked_secrets(updates: dict[str, Any]) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for key, value in updates.items():
            lower_key = key.lower()
            is_sensitive = any(part in lower_key for part in _SENSITIVE_KEY_PARTS)
            if is_sensitive and value == _MASKED_VALUE:
                continue
            if isinstance(value, dict):
                cleaned[key] = ConfigManager._without_masked_secrets(value)
            else:
                cleaned[key] = copy.deepcopy(value)
        return cleaned
    @staticmethod
    def _atomic_dump_yaml(path: Path, data: dict[str, Any]) -> None:
        if not HAS_YAML:
            raise RuntimeError("PyYAML is required to persist configuration")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                yaml.safe_dump(
                    data,
                    f,
                    default_flow_style=False,
                    allow_unicode=True,
                    sort_keys=False,
                )
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_name, path)
        except Exception:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp_name)
            raise
    def save(self, updates: dict[str, Any]) -> SystemConfig:
        return self.save_with_receipt(updates)["config"]
    @contextlib.contextmanager
    def _yaml_file_lock(self):
        lock_path = self.config_dir / ".system.yaml.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        locked = False
        try:
            import time as _time
            deadline = _time.monotonic() + 10.0
            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if _time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"config save lock timeout: {lock_path}"
                        ) from None
                    _time.sleep(0.05)
            yield
        finally:
            if locked:
                with contextlib.suppress(OSError):
                    if sys.platform == "win32":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
    def save_with_receipt(
        self,
        updates: dict[str, Any],
        *,
        live_components: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(updates, dict):
            raise TypeError("Config updates must be a mapping")
        cleaned = self._without_masked_secrets(updates)
        system_yaml = self.config_dir / "system.yaml"
        with self._lock:
            with self._yaml_file_lock():
                disk_raw, disk_version = self._read_persisted()
                merged_raw = self._deep_merge(disk_raw, cleaned)
                merged_raw[_VERSION_KEY] = disk_version + 1
                validated = SystemConfig(**self._effective_data(merged_raw))
                self._atomic_dump_yaml(system_yaml, merged_raw)
            old = self._config
            self._raw_config = merged_raw
            self._config = validated
            new_version = disk_version + 1
            field_status = self._status_for_updates(updates)
            applied_live: list[str] = []
            if live_components is not None:
                applied_live = self.apply_live(live_components)
                if applied_live:
                    self._version_applied = new_version
            receipt: dict[str, Any] = {
                "config": validated,
                "persisted_version": new_version,
                "effective_version": self._version_applied,
                "in_sync": self._version_applied == new_version,
                "applied_live": applied_live,
                "restart_required": [
                    path
                    for path, meta in field_status.items()
                    if meta["status"] == "restart_required"
                ],
                "unsupported": [
                    {"field": path, **meta}
                    for path, meta in field_status.items()
                    if meta["status"] == "unsupported"
                ],
                "field_status": field_status,
            }
        logger.info("Config saved to %s (v%d)", system_yaml, new_version)
        if old != validated:
            self._notify_callbacks(old, validated)
        return receipt
    _CAPABILITY_DECLARATION: dict[str, dict[str, str]] = {
        "llm": {"status": "live", "reason": "reconfigure_llm 重建请求级网关"},
        "safety.input_filter_enabled": {"status": "live"},
        "safety.output_filter_enabled": {"status": "live"},
        "safety.self_harm_intervention": {
            "status": "live",
            "reason": "消费已接线；是否允许用户侧关闭属产品裁决（W6 登记，未自决）",
        },
        "safety.pii_anonymizer_enabled": {"status": "live"},
        "safety.prompt_injection_detection": {"status": "live"},
        "safety.encryption_enabled": {
            "status": "unsupported",
            "reason": "静态加密无存储链（chat_history 明文绑定 INSERT）："
            "开启不产生任何加密效果，本进程拒绝应用",
        },
        "safety.encryption_key_env": {
            "status": "restart_required",
            "reason": "EncryptionManager 仅在启动时读取环境变量",
        },
    }
    def capability_declaration(self) -> dict[str, dict[str, str]]:
        return {k: dict(v) for k, v in self._CAPABILITY_DECLARATION.items()}
    def _status_for_updates(self, updates: dict[str, Any]) -> dict[str, dict[str, str]]:
        declared: dict[str, dict[str, str]] = {}
        for top_key, value in updates.items():
            section_meta = self._CAPABILITY_DECLARATION.get(top_key)
            if isinstance(value, dict) and section_meta is None:
                for sub_key in value:
                    path = f"{top_key}.{sub_key}"
                    declared[path] = dict(
                        self._CAPABILITY_DECLARATION.get(
                            path, {"status": "restart_required"}
                        )
                    )
            else:
                declared[top_key] = dict(
                    section_meta or {"status": "restart_required"}
                )
        return declared
    def apply_live(self, components: dict[str, Any]) -> list[str]:
        cfg = self._config if self._config is not None else self.config
        applied: list[str] = []
        safety = components.get("safety")
        if safety is not None and hasattr(safety, "input_enabled"):
            safety.input_enabled = cfg.safety.input_filter_enabled
            safety.output_enabled = cfg.safety.output_filter_enabled
            safety.self_harm_intervention = cfg.safety.self_harm_intervention
            safety.enabled = (
                cfg.safety.input_filter_enabled or cfg.safety.output_filter_enabled
            )
            applied += [
                "safety.input_filter_enabled",
                "safety.output_filter_enabled",
                "safety.self_harm_intervention",
            ]
        pii = components.get("pii")
        if pii is not None and hasattr(pii, "enabled"):
            pii.enabled = cfg.safety.pii_anonymizer_enabled
            applied.append("safety.pii_anonymizer_enabled")
        injection = components.get("injection")
        if injection is not None and hasattr(injection, "enabled"):
            injection.enabled = cfg.safety.prompt_injection_detection
            applied.append("safety.prompt_injection_detection")
        return applied
    def status(self) -> dict[str, Any]:
        try:
            _, persisted = self._read_persisted()
        except Exception:  # noqa: BLE001
            persisted = self._version_applied
        return {
            "persisted_version": persisted,
            "effective_version": self._version_applied,
            "stale": persisted != self._version_applied,
        }
    def _notify_callbacks(
        self,
        old: SystemConfig | None,
        new: SystemConfig,
    ) -> None:
        for callback in tuple(self._callbacks):
            try:
                callback(old, new)
            except Exception as e:  # noqa: BLE001
                logger.warning("Config change callback error: %s", e)
    def reload(self) -> SystemConfig:
        with self._lock:
            old = self._config
            self._config = self._load()
        if old != self._config:
            logger.info("Config reloaded (changed)")
            self._notify_callbacks(old, self._config)
        return self._config
    def on_change(self, callback):
        self._callbacks.append(callback)
    def start_watching(self):
        if not HAS_WATCHFILES:
            logger.warning("watchfiles not installed, auto-reload disabled")
            return
        import asyncio
        async def _watch():
            async for changes in watch(self.config_dir):
                logger.info("Config files changed: %s, reloading", changes)
                self.reload()
        self._watcher = asyncio.ensure_future(_watch())
    def stop_watching(self):
        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None
    @staticmethod
    def _deep_merge(base: dict, override: dict) -> dict:
        result = copy.deepcopy(base)
        for k, v in override.items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = ConfigManager._deep_merge(result[k], v)
            else:
                result[k] = copy.deepcopy(v)
        return result
