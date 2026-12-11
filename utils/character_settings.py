from __future__ import annotations

import json
import logging
import math
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("character_settings")
_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "sqlite.db"
TABLE = "user_character_settings"
GROUPS: tuple[str, ...] = ("reply", "humanize", "proactive", "llm", "dice", "topic")
@dataclass(frozen=True)
class SettingField:
    name: str
    type: str
    default: Any
    group: str
    bounds: tuple[float, float] | None = None
    choices: tuple[str, ...] | None = None
    max_len: int | None = None
    label: str = ""
SETTING_FIELDS: tuple[SettingField, ...] = (
    SettingField("reply_mode", "str", "", "reply",
                 choices=("", "immersive", "novel"), label="回复模式（空=跟随全局）"),
    SettingField("delay_mode", "str", "dynamic", "humanize",
                 choices=("dynamic", "fixed", "random", "off"), label="段间延时模式"),
    SettingField("per_char_ms", "int", 45, "humanize", (5, 200), label="逐字每字毫秒"),
    SettingField("fixed_ms", "int", 600, "humanize", (0, 5000), label="固定延时毫秒"),
    SettingField("random_min_ms", "int", 400, "humanize", (0, 10000), label="随机区间下界"),
    SettingField("random_max_ms", "int", 1600, "humanize", (0, 10000), label="随机区间上界"),
    SettingField("delay_floor_ms", "int", 400, "humanize", (0, 10000), label="延时下钳"),
    SettingField("delay_ceil_ms", "int", 1600, "humanize", (0, 60000), label="延时上钳"),
    SettingField("bracket_delay_ms", "int", 0, "humanize", (0, 5000), label="括号段延时"),
    SettingField("proactive_split", "bool", False, "humanize", label="主动消息拆句"),
    SettingField("max_segments", "int", 3, "humanize", (2, 4), label="单次拆条上限"),
    SettingField("read_delay_enabled", "bool", True, "humanize", label="生成前阅读延迟"),
    SettingField("read_delay_min_ms", "int", 1000, "humanize", (0, 30000), label="阅读延迟下界"),
    SettingField("read_delay_max_ms", "int", 6000, "humanize", (0, 60000), label="阅读延迟上界"),
    SettingField("read_delay_chars_per_second", "int", 0, "humanize", (0, 100), label="阅读速度"),
    SettingField("read_delay_max_total_ms", "int", 30000, "humanize", (0, 120000), label="阅读延迟总上限"),
    SettingField("read_delay_channel_cap_ms", "int", 5000, "humanize", (0, 60000), label="无typing封顶"),
    SettingField("typing_enabled", "bool", True, "humanize", label="输入状态(typing)"),
    SettingField("typo_rate", "int", 0, "humanize", (0, 100), label="沉浸式口误概率"),
    SettingField("enabled", "bool", True, "proactive", label="主动消息总开关"),
    SettingField("paused", "bool", False, "proactive", label="暂停"),
    SettingField("threshold", "float", 2.0, "proactive", (0, 20), label="紧迫阈值"),
    SettingField("max_daily_messages", "int", 8, "proactive", (1, 200), label="每日上限"),
    SettingField("min_interval_minutes", "int", 30, "proactive", (0, 1440), label="最小间隔"),
    SettingField("cooldown_after_reply_minutes", "int", 15, "proactive", (0, 1440), label="回复后冷却"),
    SettingField("quiet_hours_start", "int", 23, "proactive", (0, 23), label="免打扰开始"),
    SettingField("quiet_hours_end", "int", 7, "proactive", (0, 23), label="免打扰结束"),
    SettingField("llm_enabled", "bool", True, "llm", label="启用 LLM 主动决策"),
    SettingField("respect_quiet_hours", "bool", True, "llm", label="免打扰写入 prompt"),
    SettingField("intensity", "str", "normal", "llm",
                 choices=("low", "normal", "high"), label="力度"),
    SettingField("style_hint", "str", "", "llm", max_len=200, label="风格提示"),
    SettingField("character_hint", "str", "", "llm", max_len=200, label="角色补充提示"),
    SettingField("jitter_seconds", "int", 120, "llm", (0, 900), label="等待窗抖动(秒)"),
    SettingField("dice_enabled", "bool", False, "dice", label="启用骰子闸"),
    SettingField("dice_dry_run", "bool", True, "dice", label="干跑"),
    SettingField("peak_line", "int", 20, "dice", (0, 100), label="峰时命中线"),
    SettingField("offpeak_line", "int", 60, "dice", (0, 100), label="谷时命中线"),
    SettingField("miss_bonus", "float", 10.0, "dice", (0, 40), label="连没中加成"),
    SettingField("miss_bonus_cap", "float", 40.0, "dice", (0, 40), label="加成上限"),
    SettingField("idle_short_minutes", "int", 20, "dice", (0, 1440), label="短空闲阈值"),
    SettingField("idle_long_minutes", "int", 360, "dice", (1, 10080), label="长空闲阈值"),
    SettingField("idle_short_factor", "float", 0.15, "dice", (0, 1), label="短空闲因子"),
    SettingField("idle_long_factor", "float", 1.5, "dice", (1, 10), label="长空闲因子"),
    SettingField("topic_enabled", "bool", True, "topic", label="话题状态机"),
    SettingField("llm_judge_enabled", "bool", True, "topic", label="稀疏 LLM 判定"),
)
_FIELD_BY_NAME: dict[str, SettingField] = {f.name: f for f in SETTING_FIELDS}
STATIC_DEFAULTS: dict[str, Any] = {f.name: f.default for f in SETTING_FIELDS}
FIELDS_BY_GROUP: dict[str, tuple[str, ...]] = {
    g: tuple(f.name for f in SETTING_FIELDS if f.group == g) for g in GROUPS
}
def _conn() -> sqlite3.Connection:
    path = Path(_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn
def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            user_key     TEXT NOT NULL,
            character_id TEXT NOT NULL,
            config       TEXT NOT NULL,
            updated_at   TEXT NOT NULL,
            PRIMARY KEY (user_key, character_id)
        )
        """
    )
def global_defaults() -> dict[str, Any]:
    values = dict(STATIC_DEFAULTS)
    try:
        from utils.humanize_config import read_humanize
        g = read_humanize(None)
        for name in FIELDS_BY_GROUP["humanize"]:
            if hasattr(g, name):
                values[name] = getattr(g, name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("humanize 全局默认读取失败（用静态默认）: %s", exc)
    try:
        from utils.proactive_config import global_config
        g = global_config()
        for name in FIELDS_BY_GROUP["proactive"]:
            if name in g:
                values[name] = g[name]
    except Exception as exc:  # noqa: BLE001
        logger.debug("proactive 全局默认读取失败（用静态默认）: %s", exc)
    try:
        from utils.json_state import read_json
        from utils.project_paths import project_path
        block = read_json(project_path("data", "scheduler_config.json"), default={})
        llm = (block or {}).get("llm_proactive") if isinstance(block, dict) else None
        if isinstance(llm, dict):
            for name in FIELDS_BY_GROUP["llm"]:
                key = "enabled" if name == "llm_enabled" else name
                if key in llm:
                    values[name] = llm[key]
    except Exception as exc:  # noqa: BLE001
        logger.debug("llm_proactive 全局默认读取失败（用静态默认）: %s", exc)
    try:
        from utils.json_state import read_json
        from utils.project_paths import project_path
        block = read_json(project_path("data", "scheduler_config.json"), default={})
        dice = (block or {}).get("dice_gate") if isinstance(block, dict) else None
        if isinstance(dice, dict):
            for name in FIELDS_BY_GROUP["dice"]:
                key = name[5:] if name.startswith("dice_") else name
                if key in dice:
                    values[name] = dice[key]
    except Exception as exc:  # noqa: BLE001
        logger.debug("dice_gate 全局默认读取失败（用静态默认）: %s", exc)
    try:
        from utils.topic_state import read_topic_config
        t = read_topic_config()
        if "enabled" in t:
            values["topic_enabled"] = t["enabled"]
        if "llm_judge_enabled" in t:
            values["llm_judge_enabled"] = t["llm_judge_enabled"]
    except Exception as exc:  # noqa: BLE001
        logger.debug("topic_state 全局默认读取失败（用静态默认）: %s", exc)
    return _sanitize(values)
def _coerce(name: str, value: Any) -> Any:
    field = _FIELD_BY_NAME.get(name)
    if field is None:
        raise ValueError(f"未知设置字段: {name}")
    if field.type == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{name} 必须是布尔值，收到 {type(value).__name__}")
        return value
    if field.type == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} 必须是整数，收到 {type(value).__name__}")
        if field.bounds is not None:
            lo, hi = field.bounds
            if not (lo <= value <= hi):
                raise ValueError(f"{name} 越界: {value}（允许 {lo}..{hi}）")
        return value
    if field.type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} 必须是数字，收到 {type(value).__name__}")
        f = float(value)
        if not math.isfinite(f):
            raise ValueError(f"{name} 不能是 NaN/Inf")
        if field.bounds is not None:
            lo, hi = field.bounds
            if not (lo <= f <= hi):
                raise ValueError(f"{name} 越界: {f}（允许 {lo}..{hi}）")
        return f
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串，收到 {type(value).__name__}")
    if field.choices is not None and value not in field.choices:
        raise ValueError(f"{name} 非法取值: {value!r}（允许 {field.choices}）")
    if field.max_len is not None and len(value) > field.max_len:
        raise ValueError(f"{name} 超过最大长度 {field.max_len}")
    return value
def _sanitize(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(STATIC_DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for name, value in raw.items():
        field = _FIELD_BY_NAME.get(name)
        if field is None:
            continue
        try:
            if field.type == "bool":
                out[name] = value if isinstance(value, bool) else field.default
            elif field.type == "int":
                ok = isinstance(value, int) and not isinstance(value, bool)
                if not ok:
                    continue
                lo, hi = field.bounds or (value, value)
                out[name] = value if lo <= value <= hi else field.default
            elif field.type == "float":
                ok = isinstance(value, (int, float)) and not isinstance(value, bool)
                if not ok:
                    continue
                f = float(value)
                lo, hi = field.bounds or (f, f)
                out[name] = f if math.isfinite(f) and lo <= f <= hi else field.default
            else:
                if not isinstance(value, str):
                    continue
                if field.choices is not None and value not in field.choices:
                    out[name] = field.default
                elif field.max_len is not None and len(value) > field.max_len:
                    out[name] = value[: field.max_len]
                else:
                    out[name] = value
        except Exception:  # noqa: BLE001
            continue
    _heal_cross(out)
    return out
def _heal_cross(values: dict[str, Any]) -> None:
    if values["random_min_ms"] > values["random_max_ms"]:
        values["random_min_ms"] = STATIC_DEFAULTS["random_min_ms"]
        values["random_max_ms"] = STATIC_DEFAULTS["random_max_ms"]
    if values["delay_floor_ms"] > values["delay_ceil_ms"]:
        values["delay_floor_ms"] = STATIC_DEFAULTS["delay_floor_ms"]
        values["delay_ceil_ms"] = STATIC_DEFAULTS["delay_ceil_ms"]
    if values["read_delay_min_ms"] > values["read_delay_max_ms"]:
        values["read_delay_min_ms"] = STATIC_DEFAULTS["read_delay_min_ms"]
        values["read_delay_max_ms"] = STATIC_DEFAULTS["read_delay_max_ms"]
def _check_cross(values: dict[str, Any]) -> None:
    if values["random_min_ms"] > values["random_max_ms"]:
        raise ValueError("random_min_ms 不得大于 random_max_ms")
    if values["delay_floor_ms"] > values["delay_ceil_ms"]:
        raise ValueError("delay_floor_ms 不得大于 delay_ceil_ms")
    if values["read_delay_min_ms"] > values["read_delay_max_ms"]:
        raise ValueError("read_delay_min_ms 不得大于 read_delay_max_ms")
def _validate_pairs() -> None:
    names = [f.name for f in SETTING_FIELDS]
    assert len(names) == len(set(names)), "SETTING_FIELDS 存在重名"
    for f in SETTING_FIELDS:
        assert f.group in GROUPS, f"未知分组: {f.group}"
_validate_pairs()
def _row_config(conn: sqlite3.Connection, user_key: str, character_id: str) -> dict[str, Any] | None:
    cur = conn.execute(
        f"SELECT config FROM {TABLE} WHERE user_key = ? AND character_id = ?",
        (user_key, character_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError):
        logger.warning("[character_settings] 行内 JSON 损坏，回落出厂默认 user=%s ch=%s",
                       user_key, character_id)
        return None
    return data if isinstance(data, dict) else None
def _upsert(conn: sqlite3.Connection, user_key: str, character_id: str, values: dict[str, Any]) -> None:
    from datetime import datetime, timezone
    now = datetime.now(tz=timezone.utc).isoformat()
    conn.execute(
        f"""
        INSERT INTO {TABLE} (user_key, character_id, config, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_key, character_id)
        DO UPDATE SET config = excluded.config, updated_at = excluded.updated_at
        """,
        (user_key, character_id, json.dumps(values, ensure_ascii=False, sort_keys=True), now),
    )
def read(user_key: str, character_id: str) -> dict[str, Any]:
    uk = str(user_key or "").strip()
    cid = str(character_id or "").strip()
    if not uk:
        raise ValueError("user_key 不能为空")
    if not cid:
        raise ValueError("character_id 不能为空")
    with closing(_conn()) as conn, conn:
        _ensure_table(conn)
        raw = _row_config(conn, uk, cid)
        if raw is None:
            values = _seed_values()
            _upsert(conn, uk, cid, values)
            return values
        merged = {**global_defaults(), **{k: v for k, v in raw.items() if k in _FIELD_BY_NAME}}
        values = _sanitize(merged)
        if set(raw) != set(values):
            _upsert(conn, uk, cid, values)
        return values
def write(user_key: str, character_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    uk = str(user_key or "").strip()
    cid = str(character_id or "").strip()
    if not uk:
        raise ValueError("user_key 不能为空")
    if not cid:
        raise ValueError("character_id 不能为空")
    if not isinstance(patch, dict):
        raise ValueError("patch 必须是对象")
    unknown = sorted(set(patch) - set(_FIELD_BY_NAME))
    if unknown:
        raise ValueError(f"未知设置字段: {unknown}")
    coerced = {name: _coerce(name, value) for name, value in patch.items()}
    current = read(uk, cid)
    merged = {**current, **coerced}
    _check_cross(merged)
    with closing(_conn()) as conn, conn:
        _ensure_table(conn)
        _upsert(conn, uk, cid, merged)
    return merged
def reset(user_key: str, character_id: str) -> bool:
    uk = str(user_key or "").strip()
    cid = str(character_id or "").strip()
    if not uk or not cid:
        raise ValueError("user_key / character_id 不能为空")
    with closing(_conn()) as conn, conn:
        _ensure_table(conn)
        cur = conn.execute(
            f"DELETE FROM {TABLE} WHERE user_key = ? AND character_id = ?", (uk, cid)
        )
        return cur.rowcount > 0
def has_row(user_key: str, character_id: str) -> bool:
    with closing(_conn()) as conn, conn:
        _ensure_table(conn)
        cur = conn.execute(
            f"SELECT 1 FROM {TABLE} WHERE user_key = ? AND character_id = ?",
            (str(user_key).strip(), str(character_id).strip()),
        )
        return cur.fetchone() is not None
def _seed_values() -> dict[str, Any]:
    return global_defaults()
def seed_from_defaults(user_key: str, character_id: str) -> dict[str, Any]:
    uk = str(user_key or "").strip()
    cid = str(character_id or "").strip()
    if not uk or not cid:
        raise ValueError("user_key / character_id 不能为空")
    values = _seed_values()
    with closing(_conn()) as conn, conn:
        _ensure_table(conn)
        _upsert(conn, uk, cid, values)
    return values
def backfill_pairs(pairs: Iterable[tuple[str, str]]) -> int:
    created = 0
    for user_key, character_id in pairs:
        uk, cid = str(user_key or "").strip(), str(character_id or "").strip()
        if not uk or not cid:
            continue
        if has_row(uk, cid):
            continue
        seed_from_defaults(uk, cid)
        created += 1
    return created
def group_of(name: str) -> str:
    field = _FIELD_BY_NAME.get(name)
    if field is None:
        raise ValueError(f"未知设置字段: {name}")
    return field.group
def sanitize_patch(patch: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(patch, dict):
        return out
    for name, value in patch.items():
        if name not in _FIELD_BY_NAME:
            continue
        try:
            out[name] = _coerce(name, value)
        except ValueError:
            logger.debug("迁移跳过非法字段 %r=%r", name, value)
    return out
__all__ = [
    "TABLE",
    "GROUPS",
    "SETTING_FIELDS",
    "STATIC_DEFAULTS",
    "FIELDS_BY_GROUP",
    "global_defaults",
    "read",
    "write",
    "reset",
    "has_row",
    "seed_from_defaults",
    "backfill_pairs",
    "group_of",
    "sanitize_patch",
]
