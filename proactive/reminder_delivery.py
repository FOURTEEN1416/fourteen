from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any

from proactive.ase_engine import sanitize_message
from utils import character_resolver
from utils import session_key as session_key_mod
from utils.local_time import now_local
from utils.reply_mode import read_reply_mode

logger = logging.getLogger("reminder_delivery")
_INTENT_GC_INTERVAL_SECONDS = 300.0
PLANE_RECEIPT_TIMEOUT = 30.0
def _now_local_text() -> str:
    return now_local().strftime("%Y-%m-%d %H:%M:%S")
def _remainder_after_prefix(text: str, delivered: str) -> str:
    raw = str(text or "")
    prefix = str(delivered or "").strip()
    if not raw.strip() or not prefix:
        return ""
    if raw.startswith(prefix):
        return raw[len(prefix):].strip()
    idx = raw.find(prefix)
    if idx >= 0:
        return raw[idx + len(prefix):].strip()
    return ""
class ChannelNotReadyError(Exception):
    pass
class ReminderDeliveryTask:
    _plane: Any | None = None
    def __init__(
        self,
        structured_memory: Any,
        llm: Any = None,
        wechat_sender: Callable[[int, str, str], bool] | None = None,
        ws_sender: Callable[[str, str], bool] | None = None,
        memory: Any | None = None,
        character_id_resolver: Callable[[str], str] | None = None,
        llm_resolver: Callable | None = None,
        plane: Any | None = None,
    ):
        self._sm = structured_memory
        self._llm = llm
        self._llm_resolver = llm_resolver
        self._wechat_sender = wechat_sender
        self._ws_sender = ws_sender
        self._memory = memory
        self._character_id_resolver = character_id_resolver
        self._plane = plane
        self._last_intent_gc = time.monotonic() - _INTENT_GC_INTERVAL_SECONDS
    def __call__(self) -> None:
        from utils.async_utils import run_on_shared_loop
        run_on_shared_loop(self._run_once())
    async def _run_once(self) -> None:
        try:
            due = await asyncio.to_thread(self._sm.get_due_reminders)
        except Exception:  # noqa: BLE001
            logger.exception("轮询到期提醒失败")
            return
        for reminder in due:
            try:
                await self._deliver(reminder)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "提醒投递异常 id=%s session=%s", reminder.get("id"),
                    reminder.get("session_key"),
                )
                await asyncio.to_thread(
                    self._sm.mark_reminder_result, reminder.get("id"), False,
                )
        await self._maybe_gc_intents()
    async def _deliver(self, reminder: dict[str, Any]) -> None:
        session_key = str(reminder.get("session_key") or "").strip()
        if session_key:
            from api.consent import outbound_allowed_for_session
            if not await outbound_allowed_for_session(session_key):
                logger.info(
                    "[reminder] 账号未同意协议，停发提醒 id=%s session=%s",
                    reminder.get("id"), session_key,
                )
                return
        character_id = self._resolve_character_id(session_key)
        text = await self._compose_text(reminder, character_id=character_id)
        if not str(text or "").strip():
            logger.warning(
                "[reminder] 文案终审为空，本轮不投递 id=%s session=%s",
                reminder.get("id"), session_key,
            )
            await asyncio.to_thread(
                self._sm.mark_reminder_result, reminder.get("id"), False,
            )
            return
        try:
            if self._plane is not None:
                delivered, delivered_text, _complete = await self._send_via_plane(
                    session_key, text, character_id,
                )
            else:
                delivered = await self._send_to_session(session_key, text)
                delivered_text = text if delivered else ""
        except ChannelNotReadyError as e:
            logger.warning(
                "[reminder] 通道未就绪，本轮不投递也不计失败 id=%s session=%s: %s",
                reminder.get("id"), session_key, e,
            )
            return
        recorded_text = ""
        if delivered:
            recorded_text = str(delivered_text or text)
        elif delivered_text:
            recorded_text = str(delivered_text)
        remainder = _remainder_after_prefix(text, recorded_text)
        partial = bool(remainder)
        if recorded_text.strip():
            recorder = getattr(self._memory, "record_outbound_message", None)
            if recorder is not None and session_key:
                try:
                    await asyncio.to_thread(
                        recorder,
                        message=recorded_text,
                        session_id=session_key,
                        character_id=character_id,
                        channel="reminder",
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("[reminder] 回写历史失败 session=%s: %s", session_key, e)
            if session_key:
                try:
                    from speaker import DeliveryResult, Speaker, UtteranceIntent
                    speaker = Speaker()
                    await asyncio.to_thread(
                        speaker.record,
                        UtteranceIntent("reminder", session_key, character_id),
                        recorded_text,
                        DeliveryResult(
                            accepted=True,
                            accepted_text=recorded_text,
                            segments=(recorded_text,),
                            channel="reminder",
                        ),
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        "[reminder] 影子账本写入失败 session=%s: %s", session_key, e,
                    )
        if partial:
            await self._schedule_remainder(reminder, session_key, remainder)
            logger.warning(
                "[reminder] 部分受理 id=%s session=%s 已记前缀=%d字 尾段续投=%d字",
                reminder.get("id"), session_key, len(recorded_text), len(remainder),
            )
            await asyncio.to_thread(self._sm.mark_reminder_result, reminder.get("id"), True)
            return
        if delivered:
            logger.info(
                "[reminder] 已投递 id=%s session=%s content=%.40s",
                reminder.get("id"), session_key, reminder.get("content", ""),
            )
        else:
            logger.warning(
                "[reminder] 投递失败 id=%s session=%s（fail_count 累计，3 次判死）",
                reminder.get("id"), session_key,
            )
        await asyncio.to_thread(self._sm.mark_reminder_result, reminder.get("id"), delivered)
    async def _send_to_session(self, session_key: str, text: str) -> bool:
        sk = str(session_key or "").strip()
        if not sk:
            return False
        if session_key_mod.is_wechat_key(sk):
            parsed = session_key_mod.parse(sk)
            if parsed.owner is None or not parsed.peer:
                logger.warning("[reminder] 微信会话键无法解析为 owner:peer: %s", sk)
                return False
            if not self._wechat_sender:
                logger.warning("[reminder] 微信投递通道未注入，session=%s", sk)
                return False
            try:
                return bool(await asyncio.to_thread(
                    self._wechat_sender, parsed.owner, parsed.peer, text,
                ))
            except ChannelNotReadyError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning("[reminder] 微信投递异常 session=%s: %s", sk, e)
                return False
        if self._ws_sender:
            try:
                result = self._ws_sender(session_key, text)
                if inspect.isawaitable(result):
                    result = await result
                return bool(result)
            except ChannelNotReadyError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning("websocket 定向投递异常 session=%s: %s", session_key, e)
                return False
        return False
    async def _send_via_plane(
        self, sk: str, text: str, character_id: str = "",
        receipt_timeout: float = PLANE_RECEIPT_TIMEOUT,
    ) -> tuple[bool, str, bool]:
        rp = self._plane
        parsed = session_key_mod.parse(sk)
        is_wechat = session_key_mod.is_wechat_key(sk)
        if is_wechat and (parsed.owner is None or not parsed.peer):
            logger.warning("[reminder] 微信会话键无法解析为 owner:peer: %s", sk)
            return False, "", False
        channel = "wechat" if is_wechat else "websocket"
        try:
            cid = await asyncio.to_thread(
                rp.enqueue_send,
                kind="reminder", channel=channel, session_key=sk,
                owner_id=parsed.owner, peer=parsed.peer if is_wechat else "",
                character_id=character_id, message=text,
            )
            row = await asyncio.to_thread(rp.wait_for_receipt, cid, receipt_timeout)
        except Exception as e:  # noqa: BLE001
            logger.warning("[reminder] 控制面投递异常 session=%s: %s", sk, e)
            return False, "", False
        def _parse(row: dict[str, Any] | None) -> tuple[str, str, str]:
            return (
                str((row or {}).get("status") or ""),
                str((row or {}).get("fail_reason") or ""),
                str((row or {}).get("accepted_text") or ""),
            )
        def _accepted(row: dict[str, Any] | None) -> tuple[bool, str, bool]:
            _status, _reason, accepted = _parse(row)
            body = accepted or text
            complete = not accepted or accepted.strip() == str(text).strip()
            return True, body, complete
        status, reason, accepted_text = _parse(row)
        if status == "accepted":
            return _accepted(row)
        if status == "failed":
            logger.warning(
                "[reminder] 宿主回执投递失败 session=%s reason=%s", sk, reason,
            )
            return False, accepted_text, False
        if status == "claimed":
            try:
                row = await asyncio.to_thread(
                    rp.wait_for_receipt, cid, receipt_timeout,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("[reminder] 晚到回执等待异常 session=%s: %s", sk, e)
                row = None
            status, reason, accepted_text = _parse(row)
            if status == "accepted":
                return _accepted(row)
            if status == "failed":
                logger.warning(
                    "[reminder] 宿主晚到回执投递失败 session=%s reason=%s", sk, reason,
                )
                return False, accepted_text, False
        logger.warning(
            "[reminder] %ss 内未获受理回执，按**未送达**处理 session=%s",
            receipt_timeout, sk,
        )
        return False, accepted_text, False
    async def _schedule_remainder(
        self, reminder: dict[str, Any], session_key: str, remainder: str,
    ) -> None:
        tail = str(remainder or "").strip()
        add = getattr(self._sm, "add_reminder", None)
        if not tail or add is None or not session_key:
            return
        try:
            await asyncio.to_thread(
                add,
                tail,
                _now_local_text(),
                session_key,
                reminder.get("user_id"),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[reminder] 尾段续投入队失败 session=%s: %s", session_key, e,
            )
    def _resolve_character_id(self, session_key: str) -> str:
        if self._character_id_resolver is not None:
            return str(self._character_id_resolver(session_key) or "").strip()
        try:
            from api.deps import deps
            gf = getattr(deps, "gf", None)
        except Exception:  # noqa: BLE001
            gf = None
        return character_resolver.resolve_character_id(session_key, gf)
    async def _compose_text(self, reminder: dict[str, Any], *, character_id: str) -> str:
        content = str(reminder.get("content") or "").strip()
        fallback = f"你设定的提醒时间到了：「{content}」。" if content else "你设定的提醒时间到了。"
        session_key = str(reminder.get("session_key") or "")
        resolved_name = character_resolver.display_name(character_id) if character_id else ""
        llm = self._llm
        if self._llm_resolver is not None:
            try:
                llm = await self._llm_resolver(session_key)
            except Exception:
                logger.warning("提醒模型凭证不可用，使用无模型引用文案")
                return self._guard_fallback(
                    fallback,
                    session_key=session_key,
                    character_id=character_id,
                    resolved_name=resolved_name,
                )
        if llm is None:
            return self._guard_fallback(
                fallback,
                session_key=session_key,
                character_id=character_id,
                resolved_name=resolved_name,
            )
        who = f"（你是{resolved_name}）" if resolved_name else ""
        generic_system_prompt = (
            f"你是用户的亲密AI伴侣角色{who}，正在微信上主动发消息提醒用户。"
            "输出口语化的一句话（不超过40字）。"
        )
        system_prompt = generic_system_prompt
        try:
            from utils.speaker_switches import speaker_reminder_enabled
            if speaker_reminder_enabled():
                from speaker import Speaker, UtteranceIntent
                system_prompt = Speaker().build_system_prompt(
                    UtteranceIntent("reminder", session_key, character_id),
                    base=generic_system_prompt,
                )
        except Exception as e:  # noqa: BLE001
            logger.debug("[reminder] Speaker 提示词构造失败，使用通用提示词: %s", e)
            system_prompt = generic_system_prompt
        try:
            reply = await asyncio.wait_for(
                llm.chat(
                    query=(
                        f"设定的提醒到时间了。请用一句符合你口吻的中文提醒用户：{content}。"
                        "只输出这一句话本身，不要解释、不要动作神态、不要换行。"
                    ),
                    system_prompt=system_prompt,
                    temperature=0.7,
                    max_tokens=120,
                ),
                timeout=8.0,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[reminder] 文案生成失败，引用用户任务兜底: %s", e)
            return self._guard_fallback(
                fallback,
                session_key=session_key,
                character_id=character_id,
                resolved_name=resolved_name,
            )
        cleaned = sanitize_message(str(reply or "").strip())
        from utils.prompt_sanitize import (
            GUARD_CATEGORY_REMINDER,
            terminal_reply_guard,
        )
        guarded = terminal_reply_guard(
            cleaned,
            user_msg="",
            character_name=str(resolved_name or ""),
            session_key=session_key,
            character_id=str(character_id or ""),
            reply_mode=read_reply_mode(
                session_key or None,
                str(character_id or "") or None,
            ),
            recent_assistant_messages=self._recent_assistant_texts(
                session_key, str(character_id or ""),
            ),
            guard_category=GUARD_CATEGORY_REMINDER,
        )
        return guarded or self._guard_fallback(
            fallback,
            session_key=session_key,
            character_id=character_id,
            resolved_name=resolved_name,
        )
    def _guard_fallback(
        self,
        fallback: str,
        *,
        session_key: str,
        character_id: str,
        resolved_name: str,
    ) -> str:
        try:
            from utils.prompt_sanitize import GUARD_CATEGORY_REMINDER, terminal_reply_guard
            guarded = terminal_reply_guard(
                fallback,
                user_msg="",
                character_name=str(resolved_name or ""),
                session_key=str(session_key or ""),
                character_id=str(character_id or ""),
                reply_mode=read_reply_mode(
                    str(session_key or "") or None,
                    str(character_id or "") or None,
                ),
                recent_assistant_messages=self._recent_assistant_texts(
                    str(session_key or ""), str(character_id or ""),
                ),
                guard_category=GUARD_CATEGORY_REMINDER,
            )
            if not guarded:
                logger.warning("[reminder] 兜底文案被终审剥空，不发送")
            return guarded
        except Exception as e:  # noqa: BLE001
            logger.warning("[reminder] 兜底文案终审异常，不发送: %s", e)
            return ""
    def _recent_assistant_texts(
        self, session_key: str, character_id: str = "",
    ) -> list[str] | None:
        key = str(session_key or "").strip()
        if not key:
            return None
        try:
            getter = getattr(self._memory, "get_chat_context", None)
            if getter is None:
                return None
            rows, _summary = getter(
                session_id=key,
                keep_recent=10,
                character_id=str(character_id or ""),
                summarize=False,
            )
            from utils.outbound_quality import extract_recent_assistant_messages
            texts = extract_recent_assistant_messages(rows)
            return texts or None
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "[reminder] 终审守卫历史读取失败（fail-open）session=%s: %s",
                key, exc,
            )
            return None
    async def _maybe_gc_intents(self) -> None:
        now = time.monotonic()
        if now - self._last_intent_gc < _INTENT_GC_INTERVAL_SECONDS:
            return
        self._last_intent_gc = now
        try:
            expired = await asyncio.to_thread(self._sm.expire_stale_intents)
            if expired:
                logger.info("[reminder] 过期澄清任务清理: %s 条", expired)
        except Exception:  # noqa: BLE001
            logger.debug("澄清任务过期清理失败", exc_info=True)
