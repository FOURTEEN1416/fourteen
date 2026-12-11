from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("runtime_assembly")
def make_ws_sender(
    ws_getter: Callable[[], Any],
    loop_getter: Callable[[], Any] | None = None,
) -> Callable[[str, str], Any]:
    async def _send(session_key: str, text: str) -> bool:
        from proactive.reminder_delivery import ChannelNotReadyError
        ws_server = ws_getter()
        if ws_server is None:
            raise ChannelNotReadyError("websocket 服务未启动（无 ws 实例）")
        coro = ws_server.send_proactive_to_session(session_key, text)
        loop = loop_getter() if loop_getter is not None else None
        try:
            if isinstance(loop, asyncio.AbstractEventLoop) and not loop.is_closed():
                if loop is not asyncio.get_running_loop():
                    delivered = await asyncio.wrap_future(
                        asyncio.run_coroutine_threadsafe(coro, loop)
                    )
                else:
                    delivered = await coro
            else:
                delivered = await coro
        except Exception as e:  # noqa: BLE001
            logger.warning("websocket 定向投递异常 session=%s: %s", session_key, e)
            return False
        return int(delivered or 0) > 0
    return _send
def install_reminder_delivery(
    scheduler: Any,
    *,
    orchestrator: Any,
    user_mgr: Any = None,
    wechat_sender: Callable[[int, str, str], bool] | None = None,
    ws_sender: Callable[[str, str], bool] | None = None,
    plane: Any = None,
) -> bool:
    from proactive.reminder_delivery import ReminderDeliveryTask
    memory = (getattr(orchestrator, "components", None) or {}).get("memory")
    sm = getattr(memory, "structured_memory", None)
    if sm is None:
        logger.error("提醒投递未装配：structured_memory 不可用（提醒将永不到点）")
        return False
    register = getattr(scheduler, "register_reminder_task", None)
    if not callable(register):
        logger.error("提醒投递未装配：scheduler 无 register_reminder_task")
        return False
    def _character_id_resolver(session_key: str) -> str:
        from utils import character_resolver
        return character_resolver.resolve_character_id(session_key, user_mgr)
    async def _llm_resolver(session_key: str) -> Any:
        from api.byok import session_llm
        return await session_llm(session_key, orchestrator)
    register(ReminderDeliveryTask(
        sm,
        llm=(getattr(orchestrator, "components", None) or {}).get("llm"),
        wechat_sender=wechat_sender,
        ws_sender=ws_sender,
        memory=memory,
        character_id_resolver=_character_id_resolver,
        llm_resolver=_llm_resolver,
        plane=plane,
    ))
    logger.info(
        "提醒到期投递任务已装配（每分钟轮询，豁免静默时段；投递通道=%s）",
        "控制面 outbox" if plane is not None else "本机直发",
    )
    return True
def install_llm_decision(scheduler: Any, orchestrator: Any) -> bool:
    llm = (getattr(orchestrator, "components", None) or {}).get("llm")
    if llm is None:
        logger.warning("主动消息 LLM 决策未注入：orchestrator 无 llm 组件")
        return False
    setter = getattr(scheduler, "set_llm_provider", None)
    if not callable(setter):
        logger.warning("主动消息 LLM 决策未注入：scheduler 不支持 set_llm_provider")
        return False
    setter(llm)
    logger.info("主动消息 LLM 决策已注入调度器")
    return True
