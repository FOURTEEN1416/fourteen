from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)
def run_async(coro) -> Any:
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    if _shared_loop is not None and _shared_loop is running:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
    return run_on_shared_loop(coro)
_shared_loop: asyncio.AbstractEventLoop | None = None
_shared_loop_lock = threading.Lock()
def get_shared_loop() -> asyncio.AbstractEventLoop:
    global _shared_loop  # noqa: PLW0603
    if _shared_loop is not None and _shared_loop.is_running():
        return _shared_loop
    with _shared_loop_lock:
        if _shared_loop is None or not _shared_loop.is_running():
            loop = asyncio.new_event_loop()
            started = threading.Event()
            def _serve() -> None:
                loop.call_soon(started.set)
                loop.run_forever()
            threading.Thread(
                target=_serve, name="shared-async-loop", daemon=True,
            ).start()
            if not started.wait(timeout=5.0):
                logger.warning("shared-async-loop 线程 5s 未就绪（首调用可能延迟）")
            _shared_loop = loop
    return _shared_loop
def run_on_shared_loop(coro, timeout: float | None = None) -> Any:
    loop = get_shared_loop()
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        coro.close()
        raise RuntimeError("不能在共享循环内部同步阻塞等待共享循环自身（必死锁）")
    fut = asyncio.run_coroutine_threadsafe(coro, loop)
    return fut.result(timeout=timeout)
def call_coro_blocking(coro) -> Any:
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is not None and running is get_shared_loop():
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
    return run_on_shared_loop(coro)
