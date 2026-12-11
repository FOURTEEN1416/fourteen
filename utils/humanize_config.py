from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utils import json_state

logger = logging.getLogger("humanize_config")
DELAY_MODE_DYNAMIC = "dynamic"
DELAY_MODE_FIXED = "fixed"
DELAY_MODE_RANDOM = "random"
DELAY_MODE_OFF = "off"
DELAY_MODES = (DELAY_MODE_DYNAMIC, DELAY_MODE_FIXED, DELAY_MODE_RANDOM, DELAY_MODE_OFF)
DEFAULT_DELAY_MODE = DELAY_MODE_DYNAMIC
DELAY_MODE_PATTERN = "^(" + "|".join(DELAY_MODES) + ")$"
MAX_SEGMENTS = 3
SEGMENT_CAP_CHOICES = (1, 2, 3, 4)
DELAY_MODE_LABELS: dict[str, str] = {
    DELAY_MODE_DYNAMIC: "逐字(按字数)",
    DELAY_MODE_FIXED: "固定延时",
    DELAY_MODE_RANDOM: "随机区间",
    DELAY_MODE_OFF: "不延时",
}
@dataclass(frozen=True)
class HumanizeField:
    name: str
    type: str
    default: Any
    bounds: tuple[int, int] | None = None
    writable: bool = True
    label: str = ""
HUMANIZE_FIELDS: tuple[HumanizeField, ...] = (
    HumanizeField("delay_mode", "str", DEFAULT_DELAY_MODE, None, True, "段间延时模式"),
    HumanizeField("per_char_ms", "int", 45, (5, 200), True, "逐字每字毫秒"),
    HumanizeField("fixed_ms", "int", 600, (0, 5000), True, "固定延时毫秒"),
    HumanizeField("random_min_ms", "int", 400, (0, 10000), True, "随机区间下界"),
    HumanizeField("random_max_ms", "int", 1600, (0, 10000), True, "随机区间上界"),
    HumanizeField("delay_floor_ms", "int", 400, (0, 10000), True, "延时下钳"),
    HumanizeField("delay_ceil_ms", "int", 1600, (0, 60000), True, "延时上钳"),
    HumanizeField("bracket_delay_ms", "int", 0, (0, 5000), True, "括号段覆盖延时"),
    HumanizeField("proactive_split", "bool", False, None, True, "主动消息拆条"),
    HumanizeField("read_delay_enabled", "bool", True, None, True, "生成前阅读延迟"),
    HumanizeField("read_delay_min_ms", "int", 1000, (0, 30000), True, "阅读延迟下界"),
    HumanizeField("read_delay_max_ms", "int", 6000, (0, 60000), True, "阅读延迟上界"),
    HumanizeField("read_delay_chars_per_second", "int", 0, (0, 100), True, "阅读速度(字/秒,0=关)"),
    HumanizeField("read_delay_max_total_ms", "int", 30000, (0, 120000), True, "阅读延迟总上限"),
    HumanizeField("read_delay_channel_cap_ms", "int", 5000, (0, 60000), True, "无typing渠道封顶"),
    HumanizeField("typing_enabled", "bool", True, None, True, "输入状态(typing)"),
    HumanizeField("typo_rate", "int", 0, (0, 100), True, "沉浸式口误概率(%)"),
    HumanizeField("max_segments", "int", MAX_SEGMENTS, None, True, "单次拆条上限(1/2/3/4，1=永不拆)"),
)
_FIELD_BY_NAME: dict[str, HumanizeField] = {f.name: f for f in HUMANIZE_FIELDS}
DEFAULTS: dict[str, Any] = {f.name: f.default for f in HUMANIZE_FIELDS if f.writable}
INT_BOUNDS: dict[str, tuple[int, int]] = {
    f.name: f.bounds for f in HUMANIZE_FIELDS
    if f.type == "int" and f.bounds is not None
}
WRITABLE_FIELDS: tuple[str, ...] = tuple(f.name for f in HUMANIZE_FIELDS if f.writable)
_CONFIG_PATH = Path(__file__).resolve().parent.parent / "data" / "scheduler_config.json"
_HUMANIZE_KEY = "humanize"
@dataclass(frozen=True)
class HumanizeConfig:
    delay_mode: str = DEFAULT_DELAY_MODE
    per_char_ms: int = 45
    fixed_ms: int = 600
    random_min_ms: int = 400
    random_max_ms: int = 1600
    delay_floor_ms: int = 400
    delay_ceil_ms: int = 1600
    bracket_delay_ms: int = 0
    proactive_split: bool = False
    read_delay_enabled: bool = True
    read_delay_min_ms: int = 1000
    read_delay_max_ms: int = 6000
    read_delay_chars_per_second: int = 0
    read_delay_max_total_ms: int = 30000
    read_delay_channel_cap_ms: int = 5000
    typing_enabled: bool = True
    typo_rate: int = 0
    max_segments: int = MAX_SEGMENTS
    def as_dict(self) -> dict[str, Any]:
        return {
            "delay_mode": self.delay_mode,
            "per_char_ms": self.per_char_ms,
            "fixed_ms": self.fixed_ms,
            "random_min_ms": self.random_min_ms,
            "random_max_ms": self.random_max_ms,
            "delay_floor_ms": self.delay_floor_ms,
            "delay_ceil_ms": self.delay_ceil_ms,
            "bracket_delay_ms": self.bracket_delay_ms,
            "proactive_split": self.proactive_split,
            "read_delay_enabled": self.read_delay_enabled,
            "read_delay_min_ms": self.read_delay_min_ms,
            "read_delay_max_ms": self.read_delay_max_ms,
            "read_delay_chars_per_second": self.read_delay_chars_per_second,
            "read_delay_max_total_ms": self.read_delay_max_total_ms,
            "read_delay_channel_cap_ms": self.read_delay_channel_cap_ms,
            "typing_enabled": self.typing_enabled,
            "typo_rate": self.typo_rate,
            "max_segments": self.max_segments,
        }
def delay_mode_label(mode: str) -> str:
    return DELAY_MODE_LABELS.get(mode, mode)
def _read_int(block: dict[str, Any], key: str) -> int:
    value = block.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return int(DEFAULTS[key])
    lo, hi = INT_BOUNDS[key]
    if value < lo or value > hi:
        logger.debug("humanize.%s 越界 %r，回落默认 %r", key, value, DEFAULTS[key])
        return int(DEFAULTS[key])
    return value
def _read_bool(block: dict[str, Any], key: str) -> bool:
    value = block.get(key)
    if isinstance(value, bool):
        return value
    return bool(DEFAULTS[key])
def _read_segment_cap(block: dict[str, Any]) -> int:
    value = block.get("max_segments")
    if isinstance(value, bool) or not isinstance(value, int):
        return MAX_SEGMENTS
    if value not in SEGMENT_CAP_CHOICES:
        logger.debug("humanize.max_segments 非法 %r，回落默认 %r", value, MAX_SEGMENTS)
        return MAX_SEGMENTS
    return value
def _effective_global_values(block: dict[str, Any]) -> dict[str, Any]:
    mode = block.get("delay_mode")
    random_min = _read_int(block, "random_min_ms")
    random_max = _read_int(block, "random_max_ms")
    if random_min > random_max:
        logger.warning("humanize 随机区间倒置（%s > %s），两侧回落默认", random_min, random_max)
        random_min = int(DEFAULTS["random_min_ms"])
        random_max = int(DEFAULTS["random_max_ms"])
    floor = _read_int(block, "delay_floor_ms")
    ceil = _read_int(block, "delay_ceil_ms")
    if floor > ceil:
        logger.warning("humanize 延时钳位倒置（%s > %s），两侧回落默认", floor, ceil)
        floor = int(DEFAULTS["delay_floor_ms"])
        ceil = int(DEFAULTS["delay_ceil_ms"])
    read_min = _read_int(block, "read_delay_min_ms")
    read_max = _read_int(block, "read_delay_max_ms")
    if read_min > read_max:
        logger.warning("humanize 阅读延迟区间倒置（%s > %s），两侧回落默认", read_min, read_max)
        read_min = int(DEFAULTS["read_delay_min_ms"])
        read_max = int(DEFAULTS["read_delay_max_ms"])
    return {
        "delay_mode": mode if mode in DELAY_MODES else DEFAULT_DELAY_MODE,
        "per_char_ms": _read_int(block, "per_char_ms"),
        "fixed_ms": _read_int(block, "fixed_ms"),
        "random_min_ms": random_min,
        "random_max_ms": random_max,
        "delay_floor_ms": floor,
        "delay_ceil_ms": ceil,
        "bracket_delay_ms": _read_int(block, "bracket_delay_ms"),
        "proactive_split": _read_bool(block, "proactive_split"),
        "read_delay_enabled": _read_bool(block, "read_delay_enabled"),
        "read_delay_min_ms": read_min,
        "read_delay_max_ms": read_max,
        "read_delay_chars_per_second": _read_int(block, "read_delay_chars_per_second"),
        "read_delay_max_total_ms": _read_int(block, "read_delay_max_total_ms"),
        "read_delay_channel_cap_ms": _read_int(block, "read_delay_channel_cap_ms"),
        "typing_enabled": _read_bool(block, "typing_enabled"),
        "typo_rate": _read_int(block, "typo_rate"),
        "max_segments": _read_segment_cap(block),
    }
def read_humanize(
    user_key: str | None = None, character_id: str | None = None
) -> HumanizeConfig:
    raw: Any = json_state.read_json(_CONFIG_PATH, default={})
    block = raw.get(_HUMANIZE_KEY) if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        block = {}
    values = _effective_global_values(block)
    if user_key and character_id:
        try:
            from utils import character_settings
            snapshot = character_settings.read(str(user_key).strip(), str(character_id).strip())
            for name in ("delay_mode", "per_char_ms", "fixed_ms", "random_min_ms",
                         "random_max_ms", "delay_floor_ms", "delay_ceil_ms",
                         "bracket_delay_ms", "proactive_split", "read_delay_enabled",
                         "read_delay_min_ms", "read_delay_max_ms",
                         "read_delay_chars_per_second", "read_delay_max_total_ms",
                         "read_delay_channel_cap_ms", "typing_enabled", "typo_rate",
                         "max_segments"):
                if name in snapshot:
                    values[name] = snapshot[name]
            return HumanizeConfig(**values)
        except Exception as exc:  # noqa: BLE001
            logger.warning("角色级拟人设置读取失败，回落全局 user=%s ch=%s: %s",
                           user_key, character_id, exc)
    return HumanizeConfig(**values)
def _check_cross_field(values: dict[str, Any]) -> None:
    if values.get("random_min_ms", 0) > values.get("random_max_ms", 0):
        raise ValueError(
            f"random_min_ms 不得大于 random_max_ms（{values['random_min_ms']} > {values['random_max_ms']}）"
        )
    if values.get("delay_floor_ms", 0) > values.get("delay_ceil_ms", 0):
        raise ValueError(
            f"delay_floor_ms 不得大于 delay_ceil_ms（{values['delay_floor_ms']} > {values['delay_ceil_ms']}）"
        )
    if values.get("read_delay_min_ms", 0) > values.get("read_delay_max_ms", 0):
        raise ValueError(
            f"read_delay_min_ms 不得大于 read_delay_max_ms"
            f"（{values['read_delay_min_ms']} > {values['read_delay_max_ms']}）"
        )
def validate_payload(values: dict[str, Any]) -> dict[str, Any]:
    mode = values.get("delay_mode")
    if mode is None:
        mode = DEFAULTS["delay_mode"]
    if mode not in DELAY_MODES:
        raise ValueError(f"delay_mode 非法: {mode!r}；可选 {DELAY_MODES}")
    out: dict[str, Any] = {"delay_mode": mode}
    for key, (lo, hi) in INT_BOUNDS.items():
        value = values.get(key)
        if value is None:
            value = DEFAULTS[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{key} 必须是整数，收到 {type(value).__name__}")
        if value < lo or value > hi:
            raise ValueError(f"{key} 越界: {value}（允许 {lo}..{hi}）")
        out[key] = int(value)
    for key in ("proactive_split", "read_delay_enabled", "typing_enabled"):
        value = values.get(key)
        if value is None:
            value = DEFAULTS[key]
        if not isinstance(value, bool):
            raise ValueError(f"{key} 必须是布尔值，收到 {type(value).__name__}")
        out[key] = value
    cap = values.get("max_segments")
    if cap is None:
        cap = MAX_SEGMENTS
    if isinstance(cap, bool) or not isinstance(cap, int) or cap not in SEGMENT_CAP_CHOICES:
        raise ValueError(f"max_segments 仅支持 {list(SEGMENT_CAP_CHOICES)}，收到 {cap!r}")
    out["max_segments"] = cap
    _check_cross_field(out)
    return out
def _validate_partial(payload: dict[str, Any]) -> None:
    for key, value in payload.items():
        field = _FIELD_BY_NAME.get(key)
        if field is None or not field.writable:
            raise ValueError(f"未知或只读的拟人度字段: {key!r}；可写字段为 {list(WRITABLE_FIELDS)}")
        if field.type == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{key} 必须是布尔值，收到 {type(value).__name__}")
            continue
        if field.type == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key} 必须是整数，收到 {type(value).__name__}")
            if key == "max_segments":
                if value not in SEGMENT_CAP_CHOICES:
                    raise ValueError(
                        f"max_segments 仅支持 {list(SEGMENT_CAP_CHOICES)}，收到 {value!r}"
                    )
                continue
            lo, hi = field.bounds or (0, 0)
            if value < lo or value > hi:
                raise ValueError(f"{key} 越界: {value}（允许 {lo}..{hi}）")
            continue
        if key == "delay_mode" and value not in DELAY_MODES:
            raise ValueError(f"delay_mode 非法: {value!r}；可选 {DELAY_MODES}")
def write_humanize(**partial: Any) -> HumanizeConfig:
    payload = {k: v for k, v in partial.items() if v is not None}
    unknown = sorted(set(payload) - set(WRITABLE_FIELDS))
    if unknown:
        raise ValueError(f"未知的拟人度字段: {unknown}；可写字段为 {list(WRITABLE_FIELDS)}")
    _validate_partial(payload)
    def _mutate(data: dict[str, Any]) -> None:
        block = data.get(_HUMANIZE_KEY)
        if not isinstance(block, dict):
            logger.warning("humanize 块非 dict（%s），按空块重建", type(block).__name__)
            block = {}
        merged: dict[str, Any] = {k: block.get(k) for k in WRITABLE_FIELDS}
        merged.update(payload)
        data[_HUMANIZE_KEY] = validate_payload(merged)
    json_state.update_json(_CONFIG_PATH, _mutate)
    return read_humanize()
