"""Typed event bus：emit / waterfall / parallel / serial / bail 五种派发。

- ``emit``：触发全部 handler，结果忽略；异常只记录不阻断；
- ``waterfall``：中间件链式改写，每个 handler 返回值作为下一个输入，返回 None 保持上值；
- ``parallel``：并发调用全部 handler，返回各自结果（异常位记 None）；
- ``serial``：顺序调用并收集结果；
- ``bail``：顺序调用，首个返回真值的 handler 中止并返回其结果，否则 None。

handler 支持同步函数与协程函数；派发方法均为协程。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("plugin_kernel.events")

Handler = Callable[[str, Any], Any]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = {}
        self.errors: list[dict[str, Any]] = []

    # ── 订阅 / 退订 ───────────────────────────────────────────

    def on(self, event: str, handler: Handler) -> Callable[[], None]:
        self._handlers.setdefault(event, []).append(handler)
        return lambda: self.off(event, handler)

    def off(self, event: str, handler: Handler) -> None:
        handlers = self._handlers.get(event)
        if handlers and handler in handlers:
            handlers.remove(handler)

    def handlers(self, event: str) -> list[Handler]:
        return list(self._handlers.get(event, []))

    # ── 内部：单个 handler 执行（兼容同步 / 协程）────────────

    async def _invoke(self, handler: Handler, event: str, payload: Any) -> Any:
        result = handler(event, payload)
        if inspect.isawaitable(result):
            return await result
        return result

    def _record(self, event: str, exc: Exception) -> None:
        self.errors.append({"event": event, "error": str(exc)})
        logger.debug("事件 handler 异常 event=%s err=%s", event, exc)

    # ── 五种派发 ─────────────────────────────────────────────

    async def emit(self, event: str, payload: Any = None) -> None:
        for handler in self.handlers(event):
            try:
                await self._invoke(handler, event, payload)
            except Exception as exc:  # noqa: BLE001 —— 派发路径不向调用方抛 handler 异常
                self._record(event, exc)

    async def waterfall(self, event: str, payload: Any = None) -> Any:
        current = payload
        for handler in self.handlers(event):
            try:
                nxt = await self._invoke(handler, event, current)
            except Exception as exc:  # noqa: BLE001
                self._record(event, exc)
                continue
            if nxt is not None:
                current = nxt
        return current

    async def parallel(self, event: str, payload: Any = None) -> list[Any]:
        handlers = self.handlers(event)
        if not handlers:
            return []

        async def _safe(handler: Handler) -> Any:
            try:
                return await self._invoke(handler, event, payload)
            except Exception as exc:  # noqa: BLE001
                self._record(event, exc)
                return None

        return list(await asyncio.gather(*(_safe(h) for h in handlers)))

    async def serial(self, event: str, payload: Any = None) -> list[Any]:
        results: list[Any] = []
        for handler in self.handlers(event):
            try:
                results.append(await self._invoke(handler, event, payload))
            except Exception as exc:  # noqa: BLE001
                self._record(event, exc)
                results.append(None)
        return results

    async def bail(self, event: str, payload: Any = None) -> Any:
        for handler in self.handlers(event):
            try:
                result = await self._invoke(handler, event, payload)
            except Exception as exc:  # noqa: BLE001
                self._record(event, exc)
                continue
            if result:
                return result
        return None
