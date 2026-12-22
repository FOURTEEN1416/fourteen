"""核心插件：编排阶段观测（typed events 订阅 + 事件记录，不改主链逻辑）。

订阅编排器生命周期事件（turn_start / turn_end / tool_call），在内存环形缓冲记录；
handler 经 ``ctx.effect`` 登记，插件卸载 / 热替换时自动退订回滚。
本插件不直接改写编排器主流程，只做事件观测与契约产出。
"""

from __future__ import annotations

import logging
from collections import deque
from typing import Any

from plugin_kernel.context import Context

logger = logging.getLogger("plugin_kernel.plugins.core_observer")

MANIFEST: dict[str, Any] = {
    "id": "core_observer",
    "name": "编排观测",
    "version": "1.0.0",
    "description": "订阅编排阶段 typed events，记录事件流供后续链路 / UI 消费",
    "kind": "core",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}

_EVENTS = (
    "orchestrator:turn_start",
    "orchestrator:turn_end",
    "orchestrator:tool_call",
)


def setup(ctx: Context) -> None:
    bus = ctx.get("bus")
    if bus is None:
        raise RuntimeError("event bus 未注入根上下文")
    recorder: deque[dict[str, Any]] = deque(maxlen=200)
    handlers: list[tuple[str, Any]] = []

    for event in _EVENTS:
        def _handler(ev: str, payload: Any, ev_name: str = event) -> None:
            recorder.append({"event": ev_name, "payload": payload})

        bus.on(event, _handler)
        handlers.append((event, _handler))

    def _unsubscribe() -> None:
        for event, handler in handlers:
            bus.off(event, handler)

    ctx.effect(_unsubscribe)
    ctx.provide("observer_recorder", recorder)


def dispose(ctx: Context) -> None:
    ctx.retract("observer_recorder")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    recorder = ctx.get("observer_recorder")
    if recorder is None:
        return {"ok": False, "error": "observer_unavailable", "data": None}
    if action == "events":
        return {"ok": True, "data": {"events": list(recorder)}, "error": ""}
    if action == "record":
        bus = ctx.get("bus")
        if bus is not None:
            import asyncio

            asyncio.ensure_future(bus.emit("orchestrator:turn_end", params))
        return {"ok": True, "data": {"recorded": True}, "error": ""}
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
