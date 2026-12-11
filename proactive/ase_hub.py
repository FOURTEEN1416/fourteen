from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from utils import json_state

logger = logging.getLogger("proactive.ase_hub")
_STATE_DIR = Path(__file__).resolve().parent.parent / "data" / "ase_states"
_INDEX_PATH = _STATE_DIR / "index.json"
_MAX_ENGINES = 64
def safe_state_name(user_key: str) -> str:
    digest = hashlib.md5(str(user_key or "").encode("utf-8")).hexdigest()[:16]
    return f"{digest}.json"
def _remember_index(user_key: str, state_path: str) -> None:
    _update_index(lambda data: data.__setitem__(str(user_key), str(state_path)))
def _forget_index(user_key: str) -> None:
    def _mutate(data: dict[str, Any]) -> None:
        data.pop(str(user_key), None)
    _update_index(_mutate)
def _read_index_raw() -> dict[str, str]:
    raw = json_state.read_json(_INDEX_PATH, default={})
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    return {}
def _update_index(mutate: Callable[[dict[str, Any]], Any]) -> None:
    try:
        json_state.update_json(_INDEX_PATH, lambda data: mutate(data))
    except Exception as e:  # noqa: BLE001
        logger.debug("ASE index write failed: %s", e)
def _forget_user_state_files(user_keys: list[str]) -> int:
    removed = 0
    for key in user_keys:
        try:
            path_str = _read_index_raw().get(str(key), "")
            if path_str:
                Path(path_str).unlink(missing_ok=True)
                removed += 1
        except OSError as e:  # noqa: PERF203
            logger.warning("ASE 状态文件删除失败 key=%s: %s", key, e)
        _forget_index(str(key))
    return removed
def purge_user_states(user_keys: list[str]) -> int:
    _STATE_DIR.mkdir(parents=True, exist_ok=True)
    return _forget_user_state_files([str(k) for k in user_keys if str(k)])
def count_user_states(user_keys: list[str]) -> int:
    raw = _read_index_raw()
    return sum(1 for k in user_keys if str(k) in raw)
def load_user_key_index() -> list[str]:
    return [k for k in _read_index_raw() if k.strip()]
class ASEHub:
    def __init__(self, engine_factory: Callable[..., Any]):
        self._factory = engine_factory
        self._engines: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.RLock()
        self._state_dir = _STATE_DIR
        self._replay: dict[str, Any] = {}
    def _apply_replay(self, eng: Any) -> None:
        if not self._replay:
            return
        qh = self._replay.get("quiet_hours")
        if qh is not None and hasattr(eng, "set_quiet_hours"):
            with contextlib.suppress(Exception):
                eng.set_quiet_hours(*qh)
        rc = self._replay.get("runtime_config")
        if rc and hasattr(eng, "apply_runtime_config"):
            with contextlib.suppress(Exception):
                eng.apply_runtime_config(**rc)
    def forget(self, user_key: str) -> None:
        self._forget(user_key)
        _forget_user_state_files([user_key])
    def _forget(self, user_key: str) -> None:
        with self._lock:
            eng = self._engines.pop(user_key, None)
        if eng is None:
            return
        self.save_engine_state(eng)
        closer = getattr(eng, "close", None)
        if callable(closer):
            with contextlib.suppress(Exception):
                closer()
    @property
    def engine_factory(self) -> Callable[..., Any]:
        return self._factory
    def known_user_keys(self) -> list[str]:
        with self._lock:
            keys = list(self._engines.keys())
        for k, path in _read_index_raw().items():
            if k in keys:
                continue
            if path and not Path(path).exists():
                _forget_index(k)
                continue
            keys.append(k)
        return keys
    def get(self, user_key: str) -> Any:
        key = str(user_key or "").strip()
        if not key:
            raise ValueError("ASEHub.get 需要非空 user_key")
        with self._lock:
            eng = self._engines.get(key)
            if eng is not None:
                self._engines.move_to_end(key)
                refresher = getattr(eng, "refresh_interaction_from_disk", None)
                if callable(refresher):
                    with contextlib.suppress(Exception):
                        refresher()
                return eng
            self._state_dir.mkdir(parents=True, exist_ok=True)
            state_path = str(self._state_dir / safe_state_name(key))
            eng = self._factory(user_key=key, state_path=state_path)
            self._apply_replay(eng)
            binder = getattr(eng, "set_user_key", None)
            if callable(binder):
                with contextlib.suppress(Exception):
                    binder(key)
            self._engines[key] = eng
            while len(self._engines) > _MAX_ENGINES:
                old_key, _old = self._engines.popitem(last=False)
                self.save_engine_state(_old)
                closer = getattr(_old, "close", None)
                if callable(closer):
                    with contextlib.suppress(Exception):
                        closer()
                logger.debug("ASE 引擎 LRU 淘汰 user=%s", old_key)
            logger.info("ASE 引擎创建 user=%s state=%s", key, state_path)
        _remember_index(key, state_path)
        return eng
    @staticmethod
    def save_engine_state(eng: Any) -> None:
        saver = getattr(eng, "save_state", None)
        if callable(saver):
            try:
                saver()
            except Exception as e:  # noqa: BLE001
                logger.debug("ASE 引擎状态落盘失败: %s", e)
    def iter_engines(self):
        with self._lock:
            return list(self._engines.items())
    def save_state(self) -> None:
        for _k, eng in self.iter_engines():
            self.save_engine_state(eng)
    def reset_daily_count(self) -> None:
        for _k, eng in self.iter_engines():
            with contextlib.suppress(Exception):
                eng.reset_daily_count()
    def set_quiet_hours(self, start: int, end: int) -> None:
        self._replay["quiet_hours"] = (start, end)
        for _k, eng in self.iter_engines():
            with contextlib.suppress(Exception):
                eng.set_quiet_hours(start, end)
    def apply_runtime_config(self, **kwargs: Any) -> None:
        merged = self._replay.get("runtime_config", {})
        merged.update({k: v for k, v in kwargs.items() if v is not None})
        self._replay["runtime_config"] = merged
        for _k, eng in self.iter_engines():
            with contextlib.suppress(Exception):
                eng.apply_runtime_config(**kwargs)
    def get_runtime_config(self) -> dict[str, Any]:
        for _k, eng in self.iter_engines():
            if hasattr(eng, "get_runtime_config"):
                cfg = dict(eng.get_runtime_config())
                rc = self._replay.get("runtime_config") or {}
                cfg.update({k: v for k, v in rc.items() if v is not None})
                return cfg
        return {
            "threshold": None, "max_daily_messages": None,
            "min_interval_minutes": None, "cooldown_after_reply_minutes": None,
            "paused": None, **(self._replay.get("runtime_config") or {}),
        }
    def has(self, user_key: str) -> bool:
        with self._lock:
            return str(user_key or "").strip() in self._engines
    def on_chat(
        self,
        user_key: str,
        user_message: str,
        reply: str,
        emotion_state: dict | None = None,
        affinity_level: int | None = None,
        **kwargs: Any,
    ) -> None:
        key = str(user_key or "").strip()
        if not key:
            return
        eng = self.get(key)
        try:
            eng.on_chat(
                user_message,
                reply,
                emotion_state=emotion_state,
                affinity_level=affinity_level,
                **kwargs,
            )
        except TypeError:
            eng.on_chat(user_message, reply)
        self.save_engine_state(eng)
    def tick(self, user_key: str, hours: float, dry_run: bool = False) -> Any:
        return self.get(user_key).tick(hours, dry_run=dry_run)
    def note_user_interaction(self, user_key: str) -> None:
        key = str(user_key or "").strip()
        if not key:
            return
        try:
            eng = self.get(key)
            if hasattr(eng, "note_user_interaction"):
                eng.note_user_interaction()
        except Exception as e:  # noqa: BLE001
            logger.debug("ASE 交互信号写入失败 user=%s: %s", key, e)
    def commit_sent(self, user_key: str, result: dict) -> None:
        eng = self.get(user_key)
        if hasattr(eng, "commit_sent"):
            eng.commit_sent(result)
    def health_check(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._engines)
            last = next(reversed(self._engines.values()), None)
        state = dict(last.health_check()) if last is not None else {}
        state["engine_count"] = count
        return state
    def __getattr__(self, name: str) -> Any:
        with self._lock:
            if not self._engines:
                raise AttributeError(name)
            last = next(reversed(self._engines.values()))
        return getattr(last, name)
