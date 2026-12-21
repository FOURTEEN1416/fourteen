from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import json
import logging
import math
import os
import random
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from proactive.ase_engine import _local_now, sanitize_message
from utils import character_resolver, json_state
from utils import proactive_config as proactive_config_mod
from utils import session_key as session_key_mod
from utils.project_paths import project_path
from utils.reply_mode import read_reply_mode

logger = logging.getLogger("scheduler")
_SLOW_JOB_WARN_SECONDS = 30.0
def apply_wait_jitter(
    now: float,
    wait_minutes: int,
    jitter_seconds: float,
    *,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    base = float(now) + float(wait_minutes) * 60.0
    if jitter_seconds <= 0:
        return base
    return base + float(rng(0.0, float(jitter_seconds)))
def _classify_deliver_error(err: str) -> str:
    e = str(err or "")
    if not e:
        return ""
    if "send_api_rejected" in e or "prepare failed" in e:
        return "|window_rejected"
    if "channel_unavailable" in e or "通道不可用" in e:
        return "|channel_down"
    if "quiet_hours" in e:
        return "|quiet_hours"
    return "|send_error"
_TICK_CONCURRENCY_DEFAULT = 4
_LEDGER_TTL_SECONDS = 7 * 86400.0
_JUDGE_STASH_CAP = 64
_LEDGER_EVICT_DISABLED = {"0", "false", "off", "no"}
_DELIVER_CIRCUIT_THRESHOLD = 5
_DELIVER_CIRCUIT_BASE_MINUTES = 30
_DELIVER_CIRCUIT_MAX_MINUTES = 360
_CIRCUIT_DISABLED = {"0", "false", "off", "no"}
_TARGET_GATE_DISABLED = {"0", "false", "off", "no"}
_CONTENT_REJECT_OUTCOMES = frozenset({"guard_intercepted", "judge_rejected"})
def _deliver_circuit_enabled() -> bool:
    return str(os.environ.get("PROACTIVE_DELIVER_CIRCUIT", "1")).strip().lower() not in (
        _CIRCUIT_DISABLED
    )
def _target_eligibility_enabled() -> bool:
    return str(
        os.environ.get("PROACTIVE_TARGET_ELIGIBILITY", "1")
    ).strip().lower() not in _TARGET_GATE_DISABLED
def _memory_curator_cron() -> tuple[int, int]:
    raw = str(os.environ.get("AI_GF_MEMORY_CURATOR_AT", "")).strip()
    if not raw:
        return 3, 40
    try:
        hour_s, _, minute_s = raw.partition(":")
        hour = int(hour_s.strip())
        minute = int(minute_s.strip()) if minute_s.strip() else 0
    except ValueError:
        return 3, 40
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return 3, 40
    return hour, minute
_FIXED_NIGHT_CRONS: dict[str, tuple[int, int]] = {
    "daily_maintenance": (0, 5),
    "daily_reset": (0, 0),
}
_NIGHT_CRON_STAGGER_STEP_MINUTES = 7
def _resolve_memory_curator_cron() -> tuple[int, int]:
    hour, minute = _memory_curator_cron()
    occupied = dict(_FIXED_NIGHT_CRONS)
    final = (hour, minute)
    for _ in range(60):
        if final not in occupied.values():
            break
        total = (
            final[0] * 60 + final[1] + _NIGHT_CRON_STAGGER_STEP_MINUTES
        ) % 1440
        final = (total // 60, total % 60)
    if final != (hour, minute):
        hit = [name for name, hm in occupied.items() if hm == (hour, minute)]
        logger.warning(
            "memory_curator 配置时刻 %02d:%02d 与夜间任务(%s)同分钟，"
            "自动错开到 %02d:%02d（夜间 LLM 叠加防护）",
            hour, minute, ",".join(hit) or "unknown", final[0], final[1],
        )
    return final
_CHARACTERS_DIR = project_path("config", "characters")
try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    HAS_APSCHEDULER = True
except ImportError:
    HAS_APSCHEDULER = False
    logger.warning("APScheduler not installed, scheduler disabled")
def run_achievement_maintenance() -> int:
    import json as _json

    from api.achievement_engine import recalculate_achievements
    from api.database import _async_session as _ach_session_factory
    from api.path_security import sanitize_id as _sanitize_id
    characters_dir = _CHARACTERS_DIR
    if not characters_dir.exists():
        return 0
    ids: list[str] = []
    for card_file in characters_dir.glob("*.json"):
        try:
            data = _json.loads(card_file.read_text(encoding="utf-8"))
            cid = _sanitize_id(str(data.get("id", "")))
            if cid:
                ids.append(cid)
        except Exception:  # noqa: BLE001
            logger.warning("成就兜底跳过无法解析的角色文件: %s", card_file.name)
    async def _recalc_all() -> None:
        async with _ach_session_factory() as session:
            for cid in ids:
                try:
                    await recalculate_achievements(session, cid)
                except Exception:  # noqa: BLE001
                    logger.warning("成就兜底重算失败: %s", cid, exc_info=True)
    asyncio.run(_recalc_all())
    return len(ids)
class ProactiveScheduler:
    def __init__(
        self,
        ase_engine: Any | None = None,
        send_message_func: Callable[[str], None] | None = None,
        daily_maintenance_func: Callable[[], None] | None = None,
    ):
        self.ase = ase_engine
        self._send = send_message_func
        self._daily_maintenance = daily_maintenance_func
        self._llm_provider: Any | None = None
        self._session_llm_resolver: Callable | None = None
        self._memory: Any | None = None
        self._llm_proactive_next_ok: dict[str, float] = {}
        self._judge_recent: dict[str, list[str]] = {}
        self._judge_topic: dict[str, str] = {}
        self._deliver_fail_counts: dict[str, int] = {}
        self._deliver_circuit_open: dict[str, float] = {}
        self._delivery_loop_getter: Callable[[], Any] | None = None
        self._disabled_event_day: dict[str, str] = {}
        self._wait_window_event_day: dict[str, str] = {}
        self._quiet_event_day: dict[str, str] = {}
        self._model_degraded_event_day: dict[str, str] = {}
        self._gate_skip_event_day: dict[str, str] = {}
        self._last_deliver_error: str = ""
        self._ledger_lock = threading.Lock()
        self._last_deliver_errors: dict[str, str] = {}
        self._last_deliver_outcomes: dict[str, str] = {}
        self._deliver_fail_seen: dict[str, float] = {}
        self._scheduler: Any = None
        self._active_tasks: dict[str, bool] = {}
        self._last_emotion_decay: datetime | None = self._load_last_emotion_decay()
        self._channels: dict[str, Callable[[], Any]] = {}
        self._channel_instances: dict[str, Callable | None] = {}
        self._health_check_interval = 60
        self._reminder_task: Callable[[], None] | None = None
        self._quiet_hours = (23, 7)
        self._paused = False
        self._important_dates_sent: set[str] = set()
        self._curator_enabled = True
        self._vault_enabled = False
        self._vault_interval_min = 60
        self._load_config_file()
        self._load_throttle_ledger()
        logger.info("ProactiveScheduler initialized (APScheduler=%s)", HAS_APSCHEDULER)
    def set_llm_provider(self, llm: Any | None) -> None:
        self._llm_provider = llm
    def set_session_llm_resolver(self, resolver: Callable) -> None:
        self._session_llm_resolver = resolver
    def set_memory(self, memory: Any | None) -> None:
        self._memory = memory
    def _resolve_memory(self) -> Any | None:
        if self._memory is not None:
            return self._memory
        try:
            from api.deps import deps
            orch = getattr(deps, "orch", None)
            comps = getattr(orch, "components", None)
            if isinstance(comps, dict):
                return comps.get("memory")
        except Exception:  # noqa: BLE001
            pass
        return None
    def _record_outbound(
        self, message: str, session_key: str | None, character_id: str | None = None,
        channel: str = "proactive",
    ) -> None:
        if not session_key:
            return
        mem = self._resolve_memory()
        record = getattr(mem, "record_outbound_message", None)
        if record is None:
            return
        try:
            record(
                message=message,
                session_id=str(session_key),
                character_id=self._resolve_character_id(str(session_key)) if character_id is None else character_id,
                channel=str(channel or "proactive"),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("主动消息回写历史失败 session=%s: %s", session_key, e)
    @staticmethod
    def _resolve_character_id(session_key: str) -> str:
        try:
            from api.deps import deps
            gf = getattr(deps, "gf", None)
        except Exception:  # noqa: BLE001
            gf = None
        cid = character_resolver.resolve_character_id(session_key, gf)
        if character_resolver.is_builtin(cid):
            return session_key_mod.character_suffix_of(session_key) or cid
        return cid
    def _resolve_proactive_llm(self, eng: Any | None = None) -> Any | None:
        if self._llm_provider is not None:
            return self._llm_provider
        if eng is not None:
            llm = getattr(eng, "_llm", None)
            if llm is not None:
                return llm
        try:
            from api.deps import deps
            orch = getattr(deps, "orch", None)
            comps = getattr(orch, "components", None)
            if isinstance(comps, dict):
                return comps.get("llm")
        except Exception:  # noqa: BLE001
            pass
        return None
    def _primary_model_ok(self) -> bool:
        llm = getattr(self, "_llm_provider", None)
        if llm is None:
            with contextlib.suppress(Exception):
                from api.deps import deps
                comps = getattr(getattr(deps, "orch", None), "components", None)
                if isinstance(comps, dict):
                    llm = comps.get("llm")
        if llm is None:
            return True
        try:
            status = getattr(llm, "primary_provider_status", None)
            if not callable(status):
                return True
            return bool(status()[1])
        except Exception:  # noqa: BLE001
            return True
    def _record_model_degraded(self, user_key: str, character_id: str = "") -> None:
        from proactive.ase_engine import _local_now
        today_m = _local_now().date().isoformat()
        degraded_day = getattr(self, "_model_degraded_event_day", None)
        if degraded_day is None:
            degraded_day = self._model_degraded_event_day = {}
        _first_today = False
        with self._ledger_scope():
            if degraded_day.get(str(user_key)) != today_m:
                degraded_day[str(user_key)] = today_m
                _first_today = True
        if _first_today:
            from shisi.agent_plane.runtime import append_proactive_event
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="model_degraded",
                character_id=character_id or self._resolve_character_id(str(user_key)),
            )
            self._persist_throttle_ledger()
        logger.debug("proactive 首选模型不可用（禁降级跳过）user=%s", user_key)
    def _emit_skip_event_daily(
        self,
        user_key: str,
        reason: str,
        *,
        character_id: str = "",
        wait_minutes: int | None = None,
        message: str = "",
    ) -> bool:
        from proactive.ase_engine import _local_now
        today_s = _local_now().date().isoformat()
        dedup_key = f"{user_key}|{reason}"
        day_map = getattr(self, "_gate_skip_event_day", None)
        if day_map is None:
            day_map = self._gate_skip_event_day = {}
        _first_today = False
        with self._ledger_scope():
            if day_map.get(dedup_key) != today_s:
                day_map[dedup_key] = today_s
                _first_today = True
        if not _first_today:
            logger.debug("proactive 确定性闸命中（当日已落账，降噪跳过）user=%s reason=%s", user_key, reason)
            return False
        from shisi.agent_plane.runtime import append_proactive_event
        append_proactive_event(
            session_key=user_key,
            sent=False,
            reason=reason,
            wait_minutes=wait_minutes,
            message=message,
            character_id=character_id or self._resolve_character_id(str(user_key)),
        )
        self._persist_throttle_ledger()
        return True
    def _deliver_circuit_active(self, user_key: str) -> bool:
        key = str(user_key or "")
        now = time.time()
        with self._ledger_scope():
            circuit = getattr(self, "_deliver_circuit_open", None)
            if not isinstance(circuit, dict):
                return False
            until = circuit.get(key)
            if until is None:
                fails = int(self._deliver_fail_counts.get(key, 0) or 0)
                if fails >= _DELIVER_CIRCUIT_THRESHOLD:
                    circuit[key] = now + _DELIVER_CIRCUIT_BASE_MINUTES * 60.0
                    until = circuit[key]
                else:
                    return False
            if now < float(until):
                return True
            circuit[key] = now + 60.0
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if not isinstance(probe_keys, set):
                probe_keys = self._deliver_circuit_probe_keys = set()
            probe_keys.add(key)
        persist = getattr(self, "_persist_throttle_ledger", None)
        if callable(persist):
            persist()
        return False
    def _rearm_deliver_circuit_after_probe(self, user_key: str) -> None:
        key = str(user_key or "")
        probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
        if not isinstance(probe_keys, set) or key not in probe_keys:
            return
        probe_keys.discard(key)
        if not _deliver_circuit_enabled():
            return
        now = time.time()
        with self._ledger_scope():
            fails = int(self._deliver_fail_counts.get(key, 0) or 0)
            if fails >= _DELIVER_CIRCUIT_THRESHOLD:
                cooldown_min = min(
                    _DELIVER_CIRCUIT_BASE_MINUTES
                    * (2 ** (fails - _DELIVER_CIRCUIT_THRESHOLD)),
                    _DELIVER_CIRCUIT_MAX_MINUTES,
                )
            else:
                cooldown_min = _DELIVER_CIRCUIT_BASE_MINUTES
            circuit = getattr(self, "_deliver_circuit_open", None)
            if not isinstance(circuit, dict):
                circuit = self._deliver_circuit_open = {}
            circuit[key] = now + cooldown_min * 60.0
            next_ok = getattr(self, "_llm_proactive_next_ok", None)
            if not isinstance(next_ok, dict):
                next_ok = self._llm_proactive_next_ok = {}
            next_ok[key] = circuit[key]
        persist = getattr(self, "_persist_throttle_ledger", None)
        if callable(persist):
            persist()
        logger.info(
            "proactive 半开探测未投递，重置熔断冷却 user=%s cooldown=%smin",
            key, cooldown_min,
        )
    def _register_deliver_failure(self, user_key: str) -> tuple[int, int]:
        import time as _time
        key = str(user_key or "")
        now = _time.time()
        with self._ledger_scope():
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if isinstance(probe_keys, set):
                probe_keys.discard(key)
            fails = self._deliver_fail_counts.get(key, 0) + 1
            self._deliver_fail_counts[key] = fails
            backoff_min = min(5 * (3 ** (fails - 1)), 120)
            self._llm_proactive_next_ok[key] = now + backoff_min * 60.0
            seen = getattr(self, "_deliver_fail_seen", None)
            if seen is None:
                seen = self._deliver_fail_seen = {}
            seen[key] = now
            if fails >= _DELIVER_CIRCUIT_THRESHOLD and _deliver_circuit_enabled():
                circuit = getattr(self, "_deliver_circuit_open", None)
                if circuit is None:
                    circuit = self._deliver_circuit_open = {}
                cooldown = min(
                    _DELIVER_CIRCUIT_BASE_MINUTES
                    * (2 ** (fails - _DELIVER_CIRCUIT_THRESHOLD)),
                    _DELIVER_CIRCUIT_MAX_MINUTES,
                )
                circuit[key] = now + cooldown * 60.0
                self._llm_proactive_next_ok[key] = circuit[key]
                backoff_min = int(cooldown)
        return fails, backoff_min
    def _clear_deliver_failure(self, user_key: str) -> bool:
        key = str(user_key or "")
        cleared = False
        with self._ledger_scope():
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if isinstance(probe_keys, set):
                probe_keys.discard(key)
            if self._deliver_fail_counts.pop(key, None) is not None:
                cleared = True
            seen = getattr(self, "_deliver_fail_seen", None)
            if isinstance(seen, dict) and seen.pop(key, None) is not None:
                cleared = True
            circuit = getattr(self, "_deliver_circuit_open", None)
            if isinstance(circuit, dict) and circuit.pop(key, None) is not None:
                cleared = True
        return cleared
    def register_channel(self, name: str, sender_factory: Callable[[], Any]) -> None:
        if name in self._channels:
            logger.warning("通道 '%s' 重复注册，将覆盖旧通道", name)
        self._channels[name] = sender_factory
        try:
            instance = sender_factory()
            self._channel_instances[name] = instance
            logger.info("消息通道已注册并初始化: %s", name)
        except Exception as e:
            logger.warning("消息通道初始化失败: %s - %s（稍后重试）", name, e)
            self._channel_instances[name] = None
    def register_reminder_task(self, task: Callable[[], None]) -> None:
        self._reminder_task = task
        if self._scheduler is not None and getattr(self._scheduler, "running", False):
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_reminder_check, "reminder_check"),
                IntervalTrigger(minutes=1),
                id="reminder_check",
                name="提醒到期投递检查",
                replace_existing=True,
                misfire_grace_time=30,
                coalesce=True,
            )
            logger.info("提醒到期投递任务已注册（scheduler 运行中，立即挂载）")
    def _safe_job_wrapper(self, job_fn: Callable, job_name: str) -> Callable:
        def wrapper(*args, **kwargs):
            self._beat_resident_runtime()
            started = time.monotonic()
            logger.debug("[scheduler][step=job_start] job=%s", job_name)
            try:
                return job_fn(*args, **kwargs)
            except Exception as e:
                logger.error("Scheduled job '%s' failed: %s", job_name, e, exc_info=True)
            finally:
                elapsed = time.monotonic() - started
                if elapsed >= _SLOW_JOB_WARN_SECONDS:
                    logger.warning(
                        "[scheduler][step=job_slow] job=%s elapsed=%.1fs",
                        job_name,
                        elapsed,
                    )
                else:
                    logger.debug(
                        "[scheduler][step=job_end] job=%s elapsed=%.1fs",
                        job_name,
                        elapsed,
                    )
        return wrapper
    def _beat_resident_runtime(self) -> None:
        rp = self._plane()
        if rp is None:
            return
        try:
            rp.runtime_beat("scheduler")
        except Exception as e:  # noqa: BLE001
            logger.debug("驻留运行时心跳失败: %s", e)
    def start(self) -> bool:
        if not HAS_APSCHEDULER:
            logger.warning("APScheduler not available, cannot start scheduler")
            return False
        if self._scheduler and self._scheduler.running:
            logger.info("Scheduler already running")
            return True
        try:
            from utils.local_time import _BEIJING
            self._scheduler = BackgroundScheduler(daemon=True, timezone=_BEIJING)
            self._scheduler.add_job(
                self._safe_job_wrapper(self._check_ase, "ase_check"),
                IntervalTrigger(minutes=5),
                id="ase_check",
                name="ASE主动消息检查",
                replace_existing=True,
                misfire_grace_time=60,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_daily_maintenance, "daily_maintenance"),
                CronTrigger(hour=0, minute=5),
                id="daily_maintenance",
                name="每日维护",
                replace_existing=True,
                misfire_grace_time=60,
                coalesce=True,
            )
            _curator_hour, _curator_minute = _resolve_memory_curator_cron()
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_memory_curator, "memory_curator"),
                CronTrigger(hour=_curator_hour, minute=_curator_minute),
                id="memory_curator",
                name="夜间记忆整理",
                replace_existing=True,
                misfire_grace_time=600,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._reset_daily, "daily_reset"),
                CronTrigger(hour=0, minute=0),
                id="daily_reset",
                name="每日重置",
                replace_existing=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._save_state, "save_state"),
                IntervalTrigger(minutes=10),
                id="save_state",
                name="状态持久化",
                replace_existing=True,
                misfire_grace_time=120,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._health_check_channels, "health_check_channels"),
                IntervalTrigger(seconds=self._health_check_interval),
                id="health_check_channels",
                name="通道健康检查",
                replace_existing=True,
                misfire_grace_time=30,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._check_important_dates, "important_dates"),
                IntervalTrigger(hours=1),
                id="important_dates",
                name="重要日期补发检查",
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
            )
            if self._reminder_task is not None:
                self._scheduler.add_job(
                    self._safe_job_wrapper(self._run_reminder_check, "reminder_check"),
                    IntervalTrigger(minutes=1),
                    id="reminder_check",
                    name="提醒到期投递检查",
                    replace_existing=True,
                    misfire_grace_time=30,
                    coalesce=True,
                )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_hot_topics_collect, "hot_topics_collect"),
                IntervalTrigger(minutes=60),
                id="hot_topics_collect",
                name="热点知识采集",
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_world_settle, "world_settle"),
                IntervalTrigger(minutes=60),
                id="world_settle",
                name="世界离线结算",
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
            )
            self._scheduler.add_job(
                self._safe_job_wrapper(self._drain_control_commands, "control_commands"),
                IntervalTrigger(seconds=5),
                id="control_commands",
                name="控制命令消费",
                replace_existing=True,
                misfire_grace_time=10,
                coalesce=True,
                max_instances=1,
            )
            self._scheduler.start()
            self._beat_resident_runtime()
            self._sync_vault_job()
            logger.info("Scheduler started with %d jobs", len(self._scheduler.get_jobs()))
            return True
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to start scheduler: %s", e)
            return False
    def stop(self) -> None:
        if self._scheduler and self._scheduler.running:
            self._save_state()
            self._scheduler.shutdown(wait=False)
            logger.info("Scheduler stopped")
    def set_quiet_hours(self, start: int, end: int) -> None:
        if not (0 <= int(start) <= 23 and 0 <= int(end) <= 23):
            raise ValueError(f"免打扰小时必须在 0-23：got {start}-{end}")
        self._quiet_hours = (int(start), int(end))
        if self.ase is not None and hasattr(self.ase, "set_quiet_hours"):
            self.ase.set_quiet_hours(self._quiet_hours[0], self._quiet_hours[1])
        self._save_config_file()
        logger.info("免打扰时段已更新: %02d:00-%02d:00", start, end)
    def get_quiet_hours(self) -> tuple[int, int]:
        return self._quiet_hours
    _CONFIG_PATH = project_path("data", "scheduler_config.json")
    def get_vault_config(self) -> dict[str, Any]:
        return {
            "enabled": self._vault_enabled,
            "interval_minutes": self._vault_interval_min,
        }
    def set_vault_collect(self, enabled: bool, interval_minutes: int | None = None) -> dict[str, Any]:
        self._vault_enabled = bool(enabled)
        if interval_minutes is not None:
            self._vault_interval_min = max(10, int(interval_minutes))
        self._save_config_file()
        self._sync_vault_job()
        logger.info("知识库定期采集: enabled=%s interval=%dmin", self._vault_enabled, self._vault_interval_min)
        return self.get_vault_config()
    @classmethod
    def _read_config_file(cls) -> dict[str, Any]:
        data = json_state.read_json(cls._CONFIG_PATH, default={})
        return data if isinstance(data, dict) else {}
    @classmethod
    def write_config_file(
        cls,
        quiet_hours: tuple[int, int] | None = None,
        vault_enabled: bool | None = None,
        vault_interval: int | None = None,
        follow_up: dict[str, Any] | None = None,
        llm_proactive: dict[str, Any] | None = None,
        proactive_paused: bool | None = None,
    ) -> dict[str, Any]:
        def _mutate(data: dict[str, Any]) -> None:
            if quiet_hours is not None:
                data["quiet_hours"] = {"start": int(quiet_hours[0]), "end": int(quiet_hours[1])}
            if follow_up is not None:
                data["follow_up"] = dict(follow_up)
            if llm_proactive is not None:
                cur = data.get("llm_proactive") or {}
                if not isinstance(cur, dict):
                    cur = {}
                cur.update({k: v for k, v in llm_proactive.items() if v is not None})
                data["llm_proactive"] = cur
            vault = data.get("vault") or {}
            if not isinstance(vault, dict):
                vault = {}
            if vault_enabled is not None:
                vault["enabled"] = bool(vault_enabled)
            if vault_interval is not None:
                vault["interval_minutes"] = max(10, int(vault_interval))
            data["vault"] = vault
            if proactive_paused is not None:
                blk = data.get("proactive")
                if not isinstance(blk, dict):
                    blk = {}
                blk["paused"] = bool(proactive_paused)
                data["proactive"] = blk
        try:
            return json_state.update_json(cls._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("调度器配置保存失败: %s", e)
            return cls._read_config_file()
    def get_proactive_jitter_seconds(self) -> float:
        try:
            from utils import json_state
            data = json_state.read_json(self._CONFIG_PATH, default={})
            block = data.get("llm_proactive") if isinstance(data, dict) else None
            value = block.get("jitter_seconds", 120) if isinstance(block, dict) else 120
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return 120.0
            return max(0.0, min(900.0, float(value)))
        except Exception:  # noqa: BLE001
            return 120.0
    _PROACTIVE_WINDOW_DEFAULT_MINUTES = 10
    _PROACTIVE_WINDOW_MIN_MINUTES = 1
    _PROACTIVE_WINDOW_MAX_MINUTES = 24 * 60
    def _proactive_window_config(self) -> tuple[bool, int]:
        try:
            data = self._read_config_file() or {}
        except Exception:  # noqa: BLE001
            return False, self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        block = data.get("humanize")
        if not isinstance(block, dict):
            return False, self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        enable = block.get("proactive_window_enable")
        enabled = enable if isinstance(enable, bool) else False
        minutes = block.get("proactive_window_minutes")
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not (self._PROACTIVE_WINDOW_MIN_MINUTES <= minutes <= self._PROACTIVE_WINDOW_MAX_MINUTES)
        ):
            minutes = self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        return enabled, minutes
    def _load_config_file(self) -> None:
        data = self._read_config_file()
        qh = data.get("quiet_hours") or {}
        if "start" in qh and "end" in qh:
            with contextlib.suppress(TypeError, ValueError):
                self._quiet_hours = (int(qh["start"]), int(qh["end"]))
        if self.ase is not None and hasattr(self.ase, "set_quiet_hours"):
            self.ase.set_quiet_hours(self._quiet_hours[0], self._quiet_hours[1])
        proactive_blk = data.get("proactive")
        if isinstance(proactive_blk, dict) and "paused" in proactive_blk:
            self._paused = bool(proactive_blk["paused"])
            self._sync_paused_to_engines()
        vault = data.get("vault") or {}
        if "enabled" in vault:
            self._vault_enabled = bool(vault["enabled"])
        if "interval_minutes" in vault:
            self._vault_interval_min = max(10, int(vault["interval_minutes"]))
    def set_paused(self, paused: bool) -> bool:
        self._paused = bool(paused)
        self.write_config_file(proactive_paused=self._paused)
        self._sync_paused_to_engines()
        logger.info("主动消息暂停开关: paused=%s", self._paused)
        return self._paused
    def is_paused(self) -> bool:
        return bool(self._paused)
    def _sync_paused_to_engines(self) -> None:
        if self.ase is None or not hasattr(self.ase, "apply_runtime_config"):
            return
        with contextlib.suppress(Exception):
            self.ase.apply_runtime_config(paused=self._paused)
    @staticmethod
    def _plane():
        try:
            from proactive import runtime_plane
            return runtime_plane
        except Exception as e:  # noqa: BLE001
            logger.debug("控制面不可用，手动发送退回本机直投: %s", e)
            return None
    def manual_send_now(
        self, session_key: str, message_type: str | None = None,
    ) -> dict[str, Any]:
        key = str(session_key or "").strip()
        if not key:
            return {"status": "rejected", "delivered": False, "reason": "no_target"}
        hub = self.ase
        getter = getattr(hub, "get", None)
        if not callable(getter):
            logger.error("手动发送跳过：ASE 注入非 hub（%s）", type(hub).__name__)
            return {"status": "rejected", "delivered": False, "reason": "no_engine"}
        _quiet_window = self._quiet_hours_for_session(
            key, self._resolve_character_id(key),
        )
        if self._quiet_hours_contains(_quiet_window):
            logger.warning(
                "免打扰时段(%s-%s)：手动发送未生成未投递 session=%s",
                _quiet_window[0], _quiet_window[1], key,
            )
            return {
                "status": "rejected", "delivered": False, "reason": "quiet_hours",
                "session_key": key,
            }
        eng = getter(key)
        quota_before = int(getattr(eng, "_daily_message_count", 0) or 0)
        if message_type:
            from proactive.ase_engine import ProactiveType
            try:
                chosen = ProactiveType(str(message_type))
            except ValueError:
                return {
                    "status": "rejected", "delivered": False,
                    "reason": f"unknown_message_type:{message_type}",
                    "session_key": key,
                }
            result = eng._generate_and_return(chosen, commit=False)
        else:
            eng._update_urgency(eng._hours_since_last_chat())
            scene = eng._check_scene_triggers(commit=False)
            if scene and float(getattr(eng.urgency, "total", 0.0)) >= 2.0:
                result = eng._record_and_return(scene, commit=False)
            else:
                result = eng._generate_and_return(
                    eng._select_type_by_urgency(), commit=False,
                )
        if not result:
            logger.warning("手动发送生成失败 session=%s", key)
            return {"status": "failed", "delivered": False, "reason": "generation_failed",
                    "session_key": key}
        message = str(result.get("message") or "")
        _manual_char_id = self._resolve_character_id(key)
        _quiet_window = self._quiet_hours_for_session(key, _manual_char_id)
        delivered = bool(
            self._deliver(
                message, session_key=key, character_id=_manual_char_id,
                channel="manual", quiet_hours=_quiet_window,
            )
        )
        public = {k: v for k, v in result.items() if not str(k).startswith("_")}
        if not delivered:
            logger.warning("手动发送未获投递受理 session=%s", key)
            return {"status": "not_delivered", "delivered": False,
                    "reason": "deliver_rejected", "session_key": key, **public}
        try:
            import hashlib as _ac_hashlib

            from agent_core import events as _ac_events
            _ac_manual_dedup = (
                f"proactive_manual:{key}:"
                f"{_ac_hashlib.sha256(str(message or '').encode('utf-8')).hexdigest()[:16]}"
            )
            _ac_events.record_event(
                "agent_msg",
                session_key=key,
                character_id=str(_manual_char_id or ""),
                source="scheduler/manual",
                dedupe_key=_ac_manual_dedup,
                payload={
                    "phase": "proactive_delivered",
                    "channel": "manual",
                    "voice": False,
                    "text_len": len(message),
                    "character_id": str(_manual_char_id or ""),
                    "turn_id": "",
                },
            )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子写绝不改真实行为
            logger.debug("[agent_core][step=hook_manual_send_skipped] %s", _agent_exc)
        eng.commit_sent(result)
        if int(getattr(eng, "_daily_message_count", quota_before)) != quota_before:
            logger.info(
                "手动发送归还当日配额：%d -> %d",
                getattr(eng, "_daily_message_count", 0), quota_before,
            )
            eng._daily_message_count = quota_before
        recorder = getattr(eng, "record_sent_entry", None)
        if callable(recorder):
            recorder(result)
        logger.info("手动发送已定向投递 session=%s [%s]", key, public.get("type"))
        return {"status": "sent", "delivered": True, "session_key": key, **public}
    def _drain_control_commands(self) -> None:
        rp = self._plane()
        if rp is None:
            return
        try:
            while True:
                row = rp.claim_next_control("proactive_manual")
                if not row:
                    break
                cid = int(row.get("id") or 0)
                sk = str(row.get("session_key") or "")
                logger.debug(
                    "[scheduler][step=control_command] claimed id=%s session=%s",
                    cid,
                    sk,
                )
                try:
                    payload = json.loads(str(row.get("payload") or "{}"))
                except Exception:  # noqa: BLE001
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                result = self.manual_send_now(sk, message_type=payload.get("message_type"))
                rp.complete_control(
                    cid,
                    ok=bool(result.get("delivered")),
                    result=json.dumps(result, ensure_ascii=False),
                    reason=str(result.get("reason") or ""),
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("控制命令消费异常（下轮重试）: %s", e)
    def _refresh_binding_truth(self) -> None:
        try:
            from api.deps import deps as _deps
            gf = getattr(_deps, "gf", None)
            fn = getattr(gf, "refresh_bindings_from_db", None)
            if callable(fn):
                fn()
        except Exception as e:  # noqa: BLE001
            logger.debug("绑定真源回灌跳过: %s", e)
    def _run_reminder_check(self) -> None:
        self._refresh_binding_truth()
        task = self._reminder_task
        if task is not None:
            task()
    def _save_config_file(self) -> None:
        self.write_config_file(
            quiet_hours=self._quiet_hours,
            vault_enabled=self._vault_enabled,
            vault_interval=self._vault_interval_min,
        )
    def reload_config(self) -> None:
        before = (self._quiet_hours, self._vault_enabled, self._vault_interval_min,
                  self._paused)
        self._load_config_file()
        after = (self._quiet_hours, self._vault_enabled, self._vault_interval_min,
                 self._paused)
        if before != after:
            self._sync_vault_job()
            logger.info(
                "调度器配置已重载: quiet=%s vault=%s paused=%s",
                self._quiet_hours, self.get_vault_config(), self._paused,
            )
    def _sync_vault_job(self) -> None:
        if not (self._scheduler and self._scheduler.running):
            return
        job_id = "vault_collect"
        if not self._vault_enabled:
            if self._scheduler.get_job(job_id):
                self._scheduler.remove_job(job_id)
            return
        self._scheduler.add_job(
            self._safe_job_wrapper(self._run_vault_collect, "vault_collect"),
            IntervalTrigger(minutes=self._vault_interval_min),
            id=job_id,
            name="知识库定期采集",
            replace_existing=True,
            misfire_grace_time=300,
            coalesce=True,
        )
    def _run_vault_collect(self) -> None:
        if not self._vault_enabled:
            return
        try:
            from api.deps import deps as _deps
            from shisi.vault import VaultCollector
            cm = getattr(getattr(_deps, "shisi_reg", None), "character_manager", None)
            if cm is None:
                return
            collector = VaultCollector()
            count = 0
            for state in cm.list_characters():
                try:
                    card = cm.load_character(state.character_id)
                except Exception:  # noqa: BLE001
                    card = None
                if card is None:
                    continue
                collector.collect_card(state.character_id, card)
                count += 1
            if count:
                logger.info("知识库定期采集完成: %d 个角色已重建索引", count)
        except Exception as e:  # noqa: BLE001
            logger.warning("知识库定期采集失败: %s", e)
    def _run_hot_topics_collect(self) -> None:
        from shisi.knowledge.hot_topics import collect_if_due
        stats = collect_if_due()
        if stats.get("skipped"):
            logger.debug("热点采集跳过: %s", stats["skipped"])
        elif stats.get("ok"):
            logger.info(
                "热点采集完成: 新增 %s 条，池 %s 条",
                stats.get("added"), stats.get("pool_size"),
            )
        else:
            logger.warning("热点采集未成功: %s", str(stats)[:200])
    def _run_world_settle(self) -> None:
        """后台批量世界离线结算：逐角色幂等，单对失败不阻断其余。"""
        try:
            from world import service as world_service

            report = world_service.settle_all_active()
            if report.get("errors"):
                logger.warning("世界结算部分角色失败: %s", report["errors"])
        except Exception as e:  # noqa: BLE001 —— 世界结算失败不阻断调度器其余任务
            logger.warning("世界后台结算失败（忽略）: %s", e)
    def _is_quiet_hours(self) -> bool:
        return self._quiet_hours_contains(self._quiet_hours)
    def _quiet_hours_for(self, user_cfg: Any) -> tuple[int, int]:
        start, end = getattr(self, "_quiet_hours", None) or (23, 7)
        if not getattr(user_cfg, "overridden_keys", frozenset()):
            return start, end
        overridden = user_cfg.overridden_keys
        if "quiet_hours_start" in overridden:
            start = int(user_cfg.get("quiet_hours_start", start))
        if "quiet_hours_end" in overridden:
            end = int(user_cfg.get("quiet_hours_end", end))
        return start, end
    @staticmethod
    def _quiet_hours_contains(window: tuple[int, int]) -> bool:
        local_hour = _local_now().hour
        start, end = window
        if start == end:
            return False
        if start < end:
            return start <= local_hour < end
        return local_hour >= start or local_hour < end
    def _is_quiet_hours_for(self, user_cfg: Any) -> bool:
        if not (getattr(user_cfg, "overridden_keys", frozenset())
                & set(proactive_config_mod.QUIET_KEYS)):
            return self._is_quiet_hours()
        return self._quiet_hours_contains(self._quiet_hours_for(user_cfg))
    def _quiet_hours_for_session(
        self, session_key: str, character_id: str = "",
    ) -> tuple[int, int]:
        try:
            cfg = proactive_config_mod.effective(
                str(session_key or ""), character_id=str(character_id or ""),
            )
            return self._quiet_hours_for(cfg)
        except Exception as e:  # noqa: BLE001
            logger.debug(
                "会话静默窗口读取失败，回落全局 session=%s: %s", session_key, e,
            )
            return getattr(self, "_quiet_hours", None) or (23, 7)
    _LOG_ONLY_CHANNELS = frozenset({"console"})
    _REAL_CHANNELS = ("wechat", "websocket")
    async def _send_to_all(
        self, message: str, quiet_hours: tuple[int, int] | None = None,
    ) -> bool:
        if quiet_hours is None:
            blocked = self._is_quiet_hours()
            window = getattr(self, "_quiet_hours", None) or (23, 7)
        else:
            blocked = self._quiet_hours_contains(quiet_hours)
            window = quiet_hours
        if blocked:
            logger.warning(
                "免打扰时段(%s-%s)：消息未投递（无紧急旁路），内容不计数不扣配额",
                window[0], window[1],
            )
            return False
        sent = False
        for name in self._REAL_CHANNELS:
            sender = self._channel_instances.get(name)
            if sender is None:
                logger.warning("主动消息通道 %s 未就绪（instance=None），跳过", name)
                continue
            try:
                if asyncio.iscoroutinefunction(sender):
                    await sender(message)
                else:
                    sender(message)
                logger.info("主动消息已送达: %s", name)
                sent = True
                break
            except Exception as e:
                logger.warning("通道投递失败: %s - %s", name, e)
                self._channel_instances[name] = None
        for name in sorted(self._LOG_ONLY_CHANNELS):
            sender = self._channel_instances.get(name)
            if sender is None:
                continue
            with contextlib.suppress(Exception):
                if asyncio.iscoroutinefunction(sender):
                    await sender(message)
                else:
                    sender(message)
        if not sent and self._send:
            with contextlib.suppress(Exception):
                self._send(message)
        if not sent:
            logger.warning(
                "主动消息未送达任何真实通道（仅留痕），不消耗配额: %.40s", message
            )
        return sent
    def _collect_ase_user_keys(self) -> list[str]:
        keys: list[str] = []
        seen: set[str] = set()
        def _add(k: str) -> None:
            k = str(k or "").strip()
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
        def _add_index_key(k: str) -> None:
            raw = str(k or "").strip()
            if not raw:
                return
            if not _target_eligibility_enabled():
                _add(raw)
                return
            reason = ""
            try:
                from proactive import target_eligibility
                reason = target_eligibility.skip_reason(raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("资格门异常（fail-open）key=%s: %s", raw, exc)
                reason = ""
            if not reason:
                _add(raw)
                return
            try:
                emit = getattr(self, "_emit_skip_event_daily", None)
                if callable(emit):
                    emit(raw, reason)
            except Exception as exc:  # noqa: BLE001
                logger.debug("资格门 skip 落账失败（忽略）key=%s: %s", raw, exc)
        try:
            from proactive.ase_hub import ASEHub, load_user_key_index
            if isinstance(self.ase, ASEHub):
                for k in self.ase.known_user_keys():
                    _add_index_key(k)
                for k in load_user_key_index():
                    _add_index_key(k)
        except Exception:  # noqa: BLE001
            pass
        try:
            from api.deps import deps as _deps
            gf = getattr(_deps, "gf", None)
            if gf is not None and hasattr(gf, "get_all_users"):
                bound: list[str] = []
                if hasattr(gf, "get_bound_wxids"):
                    try:
                        bound = list(gf.get_bound_wxids() or [])
                    except Exception:  # noqa: BLE001
                        bound = []
                for u in gf.get_all_users() or []:
                    uid = str(u.get("user_id") or "")
                    if not uid:
                        continue
                    for key in bound:
                        left, right = session_key_mod.split_owner(key)
                        if left and left == uid and right:
                            _add(f"{uid}:{right}")
        except Exception:  # noqa: BLE001
            pass
        try:
            from wechat_direct.connector_registry import get_registry
            registry = get_registry()
            from api.deps import deps as _deps
            user_mgr = getattr(_deps, "gf", None)
            bound = list(user_mgr.get_bound_wxids()) if user_mgr and hasattr(user_mgr, "get_bound_wxids") else []
            for owner_id, _slot, conn in registry.all():
                if not getattr(conn, "token", ""):
                    continue
                peers: list[str] = []
                for key in bound:
                    left, right = session_key_mod.split_owner(key)
                    if left and left == str(owner_id) and right:
                        peers.append(right)
                for peer in peers:
                    _add(f"{owner_id}:{peer}")
        except Exception:  # noqa: BLE001
            pass
        return keys
    def _proactive_tick_window(self) -> tuple[int, int] | None:
        raw = str(os.environ.get("PROACTIVE_TICK_WINDOW", "") or "").strip()
        if not raw:
            return None
        try:
            start_s, end_s = raw.split("-", 1)
            start = int(start_s.strip().split(":", 1)[0])
            end = int(end_s.strip().split(":", 1)[0])
        except (ValueError, AttributeError):
            logger.warning("PROACTIVE_TICK_WINDOW 非法（%r），按未配置处理", raw)
            return None
        if not (0 <= start <= 23 and 0 <= end <= 24):
            logger.warning("PROACTIVE_TICK_WINDOW 越界（%r），按未配置处理", raw)
            return None
        return start, end
    @staticmethod
    def _in_proactive_tick_window(window: tuple[int, int], hour: int | None = None) -> bool:
        start, end = int(window[0]), int(window[1])
        h = _local_now().hour if hour is None else int(hour)
        if start == end:
            return False
        if start < end:
            return start <= h < end
        return h >= start or h < end
    def _check_ase(self) -> None:
        self._refresh_binding_truth()
        if not self.ase:
            logger.warning("ASE 引擎未注入（components['ase'] 为空），主动消息检查跳过")
            return
        self.reload_config()
        window = self._proactive_tick_window()
        if window is not None and not self._in_proactive_tick_window(window):
            logger.debug(
                "proactive tick 在收敛窗口外，跳过 hour=%s window=%s",
                _local_now().hour, window,
            )
            return
        try:
            from proactive.ase_hub import ASEHub
            if not isinstance(self.ase, ASEHub):
                logger.error(
                    "ASE 注入非 ASEHub（%s），主动消息跳过——装配缺陷，不静默走旧路径",
                    type(self.ase).__name__,
                )
                return
            self._check_ase_per_user()
        except Exception as e:  # noqa: BLE001
            logger.error("ASE check failed: %s", e)
    def _ledger_scope(self):
        lock = getattr(self, "_ledger_lock", None)
        return lock if lock is not None else contextlib.nullcontext()
    def _tick_concurrency(self) -> int:
        raw = str(os.environ.get("PROACTIVE_TICK_CONCURRENCY", "") or "").strip()
        try:
            width = int(raw)
        except ValueError:
            width = _TICK_CONCURRENCY_DEFAULT
        return max(1, width)
    def _trim_judge_stash(self) -> None:
        for name in ("_judge_recent", "_judge_topic"):
            stash = getattr(self, name, None)
            if isinstance(stash, dict):
                while len(stash) > _JUDGE_STASH_CAP:
                    stash.pop(next(iter(stash)))
    def _evict_stale_ledger_entries(self) -> None:
        try:
            if str(os.environ.get("SCHEDULER_LEDGER_EVICT", "1") or "").strip().lower() in (
                _LEDGER_EVICT_DISABLED
            ):
                return
            import time as _time
            today = _local_now().date().isoformat()
            removed = 0
            with self._ledger_scope():
                for name in (
                    "_disabled_event_day",
                    "_quiet_event_day",
                    "_wait_window_event_day",
                    "_model_degraded_event_day",
                    "_gate_skip_event_day",
                ):
                    day_map = getattr(self, name, None)
                    if isinstance(day_map, dict):
                        stale = [k for k, v in day_map.items() if str(v or "") != today]
                        for k in stale:
                            day_map.pop(k, None)
                            removed += 1
                cutoff = _time.time() - _LEDGER_TTL_SECONDS
                next_ok = getattr(self, "_llm_proactive_next_ok", None)
                if isinstance(next_ok, dict):
                    stale = [
                        k for k, ts in next_ok.items()
                        if not isinstance(ts, (int, float)) or float(ts) <= cutoff
                    ]
                    for k in stale:
                        next_ok.pop(k, None)
                        removed += 1
                counts = getattr(self, "_deliver_fail_counts", None)
                seen = getattr(self, "_deliver_fail_seen", None)
                if isinstance(counts, dict) and isinstance(seen, dict):
                    stale_seen = [
                        k for k, ts in seen.items()
                        if isinstance(ts, (int, float)) and float(ts) <= cutoff
                    ]
                    for k in stale_seen:
                        seen.pop(k, None)
                        if counts.pop(k, None) is not None:
                            removed += 1
                self._trim_judge_stash()
                circuit = getattr(self, "_deliver_circuit_open", None)
                if isinstance(circuit, dict):
                    stale_circuit = [
                        k for k, ts in circuit.items()
                        if not isinstance(ts, (int, float)) or float(ts) <= cutoff
                    ]
                    for k in stale_circuit:
                        circuit.pop(k, None)
                        removed += 1
            if removed:
                self._persist_throttle_ledger()
        except Exception as e:  # noqa: BLE001
            logger.debug("账本驱逐失败（跳过本拍，不影响 tick）: %s", e)
    def _check_ase_per_user(self) -> None:
        from proactive.ase_hub import ASEHub
        hub: ASEHub = self.ase  # type: ignore[assignment]
        user_keys = self._collect_ase_user_keys()
        if not user_keys:
            logger.info("ASE tick: 无用户目标，跳过（hub_known=%s）", hub.known_user_keys())
            return
        logger.info("proactive LLM tick per-user: targets=%d %s", len(user_keys), user_keys[:8])
        self._evict_stale_ledger_entries()
        try:
            from agent_core import commitments as _ac_commitments
            _ac_expired = _ac_commitments.expire_commitments(limit=500)
            if _ac_expired:
                logger.info("[agent_core][step=commitments_expired] rows=%d", _ac_expired)
        except Exception as _ac_expire_exc:  # noqa: BLE001 —— 维护失败不阻塞主动线
            logger.warning("[agent_core][step=commitment_expire_skipped] %s", _ac_expire_exc)
        engine_globals = self._global_engine_values(hub)
        workers = self._tick_concurrency()
        if workers <= 1 or len(user_keys) == 1:
            for user_key in user_keys:
                try:
                    self._llm_proactive_one_user(hub, user_key, engine_globals=engine_globals)
                except Exception as e:  # noqa: BLE001
                    logger.warning("proactive LLM tick failed user=%s: %s", user_key, e)
            return
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="ase-tick",
        ) as pool:
            futures = [
                pool.submit(
                    contextvars.copy_context().run,
                    self._llm_proactive_one_user, hub, key,
                    engine_globals=engine_globals,
                )
                for key in user_keys
            ]
            for key, fut in zip(user_keys, futures, strict=True):
                try:
                    fut.result()
                except Exception as e:  # noqa: BLE001
                    logger.warning("proactive LLM tick failed user=%s: %s", key, e)
    def _vital_tick_for_user(self, user_key: str, character_id: str = "") -> None:
        try:
            from shisi.vital_signs.vital_engine import get_vital_engine, vital_state_key
            key = vital_state_key(str(user_key or ""), str(character_id or ""))
            if not key:
                return
            get_vital_engine().tick(key)
        except Exception as e:  # noqa: BLE001
            logger.debug("生理读数同拍 tick 失败 user=%s: %s", user_key, e)
    def _proactive_sent_today(self, eng: Any, now: Any) -> bool:
        if eng is None:
            return False
        try:
            last_sent = getattr(eng, "_last_delivery_time", None)
            if last_sent is None:
                return False
            from datetime import timedelta as _td
            from datetime import timezone
            beijing = timezone(_td(hours=8))
            sent_local = last_sent.astimezone(beijing).date()
            now_local = now.astimezone(beijing).date() if now.tzinfo else now.date()
            return sent_local == now_local
        except Exception:  # noqa: BLE001
            return False
    def _global_engine_values(self, hub: Any) -> dict[str, Any]:
        replay = None
        try:
            replay = (getattr(hub, "_replay", None) or {}).get("runtime_config")
        except Exception as e:  # noqa: BLE001
            logger.debug("读取 hub 全局运行时记账失败（用部署默认）: %s", e)
        return proactive_config_mod.global_engine_values(replay)
    def _apply_user_engine_config(
        self, hub: Any, eng: Any, user_key: str, user_cfg: Any,
        engine_globals: dict[str, Any] | None = None,
    ) -> None:
        if eng is None or not hasattr(eng, "apply_runtime_config"):
            return
        uk = str(user_key or "").strip()
        overridden = set(getattr(user_cfg, "overridden_keys", frozenset()))
        globals_ = engine_globals if engine_globals is not None else self._global_engine_values(hub)
        desired: dict[str, Any] = {
            key: (user_cfg.get(key) if key in overridden else globals_[key])
            for key in proactive_config_mod.ENGINE_KEYS
        }
        try:
            current = dict(eng.get_runtime_config() or {})
        except Exception as e:  # noqa: BLE001
            logger.debug("读取引擎运行时配置失败 user=%s: %s", uk, e)
            current = {}
        payload: dict[str, Any] = {}
        for key, want in desired.items():
            have = current.get(key)
            if key == "max_daily_messages" and current.get("frequency_mode") == "adaptive":
                configured = current.get("max_daily_messages_configured")
                if isinstance(configured, (int, float)) and not isinstance(configured, bool):
                    have = configured
            if isinstance(have, (int, float)) and not isinstance(have, bool):
                if key == "threshold":
                    if abs(float(have) - float(want)) < 1e-9:
                        continue
                elif int(have) == int(want):
                    continue
            payload[key] = want
        if payload and set(payload) & proactive_config_mod.FREQUENCY_KEYS:
            for key in ("max_daily_messages", "min_interval_minutes", "cooldown_after_reply_minutes"):
                if key in payload:
                    continue
                want = desired.get(key, current.get(key))
                if isinstance(want, (int, float)) and not isinstance(want, bool):
                    payload[key] = int(want)
            missing = proactive_config_mod.FREQUENCY_KEYS - set(payload)
            if missing:
                logger.warning(
                    "proactive 角色级频率设置缺目标值，按引擎默认下发 user=%s missing=%s",
                    uk, sorted(missing),
                )
        try:
            if payload:
                eng.apply_runtime_config(**payload)
                logger.info("proactive 角色级 engine config applied user=%s %s", uk, payload)
        except Exception as e:  # noqa: BLE001
            logger.warning("proactive 角色级 engine config 下发失败 user=%s: %s", uk, e)
    def _llm_proactive_one_user(
        self, hub: Any, user_key: str,
        engine_globals: dict[str, Any] | None = None,
    ) -> None:
        from proactive.ase_engine import _local_now, sanitize_message
        from proactive.llm_proactive import (
            PROACTIVE_DEDUP_WINDOW,
            account_pacing_state,
            account_unanswered_streak,
            build_proactive_context,
            clamp_wait_minutes,
            decide_proactive,
            is_duplicate_proactive,
            load_proactive_knowledge,
            proactive_floor_extra,
            read_web_proactive_config,
            recent_messages_for_dedup,
            should_skip_proactive_decision,
        )
        from proactive.proactive_hooks import load_live_hooks
        from proactive.topic_recall import build_topic_recall
        from shisi.agent_plane.runtime import (
            append_proactive_event,
            get_profile_prompt_block,
            project_profile_for,
        )
        from speaker import ThreadState

        # 用户级「主动搭话」开关：关闭则本轮不做主动决策、不发消息。
        from utils.session_key import owner_of as _owner_of

        _puid = _owner_of(str(user_key))
        if _puid is not None:
            from api.app_v1 import store as _app_store

            if not _app_store.is_plugin_enabled(_puid, "proactive"):
                self._emit_skip_event_daily(str(user_key), "plugin_disabled")
                logger.debug("proactive 被用户开关关闭，跳过 user=%s", user_key)
                return
        if _deliver_circuit_enabled() and self._deliver_circuit_active(str(user_key)):
            self._emit_skip_event_daily(str(user_key), "deliver_circuit_open")
            logger.debug(
                "proactive 投递熔断中，跳过决策 user=%s", user_key,
            )
            return
        character_id = self._resolve_character_id(str(user_key))
        character_snapshot: dict[str, Any] | None = None
        web_cfg = read_web_proactive_config()
        try:
            from utils import character_settings as _cs
            _snap = _cs.read(str(user_key), str(character_id))
            character_snapshot = _snap
            web_cfg = {
                **web_cfg,
                "enabled": bool(web_cfg.get("enabled", True)) and bool(_snap.get("llm_enabled", True)),
                "respect_quiet_hours": bool(_snap.get("respect_quiet_hours", True)),
                "intensity": str(_snap.get("intensity", "normal")),
                "style_hint": str(_snap.get("style_hint", "")),
                "character_hint": str(_snap.get("character_hint", "")),
                "jitter_seconds": int(_snap.get("jitter_seconds", 120)),
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("角色级 LLM 决策参数读取失败（用全局）user=%s: %s", user_key, exc)
        user_cfg = proactive_config_mod.effective(str(user_key), character_id=character_id)
        _user_window = self._quiet_hours_for(user_cfg)
        _global_window = tuple(getattr(self, "_quiet_hours", (23, 7)))
        _quiet_window = None if tuple(_user_window) == _global_window else _user_window
        def _gate(key: str, global_value: Any) -> Any:
            user_value = user_cfg.get(key, global_value)
            if key == "paused":
                return bool(global_value) or bool(user_value)
            if key == "enabled":
                return bool(global_value) and bool(user_value)
            if key in user_cfg.overridden_keys:
                return user_value
            return global_value
        self._vital_tick_for_user(str(user_key))
        if bool(_gate("paused", self._paused)):
            append_proactive_event(
                session_key=user_key, sent=False, reason="paused",
                character_id=self._resolve_character_id(str(user_key)),
            )
            return
        if not bool(_gate("enabled", web_cfg.get("enabled", True))):
            today = _local_now().date().isoformat()
            _first_today = False
            with self._ledger_scope():
                if self._disabled_event_day.get(str(user_key)) != today:
                    self._disabled_event_day[str(user_key)] = today
                    _first_today = True
            if _first_today:
                append_proactive_event(session_key=user_key, sent=False, reason="web_disabled")
                self._persist_throttle_ledger()
            return
        if self._is_quiet_hours_for(user_cfg):
            today_q = _local_now().date().isoformat()
            _first_today = False
            with self._ledger_scope():
                if self._quiet_event_day.get(str(user_key)) != today_q:
                    self._quiet_event_day[str(user_key)] = today_q
                    _first_today = True
            if _first_today:
                append_proactive_event(session_key=user_key, sent=False, reason="quiet_hours")
                self._persist_throttle_ledger()
            logger.debug("proactive LLM 前置静默闸命中 user=%s，跳过决策", user_key)
            return
        if not self._primary_model_ok():
            self._record_model_degraded(str(user_key))
            return
        if session_key_mod.is_wechat_key(str(user_key)):
            _tw: dict | None = None
            try:
                from wechat_direct.wechat_connector import token_window_state
                _owner_prefix = session_key_mod.split_owner(str(user_key))[0]
                _tw = token_window_state(_owner_prefix)
            except Exception:  # noqa: BLE001
                _tw = None
            if _tw is not None:
                _tw_state = str(_tw.get("state") or "error")
                if _tw_state == "dead":
                    if self._emit_skip_event_daily(str(user_key), "token_window_dead"):
                        logger.info(
                            "proactive 会话窗口已死，烧前跳过 user=%s age=%sh（TTL %sh）",
                            user_key, _tw.get("age_hours"), _tw.get("ttl_hours"),
                        )
                    return
                if _tw_state == "dying" and self._emit_skip_event_daily(
                    str(user_key), "token_window_dying"
                ):
                    logger.warning(
                        "proactive 会话窗口临期 user=%s token 年龄 %sh（TTL %sh）"
                        "——用户再不发消息，主动消息将被平台拒收",
                        user_key, _tw.get("age_hours"), _tw.get("ttl_hours"),
                    )
        import time as _time
        _now = _time.time()
        _next_ok = self._llm_proactive_next_ok.get(str(user_key))
        if _next_ok and _now < _next_ok:
            today_w = _local_now().date().isoformat()
            _first_today = False
            with self._ledger_scope():
                if self._wait_window_event_day.get(str(user_key)) != today_w:
                    self._wait_window_event_day[str(user_key)] = today_w
                    _first_today = True
            if _first_today:
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason="llm_wait_window",
                    wait_minutes=int(max(0, (_next_ok - _now) // 60)),
                )
                self._persist_throttle_ledger()
            return
        if _next_ok:
            _win_on, _win_min = self._proactive_window_config()
            if _win_on and (_now - _next_ok) > _win_min * 60.0:
                _late_min = int((_now - _next_ok) // 60)
                with self._ledger_scope():
                    self._llm_proactive_next_ok.pop(str(user_key), None)
                try:
                    ThreadState(
                        str(user_key),
                        self._resolve_character_id(str(user_key)),
                    ).take_plan(consume=True)
                except Exception as _plan_err:  # noqa: BLE001
                    logger.debug("消费过期计划失败（忽略）user=%s: %s", user_key, _plan_err)
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason="window_expired",
                    wait_minutes=_late_min,
                    character_id=self._resolve_character_id(str(user_key)),
                )
                self._persist_throttle_ledger()
                logger.info(
                    "proactive 窗口过期放弃 user=%s 迟到 %d 分钟（窗口 %d 分钟）",
                    user_key, _late_min, _win_min,
                )
                return
        eng = hub.get(user_key) if hasattr(hub, "get") else None
        self._apply_user_engine_config(
            hub, eng, str(user_key), user_cfg, engine_globals=engine_globals,
        )
        if eng is not None and character_snapshot is not None and hasattr(eng, "set_character_settings"):
            try:
                eng.set_character_settings(character_snapshot)
            except Exception as exc:  # noqa: BLE001
                logger.debug("角色级骰子闸注入失败（下一拍重试）user=%s: %s", user_key, exc)
        if eng is not None:
            refresher = getattr(eng, "refresh_interaction_from_disk", None)
            if callable(refresher):
                with contextlib.suppress(Exception):
                    refresher(force=True)
        hours, last_proactive_at = account_pacing_state(hub, str(user_key), eng)
        if eng is not None:
            skip, gate_reason = should_skip_proactive_decision(
                hours_since_last_chat=hours,
                last_proactive_at=last_proactive_at,
                unanswered_streak=account_unanswered_streak(hub, str(user_key), eng),
            )
            if skip:
                self._emit_skip_event_daily(
                    str(user_key),
                    gate_reason,
                    character_id=self._resolve_character_id(str(user_key)),
                )
                return
        if eng is not None:
            try:
                _allow, _dice = eng.evaluate_dice_gate(requested_mode="live")
            except Exception:  # noqa: BLE001
                _allow, _dice = True, None
            if not _allow:
                _wait = max(1, int(getattr(eng, "_min_interval_minutes", 30) or 30))
                with self._ledger_scope():
                    self._llm_proactive_next_ok[str(user_key)] = _time.time() + _wait * 60.0
                self._persist_throttle_ledger()
                logger.info(
                    "proactive dice gate skip user=%s wait=%dmin line=%.1f roll=%.1f streak=%d",
                    user_key, _wait,
                    float(getattr(_dice, "line", 0.0) or 0.0),
                    float(getattr(_dice, "roll", 0.0) or 0.0),
                    int(getattr(_dice, "next_streak", 0) or 0),
                )
                return
        urgency = None
        if eng is not None:
            try:
                eng.tick(hours, dry_run=True)
                urgency = float(getattr(getattr(eng, "urgency", None), "total", 0.0) or 0.0)
            except Exception:  # noqa: BLE001
                urgency = None
        last_user_message = ""
        response_rate: float | None = None
        if eng is not None:
            with contextlib.suppress(Exception):
                last_user_message = str(getattr(eng, "_last_user_message", "") or "")
            with contextlib.suppress(Exception):
                _rr = getattr(eng, "response_rate", None)
                response_rate = float(_rr) if _rr is not None else None
        try:
            profile = project_profile_for(user_key)
        except Exception:  # noqa: BLE001
            profile = {}
        rel = ""
        try:
            block = get_profile_prompt_block(user_key)
            if block:
                rel = block.split("\n", 1)[0][:80]
        except Exception:  # noqa: BLE001
            rel = ""
        char_id = self._resolve_character_id(str(user_key))
        from proactive.proactive_context import load_full_persona_hint
        persona = load_full_persona_hint(char_id, str(user_key or "") or None) if char_id else ""
        knowledge = load_proactive_knowledge(char_id) if char_id else ""
        recent = []
        memory = self._resolve_memory()
        getter = getattr(memory, "get_chat_context", None)
        if getter is not None:
            try:
                recent, _ = getter(session_id=user_key, keep_recent=10, character_id=char_id, summarize=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("主动上下文读取失败 user=%s: %s", user_key, exc)
        if recent:
            last_user_message = next(
                (str(row.get("content") or "") for row in reversed(recent) if row.get("role") == "user"), "",
            )
        elif str(getattr(eng, "_knowledge_character_id", "") or "") != char_id:
            last_user_message = ""
        scrubbed_recent: list[Any] = recent
        if recent:
            try:
                import utils.reply_mode as _reply_mode
                from utils.prompt_sanitize import (
                    sanitize_llm_history,
                    scrub_history_rows,
                )
                scrubbed_recent = scrub_history_rows(
                    sanitize_llm_history(recent),
                    _reply_mode.read_reply_mode(
                        str(user_key or "") or None, str(char_id or "") or None,
                    )
                    == _reply_mode.REPLY_MODE_IMMERSIVE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("主动决策历史净化失败（回退原文）: %s", exc)
                scrubbed_recent = recent
        hooks = load_live_hooks(str(user_key), memory)
        now = _local_now()
        from utils.local_time import local_naive_to_utc, to_utc_naive
        now_utc = (
            to_utc_naive(now)
            if getattr(now, "tzinfo", None) is not None
            else local_naive_to_utc(now)
        )
        if _quiet_window is not None:
            quiet = _quiet_window
        else:
            quiet = None
            try:
                quiet = self.get_quiet_hours() if hasattr(self, "get_quiet_hours") else None
            except Exception:  # noqa: BLE001
                quiet = None
        _recall = build_topic_recall(
            str(user_key),
            char_id,
            quiet_hours=quiet,
            now=now_utc,
            judge_available=bool(
                getattr(self, "_llm_provider", None)
                or getattr(self, "_session_llm_resolver", None)
            ),
        )
        _next_plan = None
        _thread_plan = ThreadState(str(user_key), char_id)
        try:
            _next_plan = _thread_plan.take_plan(now=now_utc)
        except Exception as _plan_err:  # noqa: BLE001
            logger.debug("取下次计划失败（忽略）user=%s: %s", user_key, _plan_err)
            _next_plan = None
        _plan_topic = str((_next_plan or {}).get("topic") or "").strip()
        if _plan_topic:
            _followup_blocked = False
            try:
                _followup_blocked = not _thread_plan.followup_allowed(
                    _plan_topic, now=now_utc
                )
                if _followup_blocked:
                    _thread_plan.take_plan(now=now_utc, consume=True)
            except Exception as _followup_err:  # noqa: BLE001
                logger.debug(
                    "话题追问限判定失败（放行）user=%s: %s", user_key, _followup_err,
                )
                _followup_blocked = False
            if _followup_blocked:
                try:
                    self._emit_skip_event_daily(
                        str(user_key), "topic_followup_limit", character_id=char_id,
                    )
                except Exception as _emit_err:  # noqa: BLE001
                    logger.debug(
                        "话题追问限 skip 落账失败（忽略）user=%s: %s",
                        user_key, _emit_err,
                    )
                logger.info(
                    "proactive 同话题未回复追问已达上限，跳过 user=%s", user_key,
                )
                return
        sent_today = self._proactive_sent_today(eng, now)
        floor_extra = proactive_floor_extra(
            hours_since_last_chat=float(hours or 0.0), sent_today=sent_today,
        )
        try:
            from agent_core import events as _ac_events
            from utils.speaker_switches import speaker_proactive_enabled
            _ac_gate_on = _ac_events.enabled() and speaker_proactive_enabled()
        except Exception as _ac_ev_exc:  # noqa: BLE001
            _ac_gate_on = False
            logger.warning("[agent_core][step=commitment_gate_unavailable] %s", _ac_ev_exc)
        if _ac_gate_on:
            _open_commitments: list[dict[str, Any]] = []
            _ac_gate: Any = None
            try:
                from agent_core import commitment_gate as _ac_gate_mod
                from agent_core import commitments as _ac_commitments
                _ac_gate = _ac_gate_mod
                _open_commitments = _ac_commitments.list_open_commitments(
                    str(user_key), character_id=str(char_id or ""),
                ) or []
            except Exception as _commit_exc:  # noqa: BLE001
                logger.warning("[agent_core][step=commitments_list_skipped] %s", _commit_exc)
                _open_commitments = []
            if _open_commitments and _ac_gate is not None:
                _closed_ids: set[str] = set()
                try:
                    _receipt_text = str(last_user_message or "").strip()
                    _close_fn = getattr(_ac_commitments, "close_commitment", None)
                    if _receipt_text and callable(_close_fn):
                        for _c in _open_commitments:
                            _detail = str(_c.get("detail") or "")
                            _cid = str(_c.get("commitment_id") or "")
                            if (
                                _detail and _cid
                                and _ac_gate.should_close(_detail, _receipt_text)
                                and _close_fn(
                                    _cid, reason="user_receipt", user_key=str(user_key),
                                )
                            ):
                                _closed_ids.add(_cid)
                except Exception as _close_exc:  # noqa: BLE001
                    logger.warning(
                        "[agent_core][step=commitment_close_skipped] %s", _close_exc,
                    )
                if _closed_ids:
                    _open_commitments = [
                        _c for _c in _open_commitments
                        if str(_c.get("commitment_id") or "") not in _closed_ids
                    ]
                if _open_commitments:
                    try:
                        _hook_body = str(getattr(hooks, "section", "") or "")
                        if _hook_body:
                            _kept: list[str] = []
                            _dropped = 0
                            for _line in _hook_body.splitlines():
                                if _line.startswith("- ") and any(
                                    _ac_gate.references_commitment(
                                        str(_c.get("detail") or ""), _line[2:],
                                    )
                                    for _c in _open_commitments
                                ):
                                    _dropped += 1
                                    continue
                                _kept.append(_line)
                            if _dropped:
                                hooks.section = "\n".join(_kept) if any(
                                    _ln.startswith("- ") for _ln in _kept
                                ) else ""
                                if not hooks.section:
                                    hooks.keywords = []
                                if getattr(hooks, "keywords", None):
                                    hooks.keywords = [
                                        _kw for _kw in hooks.keywords
                                        if not any(
                                            _ac_gate.references_commitment(
                                                str(_c.get("detail") or ""), str(_kw),
                                            )
                                            for _c in _open_commitments
                                        )
                                    ]
                                logger.info(
                                    "[agent_core][step=commitment_hooks_trimmed] user=%s dropped=%d",
                                    user_key, _dropped,
                                )
                        _commit_lines = [
                            "- " + str(_c.get("detail") or "").strip()[:80]
                            for _c in _open_commitments[:5]
                            if str(_c.get("detail") or "").strip()
                        ]
                        if _commit_lines:
                            _commit_block = (
                                "【你还没兑现的承诺（本轮若不能真的交付就别提；"
                                "提了就必须交付）】\n" + "\n".join(_commit_lines)
                            )
                            floor_extra = (
                                (str(floor_extra).strip() + "\n\n" if str(floor_extra).strip() else "")
                                + _commit_block
                            )
                    except Exception as _commit_exc:  # noqa: BLE001
                        logger.warning(
                            "[agent_core][step=commitments_context_skipped] %s", _commit_exc,
                        )
        ctx = build_proactive_context(
            session_key=str(user_key),
            hours_since_last_chat=float(hours or 0.0),
            local_time=now.strftime("%Y-%m-%d %H:%M %A"),
            profile=profile,
            relationship_hint=rel,
            urgency_signal=urgency,
            persona_hint=persona,
            knowledge_hint=knowledge,
            recent_messages=scrubbed_recent,
            web_config=web_cfg,
            quiet_hours=quiet,
            last_user_message=last_user_message,
            response_rate=response_rate,
            extra=floor_extra,
            character_id=char_id,
            hooks_text=hooks.section,
            parked_topics=list(_recall.items) if _recall.items else None,
            next_plan=_next_plan,
        )
        llm = self._session_llm_resolver(user_key) if self._session_llm_resolver else self._resolve_proactive_llm(eng)
        if llm is None:
            logger.info("proactive LLM unavailable user=%s skip", user_key)
            append_proactive_event(session_key=user_key, sent=False, reason="llm_unavailable", character_id=char_id)
            return
        from llm_provider.llm_gateway import ProviderError
        from proactive.llm_proactive import PROACTIVE_DECISION_TIMEOUT
        _decide_kwargs: dict[str, Any] = {
            "strict": True,
            "allow_fallback": False,
            "timeout": PROACTIVE_DECISION_TIMEOUT,
            "hook_keywords": hooks.keywords,
        }
        try:
            import inspect as _inspect
            _sig = _inspect.signature(decide_proactive)
            _decide_kwargs = {k: v for k, v in _decide_kwargs.items() if k in _sig.parameters}
        except (TypeError, ValueError):
            _decide_kwargs = {}
        try:
            decision = decide_proactive(llm, ctx, **_decide_kwargs)
        except ProviderError as e:
            logger.info("proactive 首选模型失败（禁降级跳过）user=%s err=%s", user_key, e)
            self._record_model_degraded(str(user_key), char_id)
            return
        if char_id != self._resolve_character_id(str(user_key)):
            append_proactive_event(session_key=user_key, sent=False, reason="character_changed", character_id=char_id)
            return
        logger.info(
            "proactive LLM decision user=%s should=%s wait=%s reason=%s",
            user_key,
            decision.get("should_contact"),
            decision.get("wait_minutes"),
            (decision.get("reason") or "")[:80],
        )
        wait_m = clamp_wait_minutes(decision.get("wait_minutes"))
        if isinstance(wait_m, int) and wait_m > 0:
            _jitter = self.get_proactive_jitter_seconds()
            with self._ledger_scope():
                self._llm_proactive_next_ok[str(user_key)] = apply_wait_jitter(
                    _now, wait_m, _jitter,
                )
            if _jitter > 0:
                logger.debug(
                    "proactive wait jitter user=%s max=%.0fs", user_key, _jitter,
                )
            self._persist_throttle_ledger()
        if not decision.get("should_contact"):
            _false_reason = str(decision.get("reason") or "")
            _next_topic = str(decision.get("next_topic") or "")
            _next_intent = str(decision.get("next_intent") or "")
            try:
                if _next_topic or _next_intent:
                    ThreadState(str(user_key), char_id).save_plan(
                        _next_topic,
                        _next_intent,
                        wait_minutes=wait_m if isinstance(wait_m, int) else 0,
                        planned_at=now_utc,
                    )
                elif _next_plan is not None:
                    ThreadState(str(user_key), char_id).take_plan(
                        now=now_utc, consume=True,
                    )
            except Exception as _plan_err:  # noqa: BLE001
                logger.debug("保存/放弃下次计划失败（忽略）user=%s: %s", user_key, _plan_err)
            from proactive.llm_proactive import (
                CONTRACT_REJECT_BACKOFF_MINUTES,
                is_contract_rejection,
            )
            if is_contract_rejection(_false_reason) and not (
                isinstance(wait_m, int) and wait_m > 0
            ):
                with self._ledger_scope():
                    self._llm_proactive_next_ok[str(user_key)] = (
                        _now + float(CONTRACT_REJECT_BACKOFF_MINUTES) * 60.0
                    )
                self._persist_throttle_ledger()
            if not (isinstance(wait_m, int) and wait_m > 0):
                self._rearm_deliver_circuit_after_probe(str(user_key))
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason=_false_reason or "llm_false",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        message = sanitize_message(str(decision.get("message") or ""))
        if not message:
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="empty_message_after_sanitize",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        from utils.prompt_sanitize import terminal_reply_guard
        message = terminal_reply_guard(
            message, user_msg="", character_name="",
            reply_mode=read_reply_mode(
                str(user_key or "") or None, str(char_id or "") or None,
            ),
        )
        if not message:
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="terminal_guard_rejected",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        eng_recent: list[str] = []
        if eng is not None:
            with contextlib.suppress(Exception):
                eng_recent = recent_messages_for_dedup(hub, str(user_key), eng)
        if is_duplicate_proactive(
            message, eng_recent,
            window=max(PROACTIVE_DEDUP_WINDOW, len(eng_recent)),
        ):
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="duplicate_suppressed",
                message=message[:80],
                character_id=char_id,
            )
            with self._ledger_scope():
                self._llm_proactive_next_ok[str(user_key)] = _time.time() + 5 * 60.0
            self._persist_throttle_ledger()
            logger.info("proactive LLM duplicate_suppressed user=%s msg=%s", user_key, message[:40])
            return
        _effective_topic = _plan_topic or message.strip()
        if not _plan_topic and _effective_topic:
            _followup_ok = True
            try:
                _followup_ok = _thread_plan.followup_allowed(
                    _effective_topic, now=now_utc
                )
            except Exception as _followup_err:  # noqa: BLE001
                logger.debug(
                    "话题追问限判定失败（放行）user=%s: %s", user_key, _followup_err,
                )
                _followup_ok = True
            if not _followup_ok:
                try:
                    self._emit_skip_event_daily(
                        str(user_key), "topic_followup_limit", character_id=char_id,
                    )
                except Exception as _emit_err:  # noqa: BLE001
                    logger.debug(
                        "话题追问限 skip 落账失败（忽略）user=%s: %s",
                        user_key, _emit_err,
                    )
                logger.info(
                    "proactive 同话题未回复追问已达上限（无计划路径），跳过 user=%s",
                    user_key,
                )
                return
        try:
            _recent_texts = [
                str(row.get("content") or "") for row in (scrubbed_recent or [])
                if isinstance(row, dict) and row.get("content")
            ][-5:]
            with self._ledger_scope():
                if not isinstance(getattr(self, "_judge_recent", None), dict):
                    self._judge_recent = {}
                self._judge_recent[str(user_key)] = _recent_texts
                if not isinstance(getattr(self, "_judge_topic", None), dict):
                    self._judge_topic = {}
                self._judge_topic[str(user_key)] = _recall.judge_context
                self._trim_judge_stash()
        except Exception:  # noqa: BLE001
            pass
        _deliver_kwargs: dict[str, Any] = {}
        if _quiet_window is not None:
            _deliver_kwargs["quiet_hours"] = _quiet_window
        if bool(decision.get("voice")):
            _deliver_kwargs["voice"] = True
        _delivered = self._deliver(
            message, session_key=user_key, character_id=char_id, **_deliver_kwargs,
        )
        _deliver_outcome = self._pop_deliver_outcome(str(user_key))
        if _delivered:
            _ac_event_id = ""
            try:
                from agent_core import events as _ac_events
                _ac_voice = bool(_deliver_kwargs.get("voice"))
                _ac_decision_dedup = (
                    f"proactive_decision:{user_key}:{now.strftime('%Y-%m-%d %H:%M')}"
                )
                _ac_event_id = _ac_events.record_event(
                    "agent_msg",
                    session_key=str(user_key),
                    character_id=str(char_id or ""),
                    source="scheduler/decision",
                    dedupe_key=_ac_decision_dedup,
                    payload={
                        "phase": "proactive_delivered",
                        "channel": "proactive_voice" if _ac_voice else "proactive",
                        "voice": _ac_voice,
                        "text_len": len(message),
                        "character_id": str(char_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as _agent_exc:  # noqa: BLE001
                logger.debug("[agent_core][step=hook_proactive_skipped] %s", _agent_exc)
            try:
                from agent_core import commitment_gate as _ac_gate
                from agent_core import commitments as _ac_commitments
                if _ac_gate_on and _ac_gate.should_extract(message):
                    _ac_commitments.add_commitment(
                        message[:500],
                        kind="deliver",
                        session_key=str(user_key),
                        character_id=str(char_id or ""),
                        due_at=_ac_gate.expires_at().strftime("%Y-%m-%d %H:%M:%S"),
                        source_turn_id=_ac_event_id,
                    )
            except Exception as _commit_exc:  # noqa: BLE001 —— fail-open
                logger.warning("[agent_core][step=commitment_extract_skipped] %s", _commit_exc)
            try:
                _thread = ThreadState(str(user_key), char_id)
                _thread.take_plan(now=now_utc, consume=True)
                _thread.save_plan(
                    str(decision.get("next_topic") or ""),
                    str(decision.get("next_intent") or ""),
                    wait_minutes=0,
                    planned_at=now_utc,
                )
                if _effective_topic:
                    _thread.note_followup(_effective_topic, now=now_utc)
            except Exception as _plan_err:  # noqa: BLE001
                logger.debug("消费/保存计划失败（忽略）user=%s: %s", user_key, _plan_err)
            if _recall.items:
                try:
                    _thread = ThreadState(str(user_key), char_id)
                    for _item in _recall.items:
                        _thread.mark_recalled(
                            str(_item.get("topic_id") or ""),
                            now=now_utc,
                        )
                except Exception as _recall_err:  # noqa: BLE001
                    logger.debug("复提记账失败（忽略）user=%s: %s", user_key, _recall_err)
            if eng is not None and hasattr(eng, "commit_sent"):
                with contextlib.suppress(Exception):
                    eng.commit_sent(
                        {
                            "message": message,
                            "type": "llm_proactive",
                            "reason": decision.get("reason") or "",
                        }
                    )
            append_proactive_event(
                session_key=user_key,
                sent=True,
                message=message,
                reason=str(decision.get("reason") or ""),
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            logger.info("proactive LLM delivered user=%s %s", user_key, message[:40])
            _cleared = self._clear_deliver_failure(str(user_key))
            if _cleared:
                self._persist_throttle_ledger()
        else:
            if _deliver_outcome in _CONTENT_REJECT_OUTCOMES:
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason=_deliver_outcome,
                    message=message[:80],
                    character_id=char_id,
                )
                logger.info(
                    "proactive 内容拦截（不计熔断）user=%s outcome=%s",
                    user_key, _deliver_outcome,
                )
                return
            fails, backoff_min = self._register_deliver_failure(str(user_key))
            self._persist_throttle_ledger()
            logger.info(
                "proactive 投递失败 user=%s 连续第%d次 → 退避 %d 分钟",
                user_key, fails, backoff_min,
            )
            _err_raw = str(
                getattr(self, "_last_deliver_errors", {}).pop(str(user_key), "") or ""
            )
            if not _err_raw:
                _err_raw = str(getattr(self, "_last_deliver_error", "") or "")
            _err_class = _classify_deliver_error(_err_raw)
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason=f"deliver_failed_backoff_{backoff_min}m{_err_class}",
                message=message[:80],
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
    def set_delivery_loop(self, getter: Callable[[], Any]) -> None:
        self._delivery_loop_getter = getter
    def _run_blocking(self, coro_factory: Callable[[], Any]) -> Any:
        loop = None
        if self._delivery_loop_getter is not None:
            with contextlib.suppress(Exception):
                loop = self._delivery_loop_getter()
        if loop is not None and not loop.is_closed():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                fut = asyncio.run_coroutine_threadsafe(coro_factory(), loop)
                return fut.result()
            raise RuntimeError("投递循环与当前运行循环相同，阻塞等待必死锁")
        from utils.async_utils import run_on_shared_loop
        return run_on_shared_loop(coro_factory())
    def _spawn_voice_reconcile(
        self, cid: int, message: str, session_key: str, character_id: str,
    ) -> None:
        if not cid or not session_key:
            return
        def _worker() -> None:
            try:
                from proactive import runtime_plane
                row = runtime_plane.wait_for_receipt(int(cid), timeout=120.0)
            except Exception as e:  # noqa: BLE001
                logger.debug("[主动消息] 语音对账等待失败 cid=%s: %s", cid, e)
                return
            if str((row or {}).get("status") or "") != "accepted":
                return
            try:
                self._record_outbound(
                    message, session_key, character_id=character_id,
                    channel="proactive_voice",
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("[主动消息] 语音对账回写历史失败 cid=%s: %s", cid, e)
            try:
                import hashlib

                from agent_core import events
                dedup = (
                    f"proactive_voice_reconcile:{session_key}:"
                    f"{hashlib.sha256(str(message or '').encode('utf-8')).hexdigest()[:16]}"
                )
                events.record_event(
                    "agent_msg",
                    session_key=session_key,
                    character_id=str(character_id or ""),
                    source="scheduler/voice_reconcile",
                    dedupe_key=dedup,
                    payload={
                        "phase": "proactive_delivered",
                        "channel": "proactive_voice",
                        "text_len": len(str(message or "")),
                        "character_id": str(character_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("[主动消息] 语音对账影子账本失败 cid=%s: %s", cid, e)
        threading.Thread(target=_worker, daemon=True, name="voice-reconcile").start()
    def _recent_assistant_texts_for_guard(
        self, session_key: str | None, character_id: str | None = None,
    ) -> list[str] | None:
        key = str(session_key or "").strip()
        if not key:
            return None
        try:
            memory = self._resolve_memory()
            getter = getattr(memory, "get_chat_context", None)
            if getter is None:
                return None
            rows, _summary = getter(
                session_id=key,
                keep_recent=10,
                character_id=str(character_id or ""),
                summarize=False,
            )
            from utils.outbound_quality import extract_recent_assistant_messages
            texts = extract_recent_assistant_messages(rows)
            return texts or None
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "主动线终审守卫历史读取失败（fail-open）session=%s: %s", key, exc,
            )
            return None
    def _pop_deliver_outcome(self, session_key: str | None) -> str:
        outcomes = getattr(self, "_last_deliver_outcomes", None)
        if not isinstance(outcomes, dict):
            return ""
        return str(outcomes.pop(str(session_key or ""), "") or "")
    def _deliver(
        self, message: str, session_key: str | None = None, character_id: str | None = None,
        quiet_hours: tuple[int, int] | None = None, *, voice: bool = False,
        channel: str = "",
    ) -> bool:
        from utils.prompt_sanitize import terminal_reply_guard
        _outcomes = getattr(self, "_last_deliver_outcomes", None)
        if not isinstance(_outcomes, dict):
            _outcomes = self._last_deliver_outcomes = {}
        _outcomes.pop(str(session_key or ""), None)
        guarded = terminal_reply_guard(
            message,
            user_msg="",
            character_name="",
            session_key=str(session_key or ""),
            character_id=str(character_id or ""),
            reply_mode=read_reply_mode(
                str(session_key or "") or None, str(character_id or "") or None,
            ),
            recent_assistant_messages=self._recent_assistant_texts_for_guard(
                session_key, character_id,
            ),
        )
        if not guarded:
            logger.warning("[主动消息] 终审守卫拦截（哨兵/退化回复），不投递")
            _outcomes[str(session_key or "")] = "guard_intercepted"
            return False
        message = guarded
        recent_for_judge = []
        try:
            _stash = getattr(self, "_judge_recent", None)
            if isinstance(_stash, dict):
                with self._ledger_scope():
                    recent_for_judge = _stash.pop(str(session_key or ""), []) or []
        except Exception:  # noqa: BLE001
            recent_for_judge = []
        topic_context = ""
        try:
            _topic_stash = getattr(self, "_judge_topic", None)
            if isinstance(_topic_stash, dict):
                with self._ledger_scope():
                    topic_context = str(_topic_stash.pop(str(session_key or ""), "") or "")
        except Exception:  # noqa: BLE001
            topic_context = ""
        try:
            from proactive.post_draft_judge import judge_proactive_message
            _quiet = quiet_hours
            if _quiet is None:
                try:
                    _quiet = self.get_quiet_hours() if hasattr(self, "get_quiet_hours") else None
                except Exception:  # noqa: BLE001
                    _quiet = None
            judge_llm = getattr(self, "_llm_provider", None)
            if judge_llm is None:
                _resolver = getattr(self, "_session_llm_resolver", None)
                if _resolver is not None:
                    try:
                        judge_llm = _resolver(str(session_key or ""))
                    except Exception as _llm_err:  # noqa: BLE001
                        logger.debug("judge 会话 LLM 解析失败（fail-closed）: %s", _llm_err)
                        judge_llm = None
            verdict = judge_proactive_message(
                message,
                llm=judge_llm,
                recent=recent_for_judge,
                quiet_hours=_quiet,
                session_key=str(session_key or ""),
                topic_context=topic_context,
            )
            if not verdict.allow:
                logger.info(
                    "[主动消息] post-draft judge 拒绝投递 session=%s reason=%s",
                    session_key, verdict.reason,
                )
                if verdict.reason == "judge_unavailable":
                    _outcomes[str(session_key or "")] = "judge_unavailable"
                    return False
                _outcomes[str(session_key or "")] = "judge_rejected"
                return False
        except Exception as e:  # noqa: BLE001
            logger.warning("[主动消息] judge 异常（fail-closed 不投递）: %s", e)
            _outcomes[str(session_key or "")] = "judge_rejected"
            return False
        if session_key:
            from api.consent import outbound_allowed_for_session_sync
            if not outbound_allowed_for_session_sync(str(session_key)):
                logger.info("[主动消息] 账号未同意协议，停发 session=%s", session_key)
                return False
        if session_key:
            current_character = self._resolve_character_id(str(session_key))
            if character_id is not None and character_id != current_character:
                logger.info("主动草稿角色已切换，取消投递 session=%s", session_key)
                return False
            character_id = current_character
        try:
            if quiet_hours is None:
                if voice:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(message, session_key, voice=True)
                        )
                    )
                else:
                    delivered = bool(
                        self._run_blocking(lambda: self._send_targeted(message, session_key))
                    )
            else:
                if voice:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(
                                message, session_key, quiet_hours=quiet_hours, voice=True,
                            )
                        )
                    )
                else:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(
                                message, session_key, quiet_hours=quiet_hours,
                            )
                        )
                    )
        except Exception as e:  # noqa: BLE001
            logger.error("主动消息投递失败（不记账、不扣配额）: %s", e)
            return False
        if delivered:
            self._record_outbound(
                message, session_key, character_id=character_id,
                channel=channel or ("proactive_voice" if voice else "proactive"),
            )
        return delivered
    @staticmethod
    def _is_wechat_session_key(session_key: str) -> bool:
        return session_key_mod.is_wechat_key(session_key)
    async def _send_targeted(
        self, message: str, session_key: str | None = None,
        quiet_hours: tuple[int, int] | None = None, *, voice: bool = False,
    ) -> bool:
        self._last_deliver_error = ""
        _err_key = str(session_key or "")
        _errors = getattr(self, "_last_deliver_errors", None)
        if _errors is None:
            _errors = self._last_deliver_errors = {}
        _errors.pop(_err_key, None)
        def _mark_deliver_error(reason: str) -> None:
            self._last_deliver_error = reason
            _errors[_err_key] = reason
        if quiet_hours is None:
            blocked = self._is_quiet_hours()
            window = getattr(self, "_quiet_hours", None) or (23, 7)
        else:
            blocked = self._quiet_hours_contains(quiet_hours)
            window = quiet_hours
        if blocked:
            _mark_deliver_error("quiet_hours")
            logger.warning(
                "免打扰时段(%s-%s)：消息未投递（无紧急旁路），内容不计数不扣配额",
                window[0], window[1],
            )
            return False
        if session_key:
            if not self._is_wechat_session_key(session_key):
                sender = self._channel_instances.get("websocket")
                if sender is not None:
                    try:
                        if asyncio.iscoroutinefunction(sender):
                            await sender(message, session_key=session_key)
                        else:
                            sender(message, session_key=session_key)
                        logger.info("主动消息已定向投递: websocket session=%s", session_key)
                        return True
                    except TypeError as e:
                        logger.warning(
                            "websocket 通道不接受 session_key，定向消息拒绝降级为广播: session=%s %s",
                            session_key, e,
                        )
                        return False
                    except Exception as e:  # noqa: BLE001
                        logger.warning("web 定向投递失败 session=%s: %s", session_key, e)
                        self._channel_instances["websocket"] = None
                logger.warning(
                    "web 会话定向投递未成功（通道不可用），不回退广播: session=%s", session_key
                )
                return False
            if voice:
                try:
                    from utils.proactive_voice_delivery import send_proactive_voice
                    _voice_char = ""
                    try:
                        _voice_char = str(self._resolve_character_id(str(session_key or "")) or "")
                    except Exception:  # noqa: BLE001
                        _voice_char = ""
                    v_ok, v_reason, v_cid = await asyncio.to_thread(
                        send_proactive_voice,
                        str(session_key or ""),
                        message,
                        _voice_char,
                    )
                    if v_ok:
                        logger.info(
                            "[主动消息] 语音条已投递 session=%s chars=%d",
                            session_key, len(message),
                        )
                        return True
                    if str(v_reason) == "unconfirmed_claimed":
                        logger.warning(
                            "[主动消息] 语音回执未确认且已被认领，跳过文字回落防双发 session=%s",
                            session_key,
                        )
                        self._spawn_voice_reconcile(
                            int(v_cid or 0), message, str(session_key or ""), _voice_char,
                        )
                        return False
                    logger.info(
                        "[主动消息] 语音投递失败，回落文字 session=%s reason=%s",
                        session_key, v_reason,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("[主动消息] 语音投递异常，回落文字 session=%s: %s",
                                   session_key, e)
            sender = self._channel_instances.get("wechat")
            if sender is not None:
                try:
                    if asyncio.iscoroutinefunction(sender):
                        await sender(message, session_key=session_key)
                    else:
                        sender(message, session_key=session_key)
                    logger.info("主动消息已定向投递: wechat session=%s", session_key)
                    return True
                except TypeError as e:
                    _mark_deliver_error(f"session_key_unsupported: {e}")
                    logger.warning(
                        "wechat 通道不接受 session_key，定向消息拒绝降级为广播: session=%s %s",
                        session_key, e,
                    )
                    return False
                except Exception as e:  # noqa: BLE001
                    _mark_deliver_error(str(e)[:200])
                    logger.warning("定向投递失败 session=%s: %s", session_key, e)
                    self._channel_instances["wechat"] = None
            if not self._last_deliver_error:
                _mark_deliver_error("channel_unavailable")
            logger.warning("微信定向投递未成功（通道不可用），不回退广播: session=%s", session_key)
            return False
        if quiet_hours is None:
            return await self._send_to_all(message)
        return await self._send_to_all(message, quiet_hours=quiet_hours)
    def _run_memory_curator(self) -> None:
        try:
            from shisi.agent_plane.curator import run_curator_all_known
            orch = None
            try:
                from api.deps import deps
                orch = getattr(deps, "orch", None)
            except Exception:  # noqa: BLE001
                orch = None
            sm = None
            llm = self._llm_provider
            if orch is not None:
                comps = getattr(orch, "components", None) or {}
                mem = comps.get("memory")
                sm = getattr(mem, "structured_memory", None) or getattr(mem, "_sm", None)
                if llm is None:
                    llm = comps.get("llm")
            if sm is None:
                logger.info("memory curator: structured_memory 不可用，跳过")
                return
            result = run_curator_all_known(sm, llm=llm, llm_resolver=self._session_llm_resolver)
            logger.info("memory curator done: %s", result.get("sessions"))
        except Exception as e:  # noqa: BLE001
            logger.warning("memory curator failed: %s", e)
        try:
            from shisi.agent_plane.event_ledger import (
                EVENT_PROFILE_CORRECT,
                EVENT_PROFILE_UPDATE,
                default_ledger,
            )
            removed = default_ledger().prune(
                retention_days=30,
                preserve_types=(EVENT_PROFILE_UPDATE, EVENT_PROFILE_CORRECT),
            )
            if removed:
                logger.info("event_ledger 保留清理：删除 %d 条 30 天前事件", removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("event_ledger prune failed: %s", e)
    def _run_daily_maintenance(self) -> None:
        try:
            from utils.topic_state import purge_expired
            _removed = purge_expired(force=True)
            if _removed:
                logger.info("话题状态 TTL 清理：删除 %d 条过期行", _removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("话题状态 TTL 清理失败: %s", e)
        try:
            from api.lifecycle import purge_expired_user_sessions_sync
            _removed = purge_expired_user_sessions_sync()
            if _removed:
                logger.info("过期登录会话清理：删除 %d 行", _removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("过期登录会话清理失败: %s", e)
        if self._daily_maintenance:
            try:
                self._daily_maintenance()
                logger.info("Daily maintenance completed")
            except Exception as e:  # noqa: BLE001
                logger.error("Daily maintenance failed: %s", e)
        try:
            hours = self._hours_since_last_emotion_decay()
            if hours > 0:
                from api.deps import deps as _deps
                user_mgr = getattr(_deps, "gf", None)
                decayed = 0
                if user_mgr is not None and hasattr(user_mgr, "apply_time_decay_all"):
                    decayed += user_mgr.apply_time_decay_all(hours)
                try:
                    orch = getattr(_deps, "orch", None)
                    if orch is not None and hasattr(orch, "apply_request_emotion_decay"):
                        decayed += int(orch.apply_request_emotion_decay(hours) or 0)
                except Exception:  # noqa: BLE001
                    logger.debug("请求级情绪衰减失败（忽略）", exc_info=True)
                new_base = datetime.now(tz=timezone.utc)
                self._last_emotion_decay = new_base
                self._persist_last_emotion_decay(new_base)
                logger.info(
                    "情感时间衰减已应用: %.2f 小时，覆盖 %d 个引擎", hours, decayed
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("情感时间衰减任务失败: %s", e)
        try:
            from api.deps import deps as _deps
            shisi_reg = getattr(_deps, "shisi_reg", None)
            if shisi_reg is not None:
                enhancer = getattr(shisi_reg, "affinity_enhancer", None)
                if enhancer is not None:
                    if hasattr(enhancer, "decay_all"):
                        total_decay = enhancer.decay_all()
                        if total_decay > 0:
                            logger.info("好感度衰减完成 total=%.2f", total_decay)
                    else:
                        character_ids = list(getattr(enhancer, "_values", {}).keys())
                        total_decay = 0.0
                        decayed_count = 0
                        for cid in character_ids:
                            decay = enhancer.apply_decay(cid)
                            if decay > 0:
                                total_decay += decay
                                decayed_count += 1
                        if decayed_count > 0:
                            logger.info(
                                "好感度衰减完成: %d/%d 个角色衰减, 总衰减 %.2f",
                                decayed_count, len(character_ids), total_decay,
                            )
        except Exception as e:  # noqa: BLE001
            logger.warning("好感度衰减任务失败: %s", e)
        try:
            maintained = run_achievement_maintenance()
            if maintained:
                logger.info("成就每日兜底重算完成: %d 个角色", maintained)
        except Exception as e:  # noqa: BLE001
            logger.warning("成就兜底重算任务失败: %s", e)
        self._check_important_dates()
    def _check_important_dates(self) -> None:
        self._refresh_binding_truth()
        if self._is_quiet_hours():
            logger.info(
                "[重要日期] 处于免打扰时段(%02d-%02d)，等待静默结束后补发",
                self._quiet_hours[0], self._quiet_hours[1],
            )
            return
        try:
            from utils.important_dates import check_today, parse_birthday_hint
            now_local_ts = _local_now()
            today_key = f"{now_local_ts:%Y-%m-%d}"
            mmdd = now_local_ts.strftime("%m-%d")
            user_keys = self._collect_ase_user_keys()
            active_id = ""
            try:
                from api.deps import deps as _deps
                cm = getattr(getattr(_deps, "shisi_reg", None), "character_manager", None)
                active_id = (cm.get_active_id() if cm else "") or ""
            except Exception:  # noqa: BLE001
                active_id = ""
            global_hits = check_today(active_id, now_local_ts) if active_id else []
            if not user_keys:
                return
            for user_key in user_keys:
                birthday_hit = False
                try:
                    from shisi.agent_plane.runtime import project_profile_for
                    from utils.important_dates import (
                        lunar_birthday_matches,
                        parse_birthday_hint,
                    )
                    hint = str((project_profile_for(user_key) or {}).get("birthday") or "")
                    birthday_hit = bool(
                        parse_birthday_hint(hint) == mmdd
                        or lunar_birthday_matches(hint, now_local_ts)
                    )
                except Exception as e:  # noqa: BLE001
                    logger.debug("[重要日期] 画像生日读取失败 user=%s: %s", user_key, e)
                if birthday_hit:
                    self._send_date_wish(
                        user_key, today_key, label="你的生日",
                        kind="birthday", names="你的生日",
                    )
                if global_hits and not birthday_hit:
                    names = "、".join(h.get("name", "") for h in global_hits)
                    kinds = "/".join(sorted({h.get("kind", "custom") for h in global_hits}))
                    self._send_date_wish(
                        user_key, today_key, label=names,
                        kind="birthday" if "birthday" in kinds else "anniversary",
                        names=names,
                    )
        except Exception as e:  # noqa: BLE001
            logger.warning("重要日期检查失败: %s", e)
    def _send_date_wish(self, user_key: str, today_key: str, *,
                        label: str, kind: str, names: str) -> None:
        dedup_key = f"{today_key}|{user_key}|{label}"
        if dedup_key in self._important_dates_sent:
            return
        char_id = self._resolve_character_id(str(user_key))
        wish = "生日快乐" if kind == "birthday" else "纪念日快乐"
        message = f"今天是个特别的日子（{names}）。{wish}呀！"
        try:
            system_prompt = ""
            _speaker_on = False
            try:
                from utils.speaker_switches import speaker_reminder_enabled
                _speaker_on = speaker_reminder_enabled()
            except Exception:  # noqa: BLE001
                _speaker_on = False
            if _speaker_on:
                try:
                    from speaker import Speaker, UtteranceIntent
                    system_prompt = Speaker().build_system_prompt(
                        UtteranceIntent("important_date", str(user_key), char_id),
                        base="",
                    )
                except Exception as _speaker_exc:  # noqa: BLE001
                    logger.debug(
                        "[重要日期] Speaker 提示词构造失败，回退人设原文: %s",
                        _speaker_exc,
                    )
                    system_prompt = ""
            if not system_prompt:
                from proactive.proactive_context import load_full_persona_hint
                system_prompt = load_full_persona_hint(char_id) or ""
            llm = self._session_llm_resolver(user_key) if self._session_llm_resolver else self._resolve_proactive_llm()
            if llm is not None and hasattr(llm, "chat_sync"):
                polished = llm.chat_sync(
                    query=(
                        f"以角色口吻给对方发一条{'生日' if kind == 'birthday' else '纪念日'}祝福，"
                        f"提到「{names}」，2-3 句话，真挚不说教："
                    ),
                    system_prompt=system_prompt,
                    max_tokens=150, temperature=0.8,
                )
                cleaned = sanitize_message(str(polished or ""))
                if cleaned:
                    message = cleaned
        except Exception as e:  # noqa: BLE001
            logger.debug("[重要日期] LLM 润色失败，用模板: %s", e)
        if char_id != self._resolve_character_id(str(user_key)):
            logger.info("[重要日期] 生成期间角色切换，取消旧草稿 user=%s", user_key)
            return
        _quiet_window = self._quiet_hours_for_session(str(user_key), char_id)
        logger.info("[重要日期] 命中 %s（user=%s），定向发送祝福", names, user_key)
        if self._deliver(
            message, session_key=user_key, character_id=char_id,
            channel="important_date", quiet_hours=_quiet_window,
        ):
            try:
                from agent_core import events as _ac_events
                _ac_blessing_dedup = f"proactive_blessing:{user_key}:{today_key}"
                _ac_events.record_event(
                    "agent_msg",
                    session_key=str(user_key),
                    character_id=str(char_id or ""),
                    source="scheduler/blessing",
                    dedupe_key=_ac_blessing_dedup,
                    payload={
                        "phase": "blessing_delivered",
                        "text_len": len(message),
                        "character_id": str(char_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as _agent_exc:  # noqa: BLE001
                logger.debug("[agent_core][step=hook_blessing_skipped] %s", _agent_exc)
            with self._ledger_scope():
                self._important_dates_sent.add(dedup_key)
            self._persist_throttle_ledger()
            logger.info("[重要日期] 祝福已送达: %s user=%s", names, user_key)
        else:
            logger.warning(
                "[重要日期] 祝福未送达，将在下一个非静默小时重试: %s user=%s",
                names, user_key,
            )
    def _reset_daily(self) -> None:
        if self.ase and hasattr(self.ase, "reset_daily_count"):
            self.ase.reset_daily_count()
            n = 1
            if hasattr(self.ase, "iter_engines"):
                n = sum(1 for _ in self.ase.iter_engines())
            logger.info("Daily ASE count reset (engines=%d)", n)
        self._save_state()
    def _save_state(self) -> None:
        if self.ase and hasattr(self.ase, "save_state"):
            try:
                self.ase.save_state()
            except Exception as e:  # noqa: BLE001
                logger.warning("State save failed: %s", e)
    def _hours_since_last_emotion_decay(self) -> float:
        if self._last_emotion_decay is None:
            self._last_emotion_decay = self._default_last_emotion_decay()
            return 0.0
        now_utc = datetime.now(tz=timezone.utc)
        base = self._last_emotion_decay
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        delta = now_utc - base
        return max(0.0, delta.total_seconds() / 3600)
    @staticmethod
    def _default_last_emotion_decay() -> datetime:
        now_utc = datetime.now(tz=timezone.utc)
        yesterday = now_utc - timedelta(days=1)
        return yesterday.replace(hour=now_utc.hour, minute=now_utc.minute,
                                 second=0, microsecond=0)
    def _load_last_emotion_decay(self) -> datetime:
        raw = ""
        try:
            data = json_state.read_json(self._CONFIG_PATH, default={}) or {}
            raw = str(data.get("last_emotion_decay") or "")
        except Exception as e:  # noqa: BLE001
            logger.warning("读取情绪衰减基准失败，按默认回填: %s", e)
        if raw:
            try:
                parsed = datetime.fromisoformat(raw)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed
            except ValueError as e:
                logger.warning("情绪衰减基准格式非法（%s），按默认回填: %s", raw, e)
        fallback = self._default_last_emotion_decay()
        self._persist_last_emotion_decay(fallback)
        return fallback
    def _persist_last_emotion_decay(self, value: datetime) -> None:
        try:
            def _mutate(data: dict[str, Any]) -> None:
                data["last_emotion_decay"] = value.isoformat()
            json_state.update_json(self._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("持久化情绪衰减基准失败: %s", e)
    _THROTTLE_KEY = "throttle"
    def _load_throttle_ledger(self) -> None:
        try:
            data = json_state.read_json(self._CONFIG_PATH, default={}) or {}
        except Exception as e:  # noqa: BLE001
            logger.warning("读取节流账本失败（按空账本启动）: %s", e)
            return
        raw = data.get(self._THROTTLE_KEY)
        if not isinstance(raw, dict):
            return
        next_ok = raw.get("llm_proactive_next_ok")
        if isinstance(next_ok, dict):
            loaded: dict[str, float] = {}
            for k, v in next_ok.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded[str(k)] = fv
            self._llm_proactive_next_ok = loaded
        fails = raw.get("deliver_fail_counts")
        if isinstance(fails, dict):
            loaded_f: dict[str, int] = {}
            for k, v in fails.items():
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    continue
                if iv > 0:
                    loaded_f[str(k)] = iv
            self._deliver_fail_counts = loaded_f
        seen_ts = raw.get("deliver_fail_counts_ts")
        if isinstance(seen_ts, dict):
            loaded_seen: dict[str, float] = {}
            for k, v in seen_ts.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded_seen[str(k)] = fv
            self._deliver_fail_seen = loaded_seen
        disabled = raw.get("disabled_event_day")
        if isinstance(disabled, dict):
            self._disabled_event_day = {
                str(k): str(v) for k, v in disabled.items() if str(v or "")
            }
        wait_day = raw.get("wait_window_event_day")
        if isinstance(wait_day, dict):
            self._wait_window_event_day = {
                str(k): str(v) for k, v in wait_day.items() if str(v or "")
            }
        quiet_day = raw.get("quiet_event_day")
        if isinstance(quiet_day, dict):
            self._quiet_event_day = {
                str(k): str(v) for k, v in quiet_day.items() if str(v or "")
            }
        degraded_day = raw.get("model_degraded_event_day")
        if isinstance(degraded_day, dict):
            self._model_degraded_event_day = {
                str(k): str(v) for k, v in degraded_day.items() if str(v or "")
            }
        gate_skip_day = raw.get("gate_skip_event_day")
        if isinstance(gate_skip_day, dict):
            self._gate_skip_event_day = {
                str(k): str(v) for k, v in gate_skip_day.items() if str(v or "")
            }
        sent = raw.get("important_dates_sent")
        if isinstance(sent, list):
            self._important_dates_sent = {str(x) for x in sent if str(x or "")}
        circuit = raw.get("deliver_circuit_open")
        if isinstance(circuit, dict):
            loaded_circuit: dict[str, float] = {}
            for k, v in circuit.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded_circuit[str(k)] = fv
            self._deliver_circuit_open = loaded_circuit
    def _ledger_snapshot(self) -> dict[str, Any]:
        return {
            "llm_proactive_next_ok": {
                k: float(v) for k, v in self._llm_proactive_next_ok.items()
            },
            "deliver_fail_counts": {
                k: int(v) for k, v in self._deliver_fail_counts.items()
            },
            "deliver_fail_counts_ts": {
                k: float(v) for k, v in getattr(self, "_deliver_fail_seen", {}).items()
            },
            "deliver_circuit_open": {
                k: float(v) for k, v in getattr(self, "_deliver_circuit_open", {}).items()
            },
            "disabled_event_day": dict(self._disabled_event_day),
            "wait_window_event_day": dict(self._wait_window_event_day),
            "quiet_event_day": dict(self._quiet_event_day),
            "model_degraded_event_day": dict(getattr(self, "_model_degraded_event_day", {})),
            "gate_skip_event_day": dict(getattr(self, "_gate_skip_event_day", {})),
            "important_dates_sent": sorted(self._important_dates_sent)[-200:],
        }
    def _persist_throttle_ledger(self) -> None:
        try:
            lock = getattr(self, "_ledger_lock", None)
            if lock is not None:
                with lock:
                    snapshot = self._ledger_snapshot()
            else:
                snapshot = self._ledger_snapshot()
            def _mutate(data: dict[str, Any]) -> None:
                data[self._THROTTLE_KEY] = snapshot
            json_state.update_json(self._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("持久化节流账本失败（内存态仍生效）: %s", e)
    def purge_throttle_for(self, owner_id: int, session_keys: list[str] | None = None) -> int:
        uid = int(owner_id)
        explicit = {str(k) for k in (session_keys or []) if str(k)} | {str(uid)}
        def _owned(key: str) -> bool:
            if key in explicit:
                return True
            return session_key_mod.owner_of(key) == uid
        def _dedup_user_key(entry: str) -> str:
            return entry.partition("|")[2].partition("|")[0]
        removed = 0
        with self._ledger_scope():
            for ledger in (
                self._llm_proactive_next_ok,
                self._deliver_fail_counts,
                self._disabled_event_day,
                self._wait_window_event_day,
                self._quiet_event_day,
                getattr(self, "_model_degraded_event_day", {}),
            ):
                victims = [k for k in list(ledger) if _owned(str(k))]
                for k in victims:
                    ledger.pop(k, None)
                    removed += 1
            gate_skip_map = getattr(self, "_gate_skip_event_day", None)
            if isinstance(gate_skip_map, dict):
                victims = [
                    k for k in list(gate_skip_map)
                    if _owned(str(k).rpartition("|")[0])
                ]
                for k in victims:
                    gate_skip_map.pop(k, None)
                    removed += 1
            seen = getattr(self, "_deliver_fail_seen", None)
            if isinstance(seen, dict):
                for k in [k for k in list(seen) if _owned(str(k))]:
                    seen.pop(k, None)
            circuit = getattr(self, "_deliver_circuit_open", None)
            if isinstance(circuit, dict):
                for k in [k for k in list(circuit) if _owned(str(k))]:
                    circuit.pop(k, None)
                    removed += 1
            date_victims = [
                x for x in list(self._important_dates_sent)
                if _owned(_dedup_user_key(str(x)))
            ]
            for x in date_victims:
                self._important_dates_sent.discard(x)
                removed += 1
        if removed:
            self._persist_throttle_ledger()
        return removed
    def get_jobs(self) -> list[dict[str, Any]]:
        if not self._scheduler:
            return []
        jobs = []
        for job in self._scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run": str(job.next_run_time) if job.next_run_time else None,
            })
        return jobs
    def _health_check_channels(self) -> None:
        for name in list(self._channel_instances.keys()):
            if self._channel_instances.get(name) is None:
                factory = self._channels.get(name)
                if factory:
                    try:
                        instance = factory()
                        if instance is not None:
                            self._channel_instances[name] = instance
                            logger.info("通道已重连: %s", name)
                        else:
                            logger.debug("通道 %s 暂未就绪，等待依赖注入", name)
                    except Exception as e:
                        logger.debug("通道重连失败: %s - %s", name, e)
    def health_check(self) -> dict:
        result = {
            "running": self._scheduler is not None and self._scheduler.running,
            "apscheduler_available": HAS_APSCHEDULER,
            "jobs": len(self.get_jobs()) if self._scheduler else 0,
        }
        rp = self._plane()
        beat: dict = {"holder": "", "age_seconds": None, "alive": False}
        if rp is not None:
            with contextlib.suppress(Exception):
                beat = rp.runtime_status("scheduler")
        result["beat_alive"] = bool(beat.get("alive"))
        result["beat_holder"] = str(beat.get("holder") or "")
        result["beat_age_seconds"] = beat.get("age_seconds")
        return result
