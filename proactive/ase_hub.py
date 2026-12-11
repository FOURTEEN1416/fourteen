"""ASEHub — 按完整会话键隔离的主动消息引擎注册表。

2026-09-21 P1 隔离：旧实现全局单例 ASEEngine，配额/紧迫度/口吻全部用户共享，
A 的「想你」会以同一模板/同一亲密度发给 B。本 hub 为每个 user_key
（微信侧即 `owner:peer@im.wechat`）懒创建独立引擎，状态分文件落盘。
"""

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
    """状态文件已删除时同步移除索引项（旧实现只记不删，索引只增不减）。

    ⚠️ mutate 必须返回 None：`json_state.update_json` 会把非 None 返回值当作
    **整份新文件内容**写回——旧写法 `data.pop(key, None)` 返回被删的路径串，
    索引文件被整个替换成该字符串，其余用户的索引项全部丢失（W9 生命周期
    purge 实测暴露）。
    """

    def _mutate(data: dict[str, Any]) -> None:
        data.pop(str(user_key), None)

    _update_index(_mutate)


def _read_index_raw() -> dict[str, str]:
    raw = json_state.read_json(_INDEX_PATH, default={})
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    return {}


def _update_index(mutate: Callable[[dict[str, Any]], Any]) -> None:
    """锁内读改写索引。

    旧实现是 ``_write_index({**_read_index_raw(), ...})`` —— 「读」发生在
    取锁**之前**，两个并发建引擎的请求会各自基于旧快照写回，后写者覆盖先写者
    （索引丢项 → 该用户状态文件不再被恢复）。现委托 `utils.json_state`，
    读改写全程持同一把跨进程锁。
    """
    try:
        json_state.update_json(_INDEX_PATH, lambda data: mutate(data))
    except Exception as e:  # noqa: BLE001
        logger.debug("ASE index write failed: %s", e)


def _forget_user_state_files(user_keys: list[str]) -> int:
    """删除 user_key 的 ASE 状态文件并清索引项（不触碰进程内引擎）。"""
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
    """账号生命周期（W9）：清除 user_key 的持久化 ASE 状态与索引项。

    进程内引擎缓存由调用方经 ``ASEHub.forget`` 逐 hub 丢弃；本函数只负责
    磁盘真源（状态文件 + index.json）。返回删除的状态文件数。
    """
    _STATE_DIR.mkdir(parents=True, exist_ok=True)
    return _forget_user_state_files([str(k) for k in user_keys if str(k)])


def count_user_states(user_keys: list[str]) -> int:
    raw = _read_index_raw()
    return sum(1 for k in user_keys if str(k) in raw)


def load_user_key_index() -> list[str]:
    return [k for k in _read_index_raw() if k.strip()]


class ASEHub:
    """user_key → ASEEngine 注册表（LRU 上限，状态按用户分文件）。"""

    def __init__(self, engine_factory: Callable[..., Any]):
        self._factory = engine_factory
        self._engines: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.RLock()
        self._state_dir = _STATE_DIR
        # P1-18：hub 级"最近一次全局配置"回放簿——新建引擎（LRU 淘汰后
        # 重新 get、重启后新会话）也必须带上控制台已改的静默窗/暂停/阈值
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
        """公开别名（W9 账号生命周期调用）：丢弃引擎并移除状态文件与索引。"""
        self._forget(user_key)
        _forget_user_state_files([user_key])

    def _forget(self, user_key: str) -> None:
        """丢弃一个引擎（先落盘其状态）。状态文件损坏/重建时用。"""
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
                _forget_index(k)  # P1-18：状态文件已不在 → 索引项回收（旧只记不删）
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
                # 🔴 2026-09-27（W3 缺陷 D 第三面）：缓存命中不能直接 return。
                # 状态文件是多 worker 共享的：用户开口由处理该消息的 worker
                # 推进并落盘，而本进程（master 调度器）持有加载时刻的旧快照，
                # 不看文件版本就会按「几小时前聊过」的紧迫度开口。
                refresher = getattr(eng, "refresh_interaction_from_disk", None)
                if callable(refresher):
                    with contextlib.suppress(Exception):
                        refresher()
                return eng
            self._state_dir.mkdir(parents=True, exist_ok=True)
            state_path = str(self._state_dir / safe_state_name(key))
            eng = self._factory(user_key=key, state_path=state_path)
            self._apply_replay(eng)
            # 绑定归属：引擎据此取**本人**画像（禁止跨用户读取）
            binder = getattr(eng, "set_user_key", None)
            if callable(binder):
                with contextlib.suppress(Exception):
                    binder(key)
            self._engines[key] = eng
            while len(self._engines) > _MAX_ENGINES:
                old_key, _old = self._engines.popitem(last=False)
                # P1-18：淘汰前先落盘（旧实现直接丢——未落盘的冷却/配额随引擎蒸发）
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

    # ── P1-18 全局操作 = 对**所有已加载引擎**扇出（旧实现经 __getattr__
    #    只命中最近一个引擎：控制台暂停/静默窗/日重置对其他用户全部失效）──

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
        """展示口径：优先取已加载引擎的真值；一个都没有时回放 hub 簿记。"""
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
            # 旧签名无 emotion_state/affinity_level
            eng.on_chat(user_message, reply)
        # 2026-12-11：用户开口即清零未回复连击——必须**立刻落盘**。旧实现
        # 只改聊天 worker 的内存，而主动决策在 scheduler worker 读自己的旧
        # 引擎快照（生产实证：磁盘已 0，scheduler 仍按 4 连续跳过 13 次）。
        # 这里只落盘单用户状态，低频事件；失败降级 debug，不影响聊天。
        self.save_engine_state(eng)

    def tick(self, user_key: str, hours: float, dry_run: bool = False) -> Any:
        return self.get(user_key).tick(hours, dry_run=dry_run)

    def note_user_interaction(self, user_key: str) -> None:
        """记录「该用户刚开口」（编排器每轮结束调用）。

        没有这条信号，引擎无法区分「刚聊完」与「几天没理我」——
        旧实现把 `hours_since_chat` 硬编码为 0.0 传给生成提示词。
        """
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

    # ── 健康检查（端点级显式实现，不走 __getattr__ 代理）────
    def health_check(self) -> dict[str, Any]:
        """`/api/proactive/state` 的 hub 真源实现。

        旧实现依赖 ``__getattr__`` 兜底——**无引擎时抛 AttributeError**，
        端点 500（部署验收生产 traceback 实锤）。端点语义是"主动引擎健康态"，
        空 hub 的正确回答是可消费的零态而非炸。
        """
        with self._lock:
            count = len(self._engines)
            last = next(reversed(self._engines.values()), None)
        state = dict(last.health_check()) if last is not None else {}
        state["engine_count"] = count
        return state

    # ── 兼容全局单例用法（调度器探测属性）────────────────
    def __getattr__(self, name: str) -> Any:
        # 仅当至少一个用户引擎存在时代理到「最近」引擎，避免误把全局状态当用户状态
        with self._lock:
            if not self._engines:
                raise AttributeError(name)
            last = next(reversed(self._engines.values()))
        return getattr(last, name)
