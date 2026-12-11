from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from typing import Any

from shisi.application import persona_context
from speaker.capabilities import CapabilityModel
from speaker.thread_state import ThreadState
from speaker.types import DeliveryResult, UtteranceIntent

logger = logging.getLogger("speaker")
class Speaker:
    def __init__(self, components: dict[str, Any] | None = None):
        self._components: dict[str, Any] = dict(components or {})
    def _voice_available(self) -> bool:
        value = self._components.get("voice_available", False)
        try:
            return bool(value() if callable(value) else value)
        except Exception:  # noqa: BLE001
            return False
    def build_system_prompt(
        self, intent: UtteranceIntent, *, base: str = ""
    ) -> str:
        segments: list[str] = []
        character_id = str(intent.character_id or "").strip()
        if character_id:
            try:
                persona = persona_context.render_persona_hint(
                    character_id, user_key=str(intent.session_key or "")
                ) or ""
            except Exception as e:  # noqa: BLE001
                logger.warning("[speaker][step=persona] 加载失败 cid=%s: %s", character_id, e)
                persona = ""
            if persona.strip():
                segments.append(persona)
        try:
            capability = CapabilityModel.detect(
                voice_available=self._voice_available()
            ).prompt_block()
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][step=capability] 渲染失败: %s", e)
            capability = ""
        if capability.strip():
            segments.append(capability)
        try:
            topic = ThreadState(
                str(intent.session_key or ""), character_id
            ).text_block()
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][step=topic] 渲染失败: %s", e)
            topic = ""
        if topic.strip():
            segments.append(topic)
        if str(base or "").strip():
            segments.append(base)
        return "\n\n".join(segments)
    def express(
        self, intent: UtteranceIntent, text: str, *, max_segments: int | None = None
    ) -> list[str]:
        raw = str(text or "")
        if not raw.strip():
            return []
        limit = 1 if max_segments is None else max(1, int(max_segments))
        try:
            from utils.speaker_switches import speaker_reply_enabled
            from wechat_direct.wechat_connector import split_reply_for_wechat
            segments = split_reply_for_wechat(
                raw, max_segments=limit, hard_limit=speaker_reply_enabled()
            )
            cleaned = [str(seg) for seg in segments if str(seg).strip()]
            return cleaned or [raw]
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][step=express] 拆条失败，整段直发: %s", e)
            return [raw]
    def deliver(
        self,
        intent: UtteranceIntent,
        text: str,
        *,
        sender: Callable[[str], str | bool],
        context_token: str = "",
        max_segments: int | None = None,
    ) -> DeliveryResult:
        channel = str(intent.source or "")
        del context_token
        try:
            segments = self.express(intent, text, max_segments=max_segments)
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][step=express] 异常: %s", e)
            segments = [str(text or "")] if str(text or "").strip() else []
        if not segments:
            return DeliveryResult(
                accepted=False, channel=channel, reason="empty_text"
            )
        sent: list[str] = []
        accepted_parts: list[str] = []
        for segment in segments:
            try:
                accepted = sender(segment)
            except Exception as e:  # noqa: BLE001
                reason = (
                    f"channel_not_ready:{e}"
                    if type(e).__name__ == "ChannelNotReadyError"
                    else f"send_failed:{e}"
                )
                logger.warning("[speaker][step=send] 发送异常: %s", e)
                return DeliveryResult(
                    accepted=False,
                    accepted_text="\n".join(accepted_parts),
                    segments=tuple(sent),
                    channel=channel,
                    reason=reason,
                )
            if inspect.isawaitable(accepted):
                if inspect.iscoroutine(accepted):
                    accepted.close()
                return DeliveryResult(
                    accepted=False,
                    accepted_text="\n".join(accepted_parts),
                    segments=tuple(sent),
                    channel=channel,
                    reason="async_sender_unsupported",
                )
            accepted_text = (
                (segment if accepted else "")
                if isinstance(accepted, bool)
                else str(accepted or "").strip()
            )
            if not accepted_text:
                return DeliveryResult(
                    accepted=False,
                    accepted_text="\n".join(accepted_parts),
                    segments=tuple(sent),
                    channel=channel,
                    reason="sender_returned_empty",
                )
            if not isinstance(accepted, bool) and accepted_text != segment:
                accepted_parts.append(accepted_text)
                return DeliveryResult(
                    accepted=False,
                    accepted_text="\n".join(accepted_parts),
                    segments=tuple(sent),
                    channel=channel,
                    reason="partial_segment",
                )
            sent.append(segment)
            accepted_parts.append(accepted_text)
        return DeliveryResult(
            accepted=True,
            accepted_text="\n".join(accepted_parts),
            segments=tuple(sent),
            channel=channel,
        )
    def record(
        self, intent: UtteranceIntent, text: str, result: DeliveryResult
    ) -> None:
        if not getattr(result, "accepted", False) and not str(
            getattr(result, "accepted_text", "") or ""
        ).strip():
            return
        body = str(getattr(result, "accepted_text", "") or "").strip()
        if not body and getattr(result, "accepted", False):
            body = str(text or "").strip()
        if not body:
            return
        session_key = str(intent.session_key or "").strip()
        if not session_key:
            logger.warning("[speaker][step=history] 缺 session_key，跳过记账（防串会话）")
            return
        character_id = str(intent.character_id or "").strip()
        if not character_id:
            logger.warning("[speaker][step=history] 缺 character_id，跳过记账（防无角色历史）")
            return
        memory = self._components.get("memory")
        recorder = getattr(memory, "record_outbound_message", None)
        if callable(recorder):
            try:
                wrote = recorder(
                    message=body,
                    session_id=session_key,
                    character_id=character_id,
                    channel=str(intent.source or ""),
                )
                if wrote is False:
                    logger.warning("[speaker][step=history] record_outbound_message 返回 False")
            except Exception as e:  # noqa: BLE001
                logger.warning("[speaker][step=history] 回写失败: %s", e)
        try:
            from agent_core import events
            events.record_event(
                "agent_msg",
                session_key=session_key,
                character_id=character_id,
                source=f"speaker/{intent.source}",
                payload={
                    "phase": "speaker_delivered" if getattr(result, "accepted", False) else "speaker_partial",
                    "accepted": bool(getattr(result, "accepted", False)),
                    "text_len": len(body),
                    "character_id": character_id,
                    "channel": str(intent.source or ""),
                    "turn_id": "",
                },
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[speaker][step=ledger] 事件写入失败: %s", e)
