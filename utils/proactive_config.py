from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from observability.config_models import ProactiveConfig
from utils import json_state

logger = logging.getLogger("proactive_config")
_CONFIG_PATH = Path(__file__).resolve().parent.parent / "data" / "scheduler_config.json"
_SYSTEM_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "system.yaml"
_GLOBAL_ENABLED_BLOCK = "llm_proactive"
_GLOBAL_PAUSED_BLOCK = "proactive"
_GLOBAL_QUIET_BLOCK = "quiet_hours"
GLOBAL_RUNTIME_BLOCK = "proactive_runtime"
_FALLBACK_QUIET_HOURS = (23, 7)
_MODEL_DEFAULTS = ProactiveConfig()
_SYSTEM_KEY = {"threshold": "urgency_threshold"}
@dataclass(frozen=True)
class ProactiveField:
    name: str
    type: str
    default: Any
    bounds: tuple[float, float] | None = None
    label: str = ""
    engine_key: str = ""
FIELDS: tuple[ProactiveField, ...] = (
    ProactiveField("enabled", "bool", True, None, "主动消息总开关"),
    ProactiveField("paused", "bool", False, None, "暂停主动消息"),
    ProactiveField("quiet_hours_start", "int", _FALLBACK_QUIET_HOURS[0], (0, 23), "免打扰开始小时"),
    ProactiveField("quiet_hours_end", "int", _FALLBACK_QUIET_HOURS[1], (0, 23), "免打扰结束小时"),
    ProactiveField(
        "threshold", "float", float(_MODEL_DEFAULTS.urgency_threshold),
        (0.0, 20.0), "紧迫度阈值", engine_key="threshold",
    ),
    ProactiveField(
        "max_daily_messages", "int", int(_MODEL_DEFAULTS.max_daily_messages),
        (1, 200), "每日主动上限", engine_key="max_daily_messages",
    ),
    ProactiveField(
        "min_interval_minutes", "int", int(_MODEL_DEFAULTS.min_interval_minutes),
        (0, 1440), "两次主动最小间隔(分钟)", engine_key="min_interval_minutes",
    ),
    ProactiveField(
        "cooldown_after_reply_minutes", "int", int(_MODEL_DEFAULTS.cooldown_after_reply_minutes),
        (0, 1440), "用户说话后冷却(分钟)", engine_key="cooldown_after_reply_minutes",
    ),
)
_FIELD_BY_NAME: dict[str, ProactiveField] = {f.name: f for f in FIELDS}
DEFAULTS: dict[str, Any] = {f.name: f.default for f in FIELDS}
FIELDS_ALL: tuple[str, ...] = tuple(f.name for f in FIELDS)
ENGINE_KEYS: tuple[str, ...] = tuple(f.name for f in FIELDS if f.engine_key)
FREQUENCY_KEYS: frozenset[str] = frozenset(
    {"max_daily_messages", "min_interval_minutes", "cooldown_after_reply_minutes"}
)
QUIET_KEYS: tuple[str, ...] = ("quiet_hours_start", "quiet_hours_end")
@dataclass(frozen=True)
class EffectiveConfig:
    values: dict[str, Any]
    overridden_keys: frozenset[str]
    global_values: dict[str, Any]
    def __getitem__(self, key: str) -> Any:
        return self.values[key]
    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)
    def as_dict(self) -> dict[str, Any]:
        return {key: self.values[key] for key in FIELDS_ALL}
def _system_proactive_block() -> dict[str, Any]:
    path = Path(_SYSTEM_CONFIG_PATH)
    try:
        import yaml
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        logger.debug("读取 config/system.yaml 失败（用模型默认）: %s", e)
        return {}
    if not isinstance(raw, dict):
        return {}
    try:
        env_name = os.environ.get("AI_GF_ENV", str(raw.get("env", "dev")))
        env_path = path.with_name(f"system_{env_name}.yaml")
        if env_path.exists():
            extra = yaml.safe_load(env_path.read_text(encoding="utf-8")) or {}
            extra_block = extra.get("proactive") if isinstance(extra, dict) else None
            if isinstance(extra_block, dict):
                base_block = raw.get("proactive")
                merged = dict(base_block) if isinstance(base_block, dict) else {}
                merged.update(extra_block)
                raw["proactive"] = merged
        elif env_name != str(raw.get("env", "dev")):
            logger.debug(
                "AI_GF_ENV=%s 但 %s 不存在：proactive 全局值按 base yaml 计",
                env_name, env_path.name,
            )
    except Exception as e:  # noqa: BLE001
        logger.debug("环境专用 yaml 合并失败（用 base yaml）: %s", e)
    try:
        from observability.config_manager import _apply_dot_env_overrides, _resolve_env_vars
        resolved = _resolve_env_vars(raw)
        if isinstance(resolved, dict):
            raw = resolved
        _apply_dot_env_overrides(raw)
    except Exception as e:  # noqa: BLE001
        logger.debug("${ENV} / 点号环境变量覆盖失败（用原值）: %s", e)
    block = raw.get("proactive")
    return dict(block) if isinstance(block, dict) else {}
def _coerce_engine_value(field: ProactiveField, value: Any) -> Any | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            value = int(text) if field.type == "int" else float(text)
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        if field.name == "max_daily_messages":
            return int(value)
        if field.type == "float":
            return max(0.0, float(value))
        return max(0, int(value))
    except (OverflowError, ValueError, TypeError):
        return None
def _persisted_engine_values() -> dict[str, Any]:
    try:
        raw: Any = json_state.read_json(_CONFIG_PATH, default={})
    except Exception as e:  # noqa: BLE001
        logger.debug("读取持久化引擎全局值失败: %s", e)
        return {}
    block = raw.get(GLOBAL_RUNTIME_BLOCK) if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ENGINE_KEYS:
        if key not in block:
            continue
        coerced = _coerce_engine_value(_FIELD_BY_NAME[key], block[key])
        if coerced is not None:
            out[key] = coerced
    return out
def _coerce_hour(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if not 0 <= value <= 23:
        return None
    return value
def global_config() -> dict[str, Any]:
    values: dict[str, Any] = dict(DEFAULTS)
    block = _system_proactive_block()
    for key in ENGINE_KEYS:
        source = _SYSTEM_KEY.get(key, key)
        if source not in block:
            continue
        coerced = _coerce_engine_value(_FIELD_BY_NAME[key], block[source])
        if coerced is not None:
            values[key] = coerced
    values.update(_persisted_engine_values())
    try:
        raw: Any = json_state.read_json(_CONFIG_PATH, default={})
    except Exception as e:  # noqa: BLE001
        logger.debug("读取全局主动调度配置失败（用静态默认）: %s", e)
        return values
    if not isinstance(raw, dict):
        return values
    llm_block = raw.get(_GLOBAL_ENABLED_BLOCK)
    if isinstance(llm_block, dict) and isinstance(llm_block.get("enabled"), bool):
        values["enabled"] = llm_block["enabled"]
    paused_block = raw.get(_GLOBAL_PAUSED_BLOCK)
    if isinstance(paused_block, dict) and isinstance(paused_block.get("paused"), bool):
        values["paused"] = paused_block["paused"]
    quiet_block = raw.get(_GLOBAL_QUIET_BLOCK)
    if isinstance(quiet_block, dict):
        start = _coerce_hour(quiet_block.get("start"))
        end = _coerce_hour(quiet_block.get("end"))
        if start is not None:
            values["quiet_hours_start"] = start
        if end is not None:
            values["quiet_hours_end"] = end
    return values
def write_engine_globals(**partial: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in partial.items():
        if value is None:
            continue
        field = _FIELD_BY_NAME.get(key)
        if field is None or key not in ENGINE_KEYS:
            raise ValueError(
                f"未知的引擎级全局字段: {key!r}；可写字段为 {list(ENGINE_KEYS)}"
            )
        coerced = _coerce_engine_value(field, value)
        if coerced is None:
            raise ValueError(f"{key} 取值非法: {value!r}（需要数字）")
        payload[key] = coerced
    if payload:
        def _mutate(data: dict[str, Any]) -> None:
            block = data.get(GLOBAL_RUNTIME_BLOCK)
            if not isinstance(block, dict):
                block = {}
            block.update(payload)
            data[GLOBAL_RUNTIME_BLOCK] = block
        json_state.update_json(_CONFIG_PATH, _mutate)
    return global_engine_values()
def global_engine_values(replay: dict[str, Any] | None = None) -> dict[str, Any]:
    values = global_config()
    out: dict[str, Any] = {key: values[key] for key in ENGINE_KEYS}
    persisted = _persisted_engine_values()
    if isinstance(replay, dict):
        for key in ENGINE_KEYS:
            if key in persisted:
                continue
            if replay.get(key) is None:
                continue
            coerced = _coerce_engine_value(_FIELD_BY_NAME[key], replay[key])
            if coerced is not None:
                out[key] = coerced
    return out
def effective(
    user_key: str | None = None, character_id: str | None = None
) -> EffectiveConfig:
    base = global_config()
    if user_key and character_id:
        try:
            from utils import character_settings
            snapshot = character_settings.read(str(user_key).strip(), str(character_id).strip())
            values = {**base, **{k: v for k, v in snapshot.items() if k in FIELDS_ALL}}
            return EffectiveConfig(
                values=values,
                overridden_keys=frozenset(FIELDS_ALL),
                global_values=base,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "角色级主动设置读取失败，回落全局 user=%s ch=%s: %s",
                user_key, character_id, exc,
            )
    return EffectiveConfig(values=base, overridden_keys=frozenset(), global_values=base)
