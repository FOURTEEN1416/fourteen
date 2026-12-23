from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from utils.llm_bridge import current_llm, request_scoped_llm

logger = logging.getLogger("orchestrator.optimized")
_TRANSPORT_CHUNK_CHARS = 8


def _llm_accepts_attachments(llm: Any) -> bool:
    """判断网关的 chat_stream 是否声明了 attachments（或 **kwargs）。

    不支持的网关上，流式链会退化为已验证的非流式 `process_message` 路径，
    附件仍真实到达 LLM 调用（见 process_message 的 attachments 透传）。
    """
    if llm is None:
        return False
    chat_stream = getattr(llm, "chat_stream", None)
    if chat_stream is None:
        return False
    try:
        params = inspect.signature(chat_stream).parameters
    except (TypeError, ValueError):
        return False
    return "attachments" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


class _StreamPipelineMixin:
    _initialized: bool
    components: dict[str, Any]
    if TYPE_CHECKING:  # pragma: no cover
        def process_message(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_session_lock(self, session_id: str) -> Any: ...
        def _await_session_free(self, session_id: str, timeout: Any = ...) -> Any: ...
        def _prepare_context(self, *args: Any, **kwargs: Any) -> Any: ...
        def _after_process(self, *args: Any, **kwargs: Any) -> Any: ...
        def _finalize_reply(self, *args: Any, **kwargs: Any) -> str: ...
        async def _regenerate_action_only_reply(self, *args: Any, **kwargs: Any) -> str: ...
    _background_tasks: set[Any]
    async def _async_consistency_check(
        self,
        reply: str,
        character_id: str,
        emotion_state: Any,
        session_id: str,
        chat_round: int = 0,
    ) -> None:
        try:
            character_card = None
            persona_service = self.components.get("persona")
            card_loader = getattr(persona_service, "_load_character_card", None)
            from my_character.persona_engine import is_external_character_id
            if is_external_character_id(character_id) and callable(card_loader):
                character_card = card_loader(character_id)
            from my_character.consistency_checker import detect_hard_violation
            char_name = ""
            if isinstance(character_card, dict):
                char_name = str(character_card.get("name") or "")
            hard = detect_hard_violation(reply, char_name)
            if hard:
                logger.warning(
                    "硬违规(流式已推送不改写): type=%s session=%s char=%s reply=%r",
                    hard, session_id, character_id, (reply or "")[:80],
                )
            result = None
            if character_card:
                from my_character.consistency_checker import (
                    ConsistencyContext,
                    checker_for_card,
                    couple_style_for,
                )
                affinity = getattr(emotion_state, "affinity", 0) if emotion_state else 0
                result = checker_for_card(character_card).check(
                    reply,
                    ConsistencyContext(
                        emotion_state=emotion_state,
                        coupled_style=couple_style_for(
                            emotion_state,
                            getattr(persona_service, "style_coupler", None),
                        ),
                        chat_round=chat_round,
                        affinity=int(affinity or 0),
                    ),
                )
            elif persona_service and hasattr(persona_service, "check_consistency"):
                result = persona_service.check_consistency(reply, emotion_state, chat_round)
            if result is None:
                return
            if not result.overall_passed:
                persona_dim = result.dimensions.get("persona")
                hard_persona = persona_dim is not None and not persona_dim.passed
                if result.overall_score < 0.4 or hard_persona:
                    logger.warning(
                        "一致性严重违规(后台检测): score=%.2f session=%s char=%s",
                        result.overall_score, session_id, character_id,
                    )
                else:
                    logger.info(
                        "一致性轻度违规(后台检测): score=%.2f, 放行",
                        result.overall_score,
                    )
        except Exception as exc:  # noqa: BLE001
            logger.warning("后台一致性检查异常（不影响回复）: %s", exc)
    def _build_guard_context(
        self,
        session_id: str,
        character_id: str,
        user_msg: str = "",
        reply_mode: str | None = None,
        recent_assistant_messages: list[str] | None = None,
    ) -> dict[str, Any]:
        from utils.address_terms import LEGAL_FALLBACK, resolve_address
        from utils.reply_mode import read_reply_mode
        character_name = ""
        try:
            from utils.character_resolver import display_name
            character_name = str(display_name(str(character_id or "")) or "")
        except Exception as exc:  # noqa: BLE001
            logger.debug("流式守卫角色名解析失败（忽略）: %s", exc)
        legal = LEGAL_FALLBACK
        forbidden: frozenset[str] = frozenset()
        try:
            legal, forbidden = resolve_address(str(session_id or ""), str(character_id or ""))
        except Exception as exc:  # noqa: BLE001
            logger.debug("流式守卫称呼解析失败（忽略）: %s", exc)
        return {
            "character_name": character_name,
            "reply_mode": (
                reply_mode
                if reply_mode in ("immersive", "novel")
                else read_reply_mode(session_id or None, character_id or None)
            ),
            "legal": legal,
            "forbidden": forbidden,
            "user_msg": user_msg,
            "recent_assistant_messages": list(recent_assistant_messages or []),
        }
    @request_scoped_llm
    async def process_message_stream(
        self,
        user_msg: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        emotion_engine: Any | None = None,
        user_llm_config: dict | None = None,
        user_id: int | None = None,
        attachments: list | None = None,
        voice_mode: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        stream_start = time.perf_counter()
        voice_mode = bool(voice_mode) or message_type == "voice"
        if not self._initialized:
            reply = "系统初始化中, 请稍候..."
            yield {"type": "token", "content": reply}
            yield {"type": "done", "reply": reply, "emotion": None, "process_time": 0.0}
            return
        request_llm = current_llm(self.components.get("llm"))
        use_true_stream = request_llm is not None and hasattr(request_llm, "chat_stream")
        # 附件在流式链不被支持的网关（如 LLMGatewayV2.chat_stream 未声明 attachments）上，
        # 退化为已验证的非流式 process_message 路径；附件必须真实到达 LLM 调用。
        if attachments and not _llm_accepts_attachments(request_llm):
            result = await self.process_message(
                user_msg,
                session_id=session_id,
                message_type=message_type,
                character_id=character_id,
                emotion_engine=emotion_engine,
                user_llm_config=user_llm_config,
                user_id=user_id,
                attachments=attachments,
                voice_mode=voice_mode,
            )
            reply = str(result.get("reply") or "")
            if reply:
                yield {"type": "token", "content": reply}
            done_event: dict[str, Any] = {
                "type": "done",
                "reply": reply,
                "emotion": result.get("emotion"),
                "process_time": round(time.perf_counter() - stream_start, 3),
            }
            if result.get("files"):
                done_event["files"] = result["files"]
            yield done_event
            return
        accepted_end = 0
        reply = ""
        try:
            user_msg_clean, _ = self.components["pii"].anonymize(user_msg)
            is_injection, _, _ = self.components["injection"].detect(user_msg_clean)
            if is_injection:
                user_msg_clean = self.components["injection"].sanitize(user_msg_clean)
            if not await self._await_session_free(session_id):
                reply = "等下，我还没回完上一条"
                yield {"type": "token", "content": reply}
                yield {
                    "type": "done",
                    "reply": reply,
                    "emotion": None,
                    "process_time": round(time.perf_counter() - stream_start, 3),
                }
                return
            lock = self._get_session_lock(session_id)
            async with lock:
                pre_turn_id = uuid.uuid4().hex[:12]
                from orchestrator.optimized_orchestrator import (
                    MAIN_CHAIN_LLM_TIMEOUT_SECONDS,
                    TOTAL_TURN_LLM_BUDGET,
                    remaining_turn_llm_budget,
                )
                llm_deadline = time.monotonic() + TOTAL_TURN_LLM_BUDGET
                ctx: dict[str, Any] = {}
                emotion_state = None
                async def _emit(text: str) -> AsyncIterator[dict[str, Any]]:
                    nonlocal reply, accepted_end, emitted_chars
                    if not text:
                        return
                    reply += text
                    for start in range(0, len(text), _TRANSPORT_CHUNK_CHARS):
                        piece = text[start:start + _TRANSPORT_CHUNK_CHARS]
                        end = emitted_chars + start + len(piece)
                        def acknowledge(end=end):
                            nonlocal accepted_end
                            accepted_end = max(accepted_end, end)
                        yield {"type": "token", "content": piece, "_ack": acknowledge}
                        acknowledge()
                    emitted_chars += len(text)
                emitted_chars = 0
                try:
                    ctx = await self._prepare_context(
                        user_msg_clean,
                        session_id,
                        character_id,
                        emotion_engine=emotion_engine,
                        user_id=user_id,
                        turn_id=pre_turn_id,
                        llm_deadline=llm_deadline,
                        voice_mode=voice_mode,
                    )
                    emotion_state = ctx["emotion_state"]
                    system_prompt = ctx["system_prompt"]
                    # 与非流式同一重任务 hook：DSH 不可达时返回 None，回落云端主链。
                    heavy_block = await self._maybe_heavy_route_block(session_id, user_msg_clean)
                    if heavy_block:
                        system_prompt = (
                            f"{system_prompt}\n\n# 端侧重任务执行结果（端侧 DSH 引擎真实返回，"
                            f"请据此回复用户）\n{heavy_block}"
                        )
                    chat_history = ctx["chat_history"]
                    chat_round = int(ctx.get("chat_round") or 0)
                    from utils.stream_guard import IncrementalReplyGuard, read_stream_mode
                    config_manager = (self.components or {}).get("config")
                    stream_mode = read_stream_mode(config_manager)
                    true_stream = use_true_stream and stream_mode != "buffered"
                    turn_reply_mode = ctx.get("reply_mode")
                    guard_ctx = self._build_guard_context(
                        session_id, character_id, user_msg_clean,
                        reply_mode=turn_reply_mode,
                        recent_assistant_messages=ctx.get("recent_assistant_messages"),
                    )
                    direct_reply = str(ctx.get("direct_reply") or "")
                    full_reply = direct_reply
                    guard: Any = None
                    truncated = False
                    generation_interrupted = False
                    pending_confirm: dict[str, Any] | None = None
                    if not full_reply:
                        # 聊天内多步工具循环（与非流式同一条链）：先跑工具、回灌人格，
                        # 极轻事件经 SSE 透传；敏感工具挂起（pending_confirm）时跳过上游
                        # token 生成与空回复兜底，等确认回传后续写；其余未出最终回复再走上游生成。
                        agent_reply = ""
                        try:
                            agent_reply, _agent_ran, agent_events = await self._run_agent_turn(
                                request_llm,
                                query=user_msg_clean,
                                system_prompt=system_prompt,
                                history=chat_history,
                                attachments=attachments,
                                affinity_level=int(ctx.get("affinity_level") or 0),
                                session_key=session_id,
                                user_id=user_id,
                                turn_id=pre_turn_id,
                                character_id=str(character_id or ""),
                                llm_deadline=llm_deadline,
                                voice_decision=ctx.get("voice_decision"),
                                temperature=0.85,
                                max_tokens=2048,
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("[agent] 流式主链工具循环失败: %s", exc)
                            agent_reply = ""
                            agent_events = []
                        for ev in agent_events:
                            yield {"type": ev.get("type") or "tool_status", **ev}
                        for ev in agent_events:
                            if isinstance(ev, dict) and ev.get("type") == "tool_confirm":
                                pending_confirm = {
                                    "id": ev.get("id"),
                                    "label": ev.get("label"),
                                    "detail": ev.get("detail"),
                                    "tool": ev.get("tool"),
                                    "expires_in": ev.get("expires_in"),
                                }
                                break
                        if agent_reply:
                            full_reply = agent_reply
                    if not full_reply and pending_confirm is None:
                        generation_args = dict(
                            query=user_msg_clean, system_prompt=system_prompt,
                            history=chat_history, temperature=0.85, max_tokens=2048,
                        )
                        if attachments:
                            generation_args["attachments"] = attachments
                        upstream = None
                        main_hop_budget = min(
                            MAIN_CHAIN_LLM_TIMEOUT_SECONDS,
                            remaining_turn_llm_budget(llm_deadline),
                        )
                        try:
                            if true_stream:
                                guard = IncrementalReplyGuard(**guard_ctx)
                                llm_budget_left = float(main_hop_budget)
                                upstream = request_llm.chat_stream(**generation_args)
                                streamer = upstream.__aiter__()
                                while True:
                                    if llm_budget_left <= 0:
                                        raise TimeoutError("流式生成超出轮次预算")
                                    wait_start = time.monotonic()
                                    async with asyncio.timeout(llm_budget_left):
                                        try:
                                            token = await streamer.__anext__()
                                        except StopAsyncIteration:
                                            break
                                    llm_budget_left -= time.monotonic() - wait_start
                                    if not token:
                                        continue
                                    for piece in guard.feed(token):
                                        async for event in _emit(piece):
                                            yield event
                                    if guard.stop_requested:
                                        truncated = True
                                        break
                            elif use_true_stream:
                                async with asyncio.timeout(main_hop_budget):
                                    upstream = request_llm.chat_stream(**generation_args)
                                    async for token in upstream:
                                        if token:
                                            full_reply += token
                            else:
                                async with asyncio.timeout(main_hop_budget):
                                    full_reply = str(
                                        await request_llm.chat(**generation_args) or ""
                                    )
                        except Exception as exc:
                            logger.warning("上游生成中断: %s", exc)
                            generation_interrupted = True
                            if not full_reply and (guard is None or not guard.has_received()):
                                error_reply = "（生成回复时出现异常, 请稍后重试）"
                                yield {"type": "token", "content": error_reply}
                                yield {"type": "done", "reply": error_reply, "emotion": None,
                                       "process_time": round(time.perf_counter() - stream_start, 3)}
                                return
                        finally:
                            if upstream is not None:
                                await upstream.aclose()
                    remainder = guard.finish() if guard is not None else full_reply
                    if (
                        guard is not None
                        and not reply
                    ):
                        from utils.outbound_quality import is_action_only_reply
                        if is_action_only_reply(guard.raw_text, turn_reply_mode):
                            remainder = await self._regenerate_action_only_reply(
                                guard.raw_text,
                                request_llm=request_llm,
                                system_prompt=system_prompt,
                                history=chat_history,
                                user_msg=user_msg_clean,
                                reply_mode=turn_reply_mode,
                                session_id=session_id,
                            )
                    if guard is not None and not generation_interrupted and remainder:
                        from utils.prompt_sanitize import SENTENCE_TERMINATORS
                        if remainder[-1] not in SENTENCE_TERMINATORS:
                            logger.info(
                                "stream_tail_without_terminator session=%s chars=%d",
                                session_id, len(remainder),
                            )
                    should_finalize = (
                        guard is None
                        or bool(remainder)
                        or not reply
                    )
                    final_text = (
                        self._finalize_reply(
                            remainder,
                            character_id,
                            user_msg=user_msg_clean,
                            session_id=session_id,
                            last_turn_age_seconds=ctx.get("last_turn_age_seconds"),
                            reply_mode=turn_reply_mode,
                            recent_assistant_messages=ctx.get("recent_assistant_messages"),
                        )
                        if should_finalize
                        else ""
                    )
                    if final_text:
                        async for event in _emit(final_text):
                            yield event
                    if guard is not None and not reply:
                        from utils.fallback_lines import get_fallback_line
                        fallback = get_fallback_line(
                            character_id, "empty_reply",
                            turn_reply_mode or ctx.get("reply_mode"),
                        )
                        async for event in _emit(fallback):
                            yield event
                    if truncated:
                        logger.info(
                            "stream_truncated_by_guard session=%s emitted=%d",
                            session_id, len(reply),
                        )
                    if generation_interrupted and reply:
                        logger.warning(
                            "stream_truncated_degraded session=%s chars=%d",
                            session_id, len(reply),
                        )
                    bg_task = asyncio.create_task(
                        self._async_consistency_check(
                            reply=reply, character_id=character_id,
                            emotion_state=emotion_state, session_id=session_id,
                            chat_round=chat_round,
                        )
                    )
                    self._background_tasks.add(bg_task)
                    bg_task.add_done_callback(self._background_tasks.discard)
                finally:
                    if ctx:
                        finish = asyncio.create_task(asyncio.to_thread(
                            self._after_process, user_msg_clean, reply[:accepted_end],
                            emotion_state, session_id, character_id,
                            turn_id=str(ctx.get("ax_turn_id") or ""),
                            reply_id=str(ctx.get("ax_reply_id") or ""),
                            memory_fact_sources=ctx.get("memory_fact_sources"),
                            knowledge_snippets=ctx.get("knowledge_snippets"),
                            user_id=user_id,
                        ))
                        try:
                            await asyncio.shield(finish)
                        except asyncio.CancelledError:
                            await finish
                            raise
                    elif user_msg_clean:
                        memory = self.components.get("memory")
                        writer = (
                            getattr(memory, "write_chat_history_sync", None)
                            if memory is not None else None
                        )
                        if writer is not None:
                            try:
                                writer(
                                    user_msg=user_msg_clean,
                                    reply=reply[:accepted_end],
                                    session_id=session_id,
                                    character_id=str(character_id or ""),
                                    turn_id=pre_turn_id,
                                )
                            except Exception as e:  # noqa: BLE001
                                logger.warning(
                                    "准备阶段收尾轻写失败 session=%s: %s", session_id, e,
                                )
                process_time = round(time.perf_counter() - stream_start, 3)
                done_event: dict[str, Any] = {
                    "type": "done",
                    "reply": reply[:accepted_end],
                    "emotion": emotion_state.to_dict() if emotion_state else None,
                    "process_time": process_time,
                    "pending": pending_confirm is not None,
                }
                if pending_confirm is not None:
                    done_event["pending_confirm"] = pending_confirm
                yield done_event
        except Exception:
            logger.exception("流式处理异常")
            if accepted_end:
                yield {"type": "error", "error": "postprocess_failed", "reply": reply[:accepted_end]}
                return
            reply = "（处理消息时出现异常, 请稍后重试）"
            yield {"type": "token", "content": reply}
            yield {
                "type": "done",
                "reply": reply,
                "emotion": None,
                "process_time": round(time.perf_counter() - stream_start, 3),
            }
