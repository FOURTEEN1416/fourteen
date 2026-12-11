from __future__ import annotations

import logging
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from utils import json_state
from utils.local_time import now_local

logger = logging.getLogger("proactive.frequency")
class FrequencyAdapter:
    def __init__(
        self,
        normal_daily: int = 8,
        low_daily: int = 3,
        min_weekly: int = 1,
        override_max_daily: int | None = None,
    ):
        self.normal_daily = normal_daily
        self.low_daily = low_daily
        self.min_weekly = min_weekly
        self.override_max_daily = (
            normal_daily if override_max_daily is None else override_max_daily
        )
        self._unanswered_count = 0
        self._current_level = "normal"
    def on_reply_received(self) -> None:
        self._unanswered_count = max(0, self._unanswered_count - 1)
        if self._unanswered_count == 0:
            if self._current_level == "minimal":
                self._current_level = "low"
            elif self._current_level == "low":
                self._current_level = "normal"
    def on_no_reply(self) -> None:
        self._unanswered_count += 1
        if self._unanswered_count >= 5 and self._current_level != "minimal":
            self._current_level = "minimal"
        elif self._unanswered_count >= 3 and self._current_level == "normal":
            self._current_level = "low"
    @property
    def configured_max_daily(self) -> int:
        value = self.override_max_daily if self.override_max_daily is not None else self.normal_daily
        return max(0, int(value))
    def set_max_daily(self, max_daily: int) -> None:
        value = max(0, int(max_daily))
        self.normal_daily = value
        self.override_max_daily = value
    def get_max_daily(self) -> int:
        if self._current_level == "minimal":
            base = self.min_weekly
        elif self._current_level == "low":
            base = self.low_daily
        else:
            base = self.normal_daily
        if self.override_max_daily is not None:
            return max(0, min(int(base), int(self.override_max_daily)))
        return max(0, int(base))
    @property
    def level(self) -> str:
        return self._current_level
    def to_dict(self) -> dict[str, Any]:
        return {
            "current_level": self._current_level,
            "unanswered_count": self._unanswered_count,
            "normal_daily": self.normal_daily,
            "low_daily": self.low_daily,
            "min_weekly": self.min_weekly,
            "override_max_daily": self.override_max_daily,
        }
    def from_dict(self, data: dict[str, Any]) -> None:
        self._current_level = data.get("current_level", self._current_level)
        self._unanswered_count = data.get("unanswered_count", self._unanswered_count)
        self.normal_daily = data.get("normal_daily", self.normal_daily)
        self.low_daily = data.get("low_daily", self.low_daily)
        self.min_weekly = data.get("min_weekly", self.min_weekly)
        if "override_max_daily" in data:
            self.override_max_daily = data.get("override_max_daily")
        else:
            self.override_max_daily = self.normal_daily
class FrequencyController:
    def __init__(
        self,
        max_daily: int = 8,
        min_interval_minutes: int = 30,
        cooldown_after_reply_minutes: int = 10,
    ):
        self.max_daily = max_daily
        self.min_interval = timedelta(minutes=min_interval_minutes)
        self.cooldown = timedelta(minutes=cooldown_after_reply_minutes)
        self._daily_count = 0
        self._last_sent_time: datetime | None = None
        self._last_reply_time: datetime | None = None
        self._last_reset_date: datetime | None = None
    def can_send(self) -> tuple[bool, str]:
        now = datetime.now(tz=timezone.utc)
        today = now_local().date()
        if self._last_reset_date is None or today != self._last_reset_date:
            self._daily_count = 0
            self._last_reset_date = today  # type: ignore[assignment]
        if self._daily_count >= self.max_daily:
            return False, "daily_limit"
        if self._last_sent_time and now - self._last_sent_time < self.min_interval:
            return False, "min_interval"
        if self._last_reply_time and now - self._last_reply_time < self.cooldown:
            return False, "cooldown"
        return True, "ok"
    def record_sent(self) -> None:
        self._daily_count += 1
        self._last_sent_time = datetime.now(tz=timezone.utc)
        if self._last_reset_date is None:
            self._last_reset_date = now_local().date()  # type: ignore[assignment]
    def record_reply(self) -> None:
        self._last_reply_time = datetime.now(tz=timezone.utc)
    def get_state(self) -> dict[str, Any]:
        return {
            "daily_count": self._daily_count,
            "max_daily": self.max_daily,
            "remaining": self.max_daily - self._daily_count,
        }
    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_count": self._daily_count,
            "max_daily": self.max_daily,
            "min_interval_minutes": self.min_interval.total_seconds() / 60,
            "cooldown_minutes": self.cooldown.total_seconds() / 60,
            "last_sent_time": self._last_sent_time.isoformat() if self._last_sent_time else None,
            "last_reply_time": self._last_reply_time.isoformat() if self._last_reply_time else None,
            "last_reset_date": self._last_reset_date.isoformat() if self._last_reset_date else None,
        }
    def from_dict(self, data: dict[str, Any]) -> None:
        self._daily_count = data.get("daily_count", self._daily_count)
        self.max_daily = data.get("max_daily", self.max_daily)
        if "min_interval_minutes" in data:
            self.min_interval = timedelta(minutes=data["min_interval_minutes"])
        if "cooldown_minutes" in data:
            self.cooldown = timedelta(minutes=data["cooldown_minutes"])
        if data.get("last_sent_time"):
            self._last_sent_time = datetime.fromisoformat(data["last_sent_time"])
        if data.get("last_reply_time"):
            self._last_reply_time = datetime.fromisoformat(data["last_reply_time"])
        if data.get("last_reset_date"):
            self._last_reset_date = datetime.fromisoformat(data["last_reset_date"]).date()  # type: ignore[assignment]
        elif self._last_reset_date is None and self._daily_count:
            self._last_reset_date = now_local().date()  # type: ignore[assignment]
DICE_LINE_MAX = 100.0
DICE_GATE_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "dry_run": True,
    "peak_line": 20,
    "offpeak_line": 60,
    "miss_bonus": 10.0,
    "miss_bonus_cap": 40.0,
    "idle_short_minutes": 20,
    "idle_long_minutes": 360,
    "idle_short_factor": 0.15,
    "idle_long_factor": 1.5,
}
DICE_GATE_BOUNDS: dict[str, tuple[float, float]] = {
    "peak_line": (0.0, 100.0),
    "offpeak_line": (0.0, 100.0),
    "miss_bonus": (0.0, 40.0),
    "miss_bonus_cap": (0.0, 40.0),
    "idle_short_minutes": (0.0, 1440.0),
    "idle_long_minutes": (1.0, 10080.0),
    "idle_short_factor": (0.0, 1.0),
    "idle_long_factor": (1.0, 10.0),
}
DICE_GATE_PRODUCTION_WIRED = True
def _config_path() -> Path:
    from proactive.scheduler import ProactiveScheduler
    return Path(ProactiveScheduler._CONFIG_PATH)
def empty_dice_gate_state() -> dict[str, Any]:
    return {
        "dry": {"rolls": 0, "would_send": 0, "would_skip": 0, "miss_streak": 0, "last": None},
        "live": {"rolls": 0, "hits": 0, "skips": 0, "miss_streak": 0, "last": None},
    }
def is_peak_time(now: datetime) -> bool:
    weekday = now.weekday()
    if weekday >= 5:
        return False
    hour = now.hour
    return (9 <= hour < 12) or (14 <= hour < 18)
def dice_timing_factor(
    idle_minutes: float,
    *,
    idle_short_minutes: float = 20.0,
    idle_long_minutes: float = 360.0,
    idle_short_factor: float = 0.15,
    idle_long_factor: float = 1.5,
) -> float:
    try:
        idle = float(idle_minutes)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(idle):
        return 1.0
    if idle < float(idle_short_minutes):
        return float(idle_short_factor)
    if idle > float(idle_long_minutes):
        return float(idle_long_factor)
    return 1.0
def dice_base_line(now: datetime, *, peak_line: float = 20.0, offpeak_line: float = 60.0) -> float:
    return float(peak_line) if is_peak_time(now) else float(offpeak_line)
def dice_hit_line(
    *,
    base_line: float,
    timing_factor: float,
    miss_streak: int,
    miss_bonus: float = 10.0,
    miss_bonus_cap: float = 40.0,
) -> float:
    try:
        streak = max(0, int(miss_streak or 0))
    except (TypeError, ValueError):
        streak = 0
    bonus = min(float(miss_bonus_cap), streak * float(miss_bonus))
    line = float(base_line) * float(timing_factor) + max(0.0, bonus)
    return min(DICE_LINE_MAX, line)
def roll_percent(rng: Callable[[], float] = random.random) -> float:
    try:
        value = float(rng())
    except Exception:  # noqa: BLE001
        return 100.0
    if not math.isfinite(value):
        return 100.0
    return max(0.0, min(100.0, value * 100.0))
@dataclass(frozen=True)
class DiceRollResult:
    hit: bool
    roll: float
    line: float
    peak: bool
    base_line: float
    timing_factor: float
    idle_minutes: float
    streak_before: int
    next_streak: int
    def to_payload(self) -> dict[str, Any]:
        return {
            "hit": self.hit,
            "roll": round(self.roll, 2),
            "line": round(self.line, 2),
            "peak": self.peak,
            "base_line": round(self.base_line, 2),
            "timing_factor": round(self.timing_factor, 3),
            "idle_minutes": round(self.idle_minutes, 1),
            "streak_before": self.streak_before,
            "next_streak": self.next_streak,
        }
def evaluate_dice_roll(
    *,
    now: datetime,
    idle_minutes: float,
    miss_streak: int,
    config: dict[str, Any] | None = None,
    rng: Callable[[], float] = random.random,
) -> DiceRollResult:
    cfg = normalize_dice_gate_config(config) if config is not None else dict(DICE_GATE_DEFAULTS)
    streak = max(0, int(miss_streak or 0))
    peak = is_peak_time(now)
    base = dice_base_line(
        now, peak_line=cfg["peak_line"], offpeak_line=cfg["offpeak_line"],
    )
    factor = dice_timing_factor(
        idle_minutes,
        idle_short_minutes=cfg["idle_short_minutes"],
        idle_long_minutes=cfg["idle_long_minutes"],
        idle_short_factor=cfg["idle_short_factor"],
        idle_long_factor=cfg["idle_long_factor"],
    )
    line = dice_hit_line(
        base_line=base,
        timing_factor=factor,
        miss_streak=streak,
        miss_bonus=cfg["miss_bonus"],
        miss_bonus_cap=cfg["miss_bonus_cap"],
    )
    roll = roll_percent(rng)
    hit = roll < line
    return DiceRollResult(
        hit=hit,
        roll=roll,
        line=line,
        peak=peak,
        base_line=base,
        timing_factor=factor,
        idle_minutes=float(idle_minutes or 0.0),
        streak_before=streak,
        next_streak=0 if hit else streak + 1,
    )
def normalize_dice_gate_config(raw: Any) -> dict[str, Any]:
    block = raw if isinstance(raw, dict) else {}
    cfg: dict[str, Any] = {}
    for key, default in DICE_GATE_DEFAULTS.items():
        value = block.get(key)
        if isinstance(default, bool):
            cfg[key] = value if isinstance(value, bool) else default
            continue
        if isinstance(default, int):
            cfg[key] = value if isinstance(value, int) and not isinstance(value, bool) else default
        else:
            cfg[key] = (
                float(value)
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                else default
            )
        lo, hi = DICE_GATE_BOUNDS[key]
        if not (lo <= float(cfg[key]) <= hi):
            cfg[key] = default
    if cfg["idle_long_minutes"] <= cfg["idle_short_minutes"]:
        logger.warning("[dice_gate][step=config] idle_window_inversion fallback")
        cfg["idle_short_minutes"] = DICE_GATE_DEFAULTS["idle_short_minutes"]
        cfg["idle_long_minutes"] = DICE_GATE_DEFAULTS["idle_long_minutes"]
    return cfg
def read_dice_gate_config() -> dict[str, Any]:
    raw = json_state.read_json(_config_path(), default={})
    block = raw.get("dice_gate") if isinstance(raw, dict) else None
    return normalize_dice_gate_config(block)
def write_dice_gate_config(**partial: Any) -> dict[str, Any]:
    payload = {k: v for k, v in partial.items() if v is not None}
    unknown = sorted(set(payload) - set(DICE_GATE_DEFAULTS))
    if unknown:
        raise ValueError(f"未知的 dice_gate 字段: {unknown}")
    for key, value in payload.items():
        default = DICE_GATE_DEFAULTS[key]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise ValueError(f"{key} 必须是 bool，收到 {type(value).__name__}")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} 必须是数字，收到 {type(value).__name__}")
        if isinstance(default, int):
            if not isinstance(value, int):
                raise ValueError(f"{key} 必须是整数，收到 {type(value).__name__}")
        else:
            payload[key] = float(value)
        lo, hi = DICE_GATE_BOUNDS[key]
        if not (lo <= float(value) <= hi):
            raise ValueError(f"{key} 越界: {value!r}（允许 {lo}..{hi}）")
    merged = {**read_dice_gate_config(), **payload}
    if merged["idle_long_minutes"] <= merged["idle_short_minutes"]:
        raise ValueError(
            "idle_long_minutes 必须大于 idle_short_minutes"
            f"（当前 {merged['idle_long_minutes']} <= {merged['idle_short_minutes']}）"
        )
    def _mutate(data: dict[str, Any]) -> None:
        data["dice_gate"] = {k: merged[k] for k in DICE_GATE_DEFAULTS}
    json_state.update_json(_config_path(), _mutate)
    return read_dice_gate_config()
