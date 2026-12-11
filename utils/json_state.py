from __future__ import annotations

import contextlib
import itertools
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger("utils.json_state")
_process_locks: dict[str, threading.RLock] = {}
_process_locks_guard = threading.Lock()
_tmp_counter = itertools.count(1)
def _tmp_seq() -> int:
    return next(_tmp_counter)
def _process_lock(path: Path) -> threading.RLock:
    key = str(path)
    with _process_locks_guard:
        lock = _process_locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _process_locks[key] = lock
        return lock
@contextmanager
def _file_lock(target: Path) -> Iterator[None]:
    lock_path = target.with_name(target.name + ".lock")
    fd: int | None = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    except OSError as e:  # noqa: BLE001
        logger.warning("打开状态文件锁失败 %s: %s", lock_path, e)
        fd = None
    if fd is None:
        yield
        return
    try:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield
    finally:
        with contextlib.suppress(ImportError, OSError):
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)
def read_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    try:
        if not p.exists():
            return default
        raw = json.loads(p.read_text(encoding="utf-8"))
        if default is not None and isinstance(default, dict) and not isinstance(raw, dict):
            return default
        return raw
    except Exception as e:  # noqa: BLE001
        logger.warning("读取状态文件失败 %s: %s", p, e)
        return default
def atomic_write_json(path: str | Path, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _process_lock(p), _file_lock(p):
        _write_locked(p, payload)
def _replace_with_retry(tmp: Path, target: Path, attempts: int = 4) -> None:
    for i in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except OSError:
            if i + 1 >= attempts or not tmp.exists():
                raise
            time.sleep(0.01 * (i + 1))
def _write_locked(p: Path, payload: str) -> None:
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{_tmp_seq()}.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        _replace_with_retry(tmp, p)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()
def update_json(
    path: str | Path,
    mutate: Callable[[dict[str, Any]], dict[str, Any] | None],
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    p = Path(path)
    with _process_lock(p), _file_lock(p):
        data = read_json(p, default=dict(default or {}))
        if not isinstance(data, dict):
            data = dict(default or {})
        result = mutate(data)
        if result is not None:
            data = result
        _write_locked(p, json.dumps(data, ensure_ascii=False, indent=2))
        return data
