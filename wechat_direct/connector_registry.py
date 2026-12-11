from __future__ import annotations

import contextlib
import logging
import threading
from typing import Any

from wechat_direct import channel_paths

logger = logging.getLogger("wechat_direct.registry")
_registry: ConnectorRegistry | None = None
_registry_lock = threading.Lock()
class ChannelQuotaError(RuntimeError):
    pass
class ChannelSlotError(RuntimeError):
    pass
class ConnectorRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._connectors: dict[tuple[int, int], Any] = {}
        self._poll_lock_fds: dict[tuple[int, int], int] = {}
    def _key(self, user_id: int, slot: int) -> tuple[int, int]:
        return (int(user_id), int(slot))
    def get(self, user_id: int, slot: int = 0):
        with self._lock:
            return self._connectors.get(self._key(user_id, slot))
    def list_for_user(self, user_id: int) -> list[Any]:
        uid = int(user_id)
        with self._lock:
            return [c for (u, _s), c in self._connectors.items() if u == uid]
    def all(self) -> list[tuple[int, int, Any]]:
        with self._lock:
            return [(u, s, c) for (u, s), c in self._connectors.items()]
    def online_count(self) -> int:
        with self._lock:
            return sum(1 for c in self._connectors.values() if getattr(c, "token", ""))
    def _pick_slot(self, user_id: int, prefer: int | None = None) -> int:
        uid = int(user_id)
        with self._lock:
            owned = {s for (u, s) in self._connectors if u == uid}
            if prefer is not None:
                if prefer < 0 or prefer >= channel_paths.MAX_CHANNELS_PER_USER:
                    raise ChannelSlotError(
                        f"用户 {uid} 通道槽位非法 slot={prefer}"
                        f"（合法范围 0~{channel_paths.MAX_CHANNELS_PER_USER - 1}）"
                    )
                return prefer
            for s in range(channel_paths.MAX_CHANNELS_PER_USER):
                if s not in owned:
                    return s
            raise ChannelSlotError(
                f"用户 {uid} 通道已满（一人最多 {channel_paths.MAX_CHANNELS_PER_USER} 条）"
            )
    def ensure(self, user_id: int, slot: int | None = None, user_manager=None, base_url: str | None = None):
        from wechat_direct.wechat_connector import WeChatConnector
        uid = int(user_id)
        with self._lock:
            if slot is None:
                existing = self.list_for_user(uid)
                if existing:
                    return existing[0]
            s = self._pick_slot(uid, slot)
            key = self._key(uid, s)
            conn = self._connectors.get(key)
            if conn is not None:
                return conn
            if self.online_count() >= channel_paths.max_channels():
                raise ChannelQuotaError(
                    f"在线微信通道已达上限 {channel_paths.max_channels()}，请联系管理员"
                )
            channel_paths.ensure_session_dir(uid, s)
            kwargs: dict[str, Any] = {
                "owner_user_id": uid,
                "slot": s,
                "session_dir": channel_paths.session_dir(uid, s),
                "credentials_path": str(channel_paths.credentials_path(uid, s)),
                "state_path": str(channel_paths.state_path(uid, s)),
                "qrcode_path": str(channel_paths.qrcode_path(uid, s)),
                "context_tokens_path": str(channel_paths.context_tokens_path(uid, s)),
            }
            if base_url:
                kwargs["base_url"] = base_url
            if user_manager is not None:
                conn = WeChatConnector(user_manager, **kwargs)
            else:
                conn = WeChatConnector(None, **kwargs)
            self._connectors[key] = conn
            logger.info("创建微信通道实例 user=%s slot=%s", uid, s)
            return conn
    def disconnect(self, user_id: int, slot: int = 0) -> bool:
        uid, s = int(user_id), int(slot)
        try:
            from proactive import runtime_plane
            runtime_plane.set_desired(uid, s, "disabled")
            runtime_plane.presence_release(uid, s)
        except Exception as e:  # noqa: BLE001
            logger.warning("写通道期望态失败 user=%s slot=%s: %s", uid, s, e)
        with self._lock:
            conn = self._connectors.get(self._key(uid, s))
        if conn is None:
            return True
        try:
            conn.stop()
        except Exception as e:  # noqa: BLE001
            logger.warning("断开通道异常 user=%s slot=%s: %s", uid, s, e)
        with self._lock:
            self._connectors.pop(self._key(uid, s), None)
        self._release_poll_lock(uid, s)
        return True
    def retire(self, user_id: int, slot: int = 0, connector: Any | None = None) -> bool:
        uid, s = int(user_id), int(slot)
        with self._lock:
            key = self._key(uid, s)
            current = self._connectors.get(key)
            if connector is not None and current is not None and current is not connector:
                logger.info(
                    "终态回收跳过：registry 当前对象已替换 user=%s slot=%s", uid, s
                )
                return False
            self._connectors.pop(key, None)
        self._release_poll_lock(uid, s)
        logger.info("通道终态回收 user=%s slot=%s", uid, s)
        return True
    def purge_user(self, user_id: int) -> int:
        uid = int(user_id)
        slots = [s for (u, s) in self.all() if u == uid]
        for s in slots:
            with contextlib.suppress(Exception):
                self.disconnect(uid, s)
        removed = 0
        with self._lock:
            for s in slots or (0, 1):
                if self._connectors.pop(self._key(uid, s), None) is not None:
                    removed += 1
        return removed
    def remove(self, user_id: int, slot: int = 0) -> None:
        with self._lock:
            self._connectors.pop(self._key(user_id, slot), None)
        self._release_poll_lock(int(user_id), int(slot))
    def _release_poll_lock(self, user_id: int, slot: int) -> None:
        with self._lock:
            fd = self._poll_lock_fds.pop((user_id, slot), None)
        if fd is None:
            return
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:  # noqa: BLE001
            pass
        try:
            import os
            os.close(fd)
        except Exception:  # noqa: BLE001
            pass
        logger.info("已释放通道锁 fd user=%s slot=%s", user_id, slot)
    def status_for_user(self, user_id: int) -> list[dict[str, Any]]:
        from wechat_direct import channel_paths as cp
        uid = int(user_id)
        out: list[dict[str, Any]] = []
        conns = {(getattr(c, "slot", 0)): c for c in self.list_for_user(uid)}
        slots = set(conns.keys()) | set(cp.list_user_slots_with_credentials(uid))
        if not slots:
            slots = {0}
        for slot in sorted(slots):
            conn = conns.get(slot)
            state = self._state_for(uid, slot, conn)
            out.append(state)
        return out
    def primary_status(self, user_id: int) -> dict[str, Any]:
        statuses = self.status_for_user(user_id)
        for st in statuses:
            if st.get("connected"):
                return st
        return statuses[0] if statuses else {
            "connected": False,
            "status": "idle",
            "bot_id": "",
            "owner_user_id": int(user_id),
            "slot": 0,
            "uptime_seconds": 0,
            "messages_today": 0,
            "reconnect_attempts": 0,
        }
    def _state_for(self, user_id: int, slot: int, conn: Any) -> dict[str, Any]:
        from wechat_direct import wechat_connector as wc
        base = wc.load_session_state(user_id, slot)
        if conn is not None and getattr(conn, "token", ""):
            live: dict[str, Any] = {}
            try:
                live = conn.get_status() or {}
                base.update(live)
            except Exception:  # noqa: BLE001
                pass
            base["connected"] = bool(live.get("connected", True))
        else:
            base["connected"] = bool(base.get("connected")) and bool(base.get("bot_id"))
            if conn is None:
                creds = channel_paths.credentials_path(user_id, slot)
                if not creds.exists():
                    base["connected"] = False
                    if base.get("status") == "connected":
                        base["status"] = "idle"
        try:
            window = wc.token_window_state(user_id, slot)
            base["token_window_state"] = window.get("state")
            base["token_window_age_hours"] = window.get("age_hours")
            if window.get("state") == "dead":
                base["connected"] = False
                if base.get("status") not in ("needs_reauth", "disabled"):
                    base["status"] = "degraded"
        except Exception:  # noqa: BLE001 —— 探针故障不改变读面
            pass
        base["owner_user_id"] = int(user_id)
        base["slot"] = int(slot)
        return base
    def _retire_terminal_connectors(self, user_id: int) -> int:
        uid = int(user_id)
        with self._lock:
            terminal = [
                (s, c)
                for (u, s), c in self._connectors.items()
                if u == uid
                and (getattr(c, "_terminal_state", False) or getattr(c, "_stop", False))
            ]
        for s, c in terminal:
            self.retire(uid, s, connector=c)
        return len(terminal)
    def start_login(self, user_id: int, slot: int | None = None, user_manager=None) -> dict[str, Any]:
        uid = int(user_id)
        self._retire_terminal_connectors(uid)
        pick = self._pick_slot(uid, slot)
        try:
            from proactive import runtime_plane
            runtime_plane.set_desired(uid, pick, "connected")
        except Exception as e:  # noqa: BLE001
            logger.warning("写通道期望态失败 user=%s slot=%s: %s", uid, pick, e)
        lock_fd = self._try_acquire_poll_lock(uid, pick)
        if lock_fd is None:
            raise ChannelSlotError(f"用户 {uid} slot={pick} 通道正在被其他进程占用")
        if lock_fd > 0:
            self._poll_lock_fds[(uid, pick)] = lock_fd
        conn = self.ensure(user_id, slot=pick, user_manager=user_manager)
        if getattr(conn, "_terminal_state", False) or getattr(conn, "_stop", False):
            self.retire(uid, pick, connector=conn)
            conn = self.ensure(user_id, slot=pick, user_manager=user_manager)
        conn.allow_interactive_login = True
        def _run() -> None:
            try:
                conn.run()
            except Exception as e:  # noqa: BLE001
                logger.exception("用户 %s 通道登录失败: %s", user_id, e)
        t = threading.Thread(target=_run, daemon=True, name=f"wx-login-{user_id}")
        t.start()
        return {
            "status": "connecting",
            "owner_user_id": int(user_id),
            "slot": int(getattr(conn, "slot", 0)),
            "message": "已触发扫码，请使用你自己的微信扫码登录",
        }
    def restore_on_boot(self, user_manager=None) -> int:
        root = channel_paths.sessions_root()
        restored = 0
        if not root.exists():
            return 0
        for user_dir in root.iterdir():
            if not user_dir.is_dir() or not user_dir.name.isdigit():
                continue
            uid = int(user_dir.name)
            for slot in channel_paths.list_user_slots_with_credentials(uid):
                try:
                    from proactive import runtime_plane
                    if runtime_plane.get_desired(uid, slot) == "disabled":
                        logger.info("通道期望态=disabled，跳过恢复 user=%s slot=%s", uid, slot)
                        continue
                except Exception as e:  # noqa: BLE001
                    logger.warning("读通道期望态失败 user=%s slot=%s: %s", uid, slot, e)
                lock_fd = self._try_acquire_poll_lock(uid, slot)
                if lock_fd is None:
                    logger.info("通道已有其他 worker 持锁，跳过 user=%s slot=%s", uid, slot)
                    continue
                if lock_fd > 0:
                    self._poll_lock_fds[(uid, slot)] = lock_fd
                try:
                    conn = self.ensure(uid, slot=slot, user_manager=user_manager)
                    if getattr(conn, "token", ""):
                        continue
                    conn.allow_interactive_login = False
                    t = threading.Thread(
                        target=conn.run, daemon=True, name=f"wx-restore-{uid}-{slot}"
                    )
                    t.start()
                    restored += 1
                except ChannelQuotaError:
                    logger.warning("通道名额已满，跳过恢复 user=%s slot=%s", uid, slot)
                except Exception as e:  # noqa: BLE001
                    logger.warning("恢复通道失败 user=%s slot=%s: %s", uid, slot, e)
        if restored:
            logger.info("已恢复 %d 条用户微信通道", restored)
        return restored
    @staticmethod
    def _try_acquire_poll_lock(user_id: int, slot: int) -> int | None:
        import os
        try:
            import fcntl
        except ImportError:
            return 0
        lock_file = channel_paths.lock_path(user_id, slot)
        try:
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as e:  # noqa: BLE001
            logger.warning("打开通道锁失败 user=%s slot=%s: %s", user_id, slot, e)
            return 0
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            os.close(fd)
            return None
def get_registry() -> ConnectorRegistry:
    global _registry
    if _registry is None:
        with _registry_lock:
            if _registry is None:
                _registry = ConnectorRegistry()
    return _registry
def get_connector_for_user(user_id: int, slot: int = 0):
    return get_registry().get(user_id, slot)
