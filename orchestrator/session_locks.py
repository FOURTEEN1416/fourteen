from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sys
import threading
import time
from pathlib import Path

from utils.project_paths import project_path

logger = logging.getLogger("session_locks")
_MAX_SESSION_LOCKS = 1000
_SESSION_LOCK_TTL_SECONDS = 3600
_LOCK_ROOT = Path(project_path("data", "session_locks"))
class ProcessSessionLock(asyncio.Lock):
    def __init__(self, session_id: str, namespace: str = "turn"):
        super().__init__()
        self._path = _LOCK_ROOT / (namespace + "-" + hashlib.sha256(session_id.encode()).hexdigest() + ".lock")
        self._fd: int | None = None
        self._thread_gate = threading.Lock()
        self._queued = 0
    async def acquire(self):
        deadline = time.monotonic() + 60
        self._queued += 1
        try:
            while not self._thread_gate.acquire(blocking=False):
                if time.monotonic() >= deadline:
                    raise TimeoutError("同会话排队超时")
                await asyncio.sleep(0.02)
        finally:
            self._queued -= 1
        self._locked = True
        fd = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            deadline = time.monotonic() + 60
            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fd = fd
                    return True
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("同会话跨worker排队超时") from None
                    await asyncio.sleep(0.05)
        except BaseException:
            if fd is not None:
                os.close(fd)
            super().release()
            self._thread_gate.release()
            raise
    def release(self):
        if self._fd is not None:
            fd, self._fd = self._fd, None
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        super().release()
        self._thread_gate.release()
class SessionLockManager:
    def __init__(self) -> None:
        self._session_locks: dict[str, tuple[asyncio.Lock, float]] = {}
        self._session_lock_access_time: dict[str, float] = {}
        self._locks_mutex = threading.Lock()
        self._lock_cleanup_counter: int = 0
    def get_lock(self, session_id: str) -> asyncio.Lock:
        current_time = time.time()
        with self._locks_mutex:
            self._lock_cleanup_counter = (self._lock_cleanup_counter + 1) % 100
            if len(self._session_locks) >= _MAX_SESSION_LOCKS or \
               (len(self._session_locks) > 0 and self._lock_cleanup_counter == 0):
                self._cleanup_expired_locks(current_time)
            if session_id in self._session_locks:
                lock, _ = self._session_locks[session_id]
                self._session_lock_access_time[session_id] = current_time
                return lock
            new_lock = ProcessSessionLock(session_id)
            self._session_locks[session_id] = (new_lock, current_time)
            self._session_lock_access_time[session_id] = current_time
            return new_lock
    def _cleanup_expired_locks(self, current_time: float) -> None:
        expired_sessions = []
        for sid, (lock, created_time) in self._session_locks.items():
            if lock.locked() or getattr(lock, "_waiters", None) or getattr(lock, "_queued", 0):
                continue
            last_access = self._session_lock_access_time.get(sid, created_time)
            if current_time - last_access > _SESSION_LOCK_TTL_SECONDS:
                expired_sessions.append(sid)
        for sid in expired_sessions:
            del self._session_locks[sid]
            if sid in self._session_lock_access_time:
                del self._session_lock_access_time[sid]
        if len(self._session_locks) >= _MAX_SESSION_LOCKS:
            sorted_sessions = sorted(
                self._session_lock_access_time.items(),
                key=lambda x: x[1]
            )
            sessions_to_remove = len(self._session_locks) - _MAX_SESSION_LOCKS + 100
            for sid, _ in sorted_sessions[:sessions_to_remove]:
                if sid in self._session_locks:
                    lock = self._session_locks[sid][0]
                    if lock.locked() or getattr(lock, "_waiters", None) or getattr(lock, "_queued", 0):
                        continue
                    del self._session_locks[sid]
                del self._session_lock_access_time[sid]
        if expired_sessions:
            logger.debug("清理 %d 个过期session锁，当前总数: %d", len(expired_sessions), len(self._session_locks))
    @property
    def active_lock_count(self) -> int:
        return len(self._session_locks)
