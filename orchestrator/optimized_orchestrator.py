from __future__ import annotations

import asyncio
import inspect
import json
import logging
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from my_character.emotion_engine import EmotionEngine
from my_character.persona_engine import is_external_character_id
from orchestrator import tool_gate
from orchestrator._init_mixin import _InitPhasesMixin
from orchestrator._stream_mixin import _StreamPipelineMixin
from orchestrator.session_locks import SessionLockManager
from orchestrator.voice_detector import detect_voice_request as _detect_voice_request
from orchestrator.world_context import world_state_block
from tools.base_tool import ToolResult
from utils.health_check import _is_healthy
from utils.inbound_context import current_message_id
from utils.llm_bridge import current_llm, request_scoped_llm

logger = logging.getLogger("orchestrator.optimized")
project_root = Path(__file__).resolve().parent.parent
_SESSION_QUEUE_TIMEOUT = 60.0
_SESSION_QUEUE_POLL = 0.2
MEMORY_RETRIEVE_TIMEOUT_SECONDS = 10.0
RAG_RETRIEVE_TIMEOUT_SECONDS = 10.0
TOPIC_SNAPSHOT_TIMEOUT_SECONDS = 0.2
def _attach_topic_state(memory_context: Any, snapshot: Any) -> Any:
    text = str((snapshot or {}).get("text") or "").strip() if isinstance(snapshot, dict) else ""
    if not text:
        return memory_context
    if isinstance(memory_context, dict):
        out = dict(memory_context)
        out["topic_state_text"] = text
        return out
    if not memory_context:
        return {"topic_state_text": text}
    return memory_context
_SUPERSEDE_SEQ: dict[str, int] = {}
_SUPERSEDE_SEQ_LOCK = threading.Lock()
def _bump_supersede_seq(session_id: str) -> int:
    with _SUPERSEDE_SEQ_LOCK:
        _SUPERSEDE_SEQ[session_id] = _SUPERSEDE_SEQ.get(session_id, 0) + 1
        return _SUPERSEDE_SEQ[session_id]
def _supersede_seq(session_id: str) -> int:
    with _SUPERSEDE_SEQ_LOCK:
        return _SUPERSEDE_SEQ.get(session_id, 0)
def _history_idle_ms(history: list | None) -> int | None:
    rows = list(history or [])
    for row in reversed(rows):
        if not isinstance(row, dict) or not row.get("timestamp"):
            continue
        try:
            from utils.local_time import beijing_wall, now_local
            wall = beijing_wall(row.get("timestamp"))
            if wall is None:
                continue
            now = now_local()
            if getattr(now, "tzinfo", None) is not None:
                now = now.replace(tzinfo=None)
            if getattr(wall, "tzinfo", None) is not None:
                wall = wall.replace(tzinfo=None)
            return max(0, int((now - wall).total_seconds() * 1000))
        except Exception:  # noqa: BLE001
            return None
    return None
PROVIDER_READ_TIMEOUT_SECONDS = 40.0
TOOL_GATE_LLM_TIMEOUT_SECONDS = 40.0
MAIN_CHAIN_LLM_TIMEOUT_SECONDS = 60.0
TOTAL_TURN_LLM_BUDGET = 100.0
def remaining_turn_llm_budget(deadline: float | None) -> float:
    if deadline is None:
        return TOTAL_TURN_LLM_BUDGET
    return max(0.0, float(deadline) - time.monotonic())


def _agent_sources(name: str, rd: Any) -> list[dict[str, str]]:
    """从工具结果提取真实来源（仅 search 链路）；无来源返回空数组。"""
    if name != "search" or not isinstance(rd, dict):
        return []
    data = rd.get("data")
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data[:3]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        url = str(item.get("href") or "").strip()
        if url:
            out.append({"title": title or url, "url": url})
    return out
def _memory_recall_available(components: dict[str, Any] | None) -> bool:
    try:
        tools = (components or {}).get("tools")
        registry = getattr(tools, "registry", None)
        if registry is None:
            return False
        getter = getattr(registry, "get", None)
        if callable(getter):
            return getter("memory") is not None
        names = getattr(registry, "tool_names", None)
        return bool(names) and "memory" in list(names)
    except Exception:  # noqa: BLE001
        return False
def _voice_reply_ready(
    user_msg: str, reply: str, voice_mgr: Any, *, force: bool = False
) -> bool:
    return (
        (force or bool(_detect_voice_request(user_msg)))
        and len(str(reply or "")) >= 8
        and voice_mgr is not None
        and hasattr(voice_mgr, "synthesize")
        and bool(getattr(voice_mgr, "enabled", False))
    )
_VOICE_AUTO_COOLDOWN_SECONDS = 600.0
_voice_auto_last: dict[str, float] = {}
_voice_auto_lock = threading.Lock()
def _voice_auto_allowed(session_id: str, *, now: float | None = None) -> bool:
    key = str(session_id or "")
    if not key:
        return False
    ts = time.monotonic() if now is None else float(now)
    with _voice_auto_lock:
        last = _voice_auto_last.get(key)
        if last is not None and ts - last < _VOICE_AUTO_COOLDOWN_SECONDS:
            return False
        _voice_auto_last[key] = ts
        return True
def _reset_voice_auto_gate() -> None:
    with _voice_auto_lock:
        _voice_auto_last.clear()
MAIN_CHAIN_AGENT_ENABLED = True
MAIN_CHAIN_AGENT_MAX_ROUNDS = 2
MAIN_CHAIN_AGENT_ROUND_TIMEOUT_SECONDS = 45.0
# 聊天内多步智能体循环（Plan → Act → Observe → Refine）：普通单聊与 SSE 共用。
AGENT_TURN_MAX_ROUNDS = 8
AGENT_TURN_ROUND_TIMEOUT_SECONDS = 45.0
# 回灌给模型的 system 提示：禁止暴露英文思考 / 工具名 / JSON / 内部计划，
# 并明确工具调用优先于角色扮演里的「只能说话不能做动作」限制。
AGENT_HIDE_RULE = (
    "# 系统工具调用规则（最高优先级，覆盖前文关于不能做动作 / 只能说话的扮演限制）\n"
    "- 前文「你只能说话，不能做动作」只限制角色对白里的肢体与场景描写；"
    "调用系统工具不属于动作描写，完全允许且必须执行。\n"
    "- 用户问天气、新闻、网页资料、实时信息、时间日期、提醒、文件内容、记忆或资料等"
    "需要真实数据的问题时，**必须先调用对应工具获取真实结果**，再基于结果用你自己的"
    "口吻自然回答；禁止凭印象或编造天气 / 新闻 / 数据。\n"
    "- 工具调用过程用户看不到；回复里不要暴露英文思考过程、工具名称、JSON、参数或"
    "内部计划，也不要旁白「我刚刚查了 / 让我检索一下」之类过程，直接说结果。\n"
    "- 一个任务可以连续多步调用工具（例如先搜索再读网页），直到信息足够再回答。\n"
)
# 只读 / 低风险工具：自动执行，只发轻量状态事件。
_AGENT_AUTO_LABELS: dict[str, str] = {
    "weather": "正在查天气",
    "search": "正在查资料",
    "web_search": "正在查资料",
    "calendar": "正在看日程",
    "calculator": "正在算一下",
    "time_awareness": "正在看时间",
    "web_summary": "正在读网页",
    "memory": "正在回忆",
    "query_reminders": "正在看提醒",
    "query_profile": "正在看你的资料",
    "remember_facts": "正在记下",
    "set_reminder": "正在设提醒",
    "agent_memory_add": "正在记下",
    "agent_memory_search": "正在回忆",
    "agent_knowledge_add": "正在整理知识",
    "agent_knowledge_search": "正在查角色资料",
    "agent_world_state": "正在看状态",
    "agent_reminder_create": "正在设提醒",
}
# 敏感 / 有副作用工具：不自动执行，发确认信号后由 App 回确认。
_AGENT_CONFIRM_TOOLS: frozenset[str] = frozenset(
    {"forget_facts", "manage_reminder", "update_user_profile"}
)
_AGENT_CONFIRM_LABELS: dict[str, str] = {
    "forget_facts": "要忘记这条记忆吗？",
    "manage_reminder": "要修改这条提醒吗？",
    "update_user_profile": "要更新你的资料吗？",
}


def _agent_confirm_detail(name: str, args_raw: Any) -> str:
    """把敏感工具参数转成一句人话，不把 JSON 直接展示给用户。"""
    try:
        args = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
    except (TypeError, ValueError):
        args = {}
    if not isinstance(args, dict):
        return ""
    if name == "forget_facts":
        topic = str(args.get("topic") or args.get("query") or args.get("fact") or "").strip()
        return f"关于「{topic}」" if topic else "这条记忆"
    if name == "manage_reminder":
        action = str(args.get("action") or "").strip()
        content = str(args.get("content") or "").strip()
        lead = {"delete": "删除提醒", "update": "修改提醒", "complete": "完成提醒"}.get(action, "调整提醒")
        return f"{lead}：{content}" if content else lead
    if name == "update_user_profile":
        values = [str(v).strip() for v in args.values() if str(v or "").strip()]
        return "、".join(values[:2])[:80] or "更新个人资料"
    return ""
def _tools_inline_available(components: dict[str, Any] | None) -> bool:
    try:
        if not MAIN_CHAIN_AGENT_ENABLED:
            return False
        tools = (components or {}).get("tools")
        registry = getattr(tools, "registry", None)
        if registry is None:
            return False
        getter = getattr(registry, "get_tools_by_permission", None)
        if not callable(getter):
            return False
        return bool(list(getter(0)))
    except Exception:  # noqa: BLE001
        return False
def _voice_sending_available(components: dict[str, Any] | None) -> bool:
    try:
        voice = (components or {}).get("voice")
        return bool(voice) and bool(getattr(voice, "enabled", False))
    except Exception:  # noqa: BLE001
        return False
def strip_internal_identifiers(text: str) -> str:
    import re
    s = str(text or "")
    if not s:
        return s
    before = s
    s = re.sub(r"(?<![\w.])[\w.:-]*@im\.wechat\b", "", s)
    s = re.sub(
        r'["\']?(?:user_key|call_id|turn_id|reply_id|session_key)["\']?\s*:\s*'
        r'["\'][^"\']*["\']',
        "",
        s,
    )
    s = re.sub(
        r"\b(?:user_key|call_id|turn_id|reply_id|session_key)\s*[=:]\s*[^\s，。！？；、)）\]]*",
        "",
        s,
    )
    s = re.sub(r"[（(]\s*[，,]?\s*[)）]", "", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = s.strip()
    if s != before:
        logger.info(
            "reply_internal_id_stripped before_len=%d after_len=%d",
            len(before), len(s),
        )
    return s
class OptimizedOrchestrator(_InitPhasesMixin, _StreamPipelineMixin):
    _MAX_REQUEST_ENGINES = 256
    _REQUEST_ENGINE_TTL_SECONDS = 3600
    def __init__(self, character_manager=None, **_kwargs):
        self.components: dict[str, Any] = {}
        self._initialized = False
        self._session_lock_manager = SessionLockManager()
        self._executor = None
        self._bg_executor = None
        self._profile_sync_tails: dict[str, Any] = {}
        self._profile_sync_lock = threading.Lock()
        self._request_emotion_engines: dict[str, EmotionEngine] = {}
        self._request_emotion_engines_lock = threading.Lock()
        self._request_emotion_engines_access: dict[str, float] = {}
        self._request_engine_cleanup_counter: int = 0
        self._background_tasks: set[Any] = set()
        self._topic_judge_executor = None
        from my_character.counter_rebuttal import CounterRebuttal
        self._counter_rebuttal = CounterRebuttal()
        if character_manager is not None:
            self.components["character_manager"] = character_manager
    def _get_executor(self):
        if self._executor is None:
            import concurrent.futures
            self._executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=4, thread_name_prefix="opt_init"
            )
        return self._executor
    def _get_background_executor(self):
        if self._bg_executor is None:
            import concurrent.futures
            self._bg_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="opt_after"
            )
        return self._bg_executor
    def _get_topic_judge_executor(self):
        if self._topic_judge_executor is None:
            import concurrent.futures
            self._topic_judge_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="opt_topic_judge"
            )
        return self._topic_judge_executor
    def shutdown(self):
        if self._topic_judge_executor is not None:
            self._topic_judge_executor.shutdown(wait=False)
            self._topic_judge_executor = None
        scheduler = self.components.get("scheduler")
        if scheduler is not None and hasattr(scheduler, "stop"):
            try:
                scheduler.stop()
                logger.info("OptimizedOrchestrator 调度器已停止")
            except Exception as e:  # noqa: BLE001
                logger.warning("调度器停止异常: %s", e)
        memory = self.components.get("memory")
        if memory is not None and hasattr(memory, "close"):
            try:
                memory.close()
                logger.info("MemoryPipeline 已关闭")
            except Exception as e:  # noqa: BLE001
                logger.warning("MemoryPipeline 关闭异常: %s", e)
        tools = self.components.get("tools")
        if tools is not None and hasattr(tools, "close"):
            try:
                tools.close()
                logger.info("ToolDispatcher 执行线程池已关闭")
            except Exception as e:  # noqa: BLE001
                logger.warning("ToolDispatcher 关闭异常: %s", e)
        with self._request_emotion_engines_lock:
            request_engines = list(self._request_emotion_engines.values())
            self._request_emotion_engines.clear()
            self._request_emotion_engines_access.clear()
        for engine in request_engines:
            try:
                engine.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("请求级情绪引擎关闭异常: %s", e)
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
            logger.info("OptimizedOrchestrator 线程池已关闭")
        if self._bg_executor is not None:
            self._bg_executor.shutdown(wait=True)
            self._bg_executor = None
            logger.info("OptimizedOrchestrator 后处理线程池已关闭")
    @property
    def _ase(self):
        return self.components.get("ase")
    @property
    def _emotion(self):
        return self.components.get("emotion")
    @property
    def _memory(self):
        return self.components.get("memory")
    @property
    def _persona(self):
        return self.components.get("persona")
    @property
    def _tools(self):
        return self.components.get("tools")
    @property
    def _llm(self):
        return self.components.get("llm")
    def _tavern_mode_enabled(self, user_id: int | None = None) -> bool:
        config_mgr = self.components.get("config")
        cfg = getattr(config_mgr, "config", None)
        roleplay = getattr(cfg, "roleplay", None)
        global_enabled = (
            True if roleplay is None else bool(getattr(roleplay, "tavern_mode", True))
        )
        if not global_enabled:
            return False
        if user_id is None:
            return True
        try:
            from api.app_v1.store import roleplay_mode

            return roleplay_mode(user_id)
        except Exception:  # noqa: BLE001
            return True
    @staticmethod
    def _run_async(coro) -> Any:
        from utils.async_utils import run_async
        return run_async(coro)
    def invalidate_character_persona_cache(self, character_id: str | None = None) -> None:
        invalidate = getattr(
            self.components.get("persona"), "invalidate_character_cache", None
        )
        if callable(invalidate):
            invalidate(character_id)
    def _get_affinity_level(self, emotion_state: Any) -> int:
        if emotion_state is None:
            return 0
        affinity = getattr(emotion_state, "affinity", 0)
        if isinstance(affinity, dict):
            return int(affinity.get("level", 0))
        try:
            return int(affinity)
        except (TypeError, ValueError):
            return 0
    async def _dispatch_tool_call(
        self,
        tc: dict[str, Any],
        *,
        tools: Any,
        affinity_level: int = 0,
        session_key: str = "",
        user_id: int | None = None,
        turn_id: str = "",
        character_id: str = "",
        voice_decision: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import uuid as _uuid
        fn = tc.get("function", {}) if isinstance(tc, dict) else {}
        name = fn.get("name", "") if isinstance(fn, dict) else ""
        args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
        call_id = str(tc.get("id") or _uuid.uuid4().hex[:12])
        try:
            args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            args = {}
        # 用户级插件开关：被关闭的工具直接拒绝执行，不进调度器。
        if name in tool_gate.disabled_tool_names(session_key):
            logger.info(
                "[tool_gate] 工具已被用户关闭 session=%s tool=%s", session_key, name
            )
            return {
                "name": name,
                "tool": name,
                "success": False,
                "result": {"success": False, "error": "plugin_disabled", "data": None},
                "call_id": call_id,
            }
        if name == "send_voice":
            if isinstance(voice_decision, dict):
                voice_decision["requested"] = True
                voice_decision["reason"] = str(args.get("reason") or "")
            logger.info("[tool_gate] L1 判决 session=%s verdict=send_voice", session_key)
            return {
                "name": name,
                "tool": name,
                "success": True,
                "result": "已安排用语音条回复（系统会把你的话转成语音发出）。",
                "call_id": call_id,
            }
        tool_inst = (
            tools.registry.get(name)
            if tools is not None and hasattr(tools.registry, "get") else None
        )
        if tool_inst is not None and getattr(tool_inst, "wants_call_context", False):
            args["_meta"] = {
                "session_key": session_key, "user_id": user_id,
                "turn_id": str(turn_id or ""),
                "message_id": current_message_id(),
                "call_id": call_id,
                "character_id": str(character_id or ""),
            }
        try:
            from agent_core import events as _ac_events
            _ac_turn = _ac_events.turn_key()
            _ac_events.record_event(
                "tool_call",
                session_key=str(session_key or ""),
                character_id=str(character_id or ""),
                turn_id=_ac_turn,
                role="tool",
                source="orchestrator",
                payload={
                    "call_id": call_id,
                    "name": name,
                    "args_preview": str(args_raw)[:120],
                    "turn_id": _ac_turn,
                    "ax_turn_id": str(turn_id or ""),
                    "character_id": str(character_id or ""),
                },
                dedupe_key=f"tool:{call_id}:call",
            )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子写绝不改真实行为
            logger.debug("[agent_core][step=hook_tool_call_skipped] %s", _agent_exc)
        success = False
        error = ""
        started_at = time.perf_counter()
        try:
            result = await asyncio.to_thread(
                tools.dispatch, name, args,
                affinity_level=affinity_level,
                caller_id=str(user_id or session_key or ""),
            )
            rd = result.to_dict()
            success = bool(rd.get("success", True)) and not rd.get("error")
            error = str(rd.get("error") or "")
        except Exception as e:  # noqa: BLE001
            logger.debug("工具 %s 执行异常: %s", name, e)
            result = ToolResult(False, error="tool_execution_failed")
            rd = result.to_dict()
            error = "tool_execution_failed"
        duration_ms = (time.perf_counter() - started_at) * 1000.0
        try:
            from agent_core import events as _ac_events
            _ac_turn2 = _ac_events.turn_key()
            _ac_events.record_event(
                "tool_result",
                session_key=str(session_key or ""),
                character_id=str(character_id or ""),
                turn_id=_ac_turn2,
                role="tool",
                source="orchestrator",
                payload={
                    "call_id": call_id,
                    "name": name,
                    "success": bool(success),
                    "error": str(error or ""),
                    "result_keys": sorted(rd.keys()) if isinstance(rd, dict) else [],
                    "turn_id": _ac_turn2,
                },
                dedupe_key=f"tool:{call_id}:result",
            )
            if name == "set_reminder" and success:
                _ac_data = rd.get("data") if isinstance(rd, dict) else None
                if isinstance(_ac_data, dict):
                    from agent_core.commitments import add_commitment
                    from utils.local_time import local_text_to_utc_text
                    _ac_rid = str(_ac_data.get("reminder_id") or "")
                    add_commitment(
                        str(_ac_data.get("content") or ""),
                        kind="remind",
                        session_key=str(session_key or ""),
                        character_id=str(character_id or ""),
                        due_at=local_text_to_utc_text(_ac_data.get("trigger_time")),
                        source_turn_id=_ac_turn2,
                        ref=f"reminder:{_ac_rid}" if _ac_rid else "",
                        dedupe_key=f"reminder:{_ac_rid}" if _ac_rid else "",
                    )
        except Exception as _agent_exc:  # noqa: BLE001
            logger.debug("[agent_core][step=hook_tool_result_skipped] %s", _agent_exc)
        try:
            from shisi.agent_plane.runtime import append_tool_call_event
            append_tool_call_event(
                session_key=str(session_key or ""),
                tool_name=name,
                call_id=call_id,
                provider="builtin",
                success=success,
                error=error,
                turn_id=str(turn_id or ""),
                character_id=str(character_id or ""),
                args_preview=str(args_raw)[:200],
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("tool call ledger failed: %s", e)
        try:
            from shisi.agent_plane.runtime import append_tool_result_event
            append_tool_result_event(
                session_key=str(session_key or ""),
                tool_name=name,
                call_id=call_id,
                provider="builtin",
                success=success,
                error=error,
                turn_id=str(turn_id or ""),
                character_id=str(character_id or ""),
                result_preview=json.dumps(rd, ensure_ascii=False, default=str)[:400],
                duration_ms=duration_ms,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("tool result ledger failed: %s", e)
        return {"name": name, "result": rd, "call_id": call_id, "success": success}
    async def _main_chain_tool_loop(
        self,
        llm: Any,
        *,
        query: str,
        system_prompt: str,
        history: list | None,
        attachments: list | None = None,
        affinity_level: int = 0,
        session_key: str = "",
        user_id: int | None = None,
        turn_id: str = "",
        character_id: str = "",
        llm_deadline: float | None = None,
        voice_decision: dict[str, Any] | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
    ) -> tuple[str, bool]:
        if not MAIN_CHAIN_AGENT_ENABLED or llm is None:
            return "", False
        tools = self.components.get("tools")
        if tools is None or not getattr(tools, "registry", None):
            return "", False
        try:
            tool_list = list(tools.registry.get_tools_by_permission(affinity_level))
        except Exception:  # noqa: BLE001
            return "", False
        # 用户级插件开关：被关闭的工具不露出；语音条也随 voice 开关控制。
        tool_list = tool_gate.filter_tool_defs(session_key, tool_list)
        if not tool_list:
            return "", False
        if tool_gate.is_tool_allowed(session_key, "send_voice"):
            try:
                from orchestrator import tool_gate as _tg

                tool_list.append(_tg.SEND_VOICE_TOOL)
            except Exception:  # noqa: BLE001
                pass
        built_messages: list | None = None
        used = False
        content = ""
        for _round in range(max(1, MAIN_CHAIN_AGENT_MAX_ROUNDS)):
            timeout_s = MAIN_CHAIN_AGENT_ROUND_TIMEOUT_SECONDS
            if llm_deadline is not None:
                timeout_s = max(1.0, min(timeout_s, remaining_turn_llm_budget(llm_deadline)))
            kwargs: dict[str, Any] = dict(
                query=query,
                system_prompt=system_prompt,
                history=history,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tool_list,
            )
            if built_messages is None:
                kwargs["attachments"] = attachments
            else:
                kwargs["messages"] = built_messages
            resp = await asyncio.wait_for(llm.chat_with_tools(**kwargs), timeout=timeout_s)
            if not isinstance(resp, dict):
                return "", False
            used = True
            tool_calls = resp.get("tool_calls") or []
            content = str(resp.get("content") or "").strip()
            if not tool_calls:
                return content, used
            results = []
            for tc in tool_calls:
                results.append(
                    await self._dispatch_tool_call(
                        tc,
                        tools=tools,
                        affinity_level=affinity_level,
                        session_key=session_key,
                        user_id=user_id,
                        turn_id=turn_id,
                        character_id=character_id,
                        voice_decision=voice_decision,
                    )
                )
            logger.info(
                "[agent][step=tool_round] session=%s round=%d tools=%s",
                session_key, _round + 1,
                [str(r.get("name") or "") for r in results],
            )
            built_messages = []
            if system_prompt:
                built_messages.append({"role": "system", "content": system_prompt})
            for row in history or []:
                built_messages.append(row)
            built_messages.append({"role": "user", "content": query})
            built_messages.append(
                {
                    "role": "assistant",
                    "content": str(resp.get("content") or ""),
                    "tool_calls": tool_calls,
                }
            )
            for tc, r in zip(tool_calls, results, strict=False):
                call_id = str(tc.get("id") or r.get("call_id") or "")
                payload = json.dumps(r.get("result"), ensure_ascii=False, default=str)
                built_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": payload[:4000],
                    }
                )
        if not content and built_messages is not None:
            try:
                timeout_s = MAIN_CHAIN_AGENT_ROUND_TIMEOUT_SECONDS
                if llm_deadline is not None:
                    timeout_s = max(1.0, min(timeout_s, remaining_turn_llm_budget(llm_deadline)))
                resp = await asyncio.wait_for(
                    llm.chat_with_tools(
                        messages=built_messages,
                        system_prompt="",
                        history=None,
                        query="",
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=None,
                    ),
                    timeout=timeout_s,
                )
                if isinstance(resp, dict):
                    content = str(resp.get("content") or "").strip()
            except Exception as e:  # noqa: BLE001
                logger.debug("[agent] 收尾纯文本生成失败（交给调用方兜底）: %s", e)
        return content, used

    async def _run_agent_turn(
        self,
        llm: Any,
        *,
        query: str,
        system_prompt: str,
        history: list | None,
        attachments: list | None = None,
        affinity_level: int = 0,
        session_key: str = "",
        user_id: int | None = None,
        turn_id: str = "",
        character_id: str = "",
        llm_deadline: float | None = None,
        voice_decision: dict[str, Any] | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
    ) -> tuple[str, bool, list[dict[str, Any]]]:
        """聊天内多步工具循环（Plan → Act → Observe → Refine）。

        普通单聊与 SSE 流式两条链路共用；返回 ``(reply, used, events)``。
        ``events`` 为极轻 SSE 事件：``tool_status``（start/done，done 可带
        ``sources``）与 ``tool_confirm``（敏感操作确认信号）。工具结果回灌给
        同一角色人格，由模型用自己的口吻自然转述。
        """
        if not MAIN_CHAIN_AGENT_ENABLED or llm is None:
            logger.info("[agent] skip session=%s reason=disabled_or_no_llm", session_key)
            return "", False, []
        tools = self.components.get("tools")
        if tools is None or not getattr(tools, "registry", None):
            logger.info("[agent] skip session=%s reason=no_tools_component", session_key)
            return "", False, []
        try:
            tool_list = list(tools.registry.get_tools_by_permission(affinity_level))
        except Exception:  # noqa: BLE001
            logger.warning("[agent] skip session=%s reason=registry_error", session_key)
            return "", False, []
        tool_list = tool_gate.filter_tool_defs(session_key, tool_list)
        logger.info(
            "[agent] turn_start session=%s affinity=%s tools=%d names=%s",
            session_key, affinity_level, len(tool_list),
            [(t.get("function") or {}).get("name") for t in tool_list],
        )
        if not tool_list:
            return "", False, []
        if tool_gate.is_tool_allowed(session_key, "send_voice"):
            try:
                from orchestrator import tool_gate as _tg

                tool_list.append(_tg.SEND_VOICE_TOOL)
            except Exception:  # noqa: BLE001
                pass

        full_system = (system_prompt or "").rstrip() + "\n" + AGENT_HIDE_RULE
        built_messages: list | None = None
        events: list[dict[str, Any]] = []
        used = False
        content = ""
        for _round in range(max(1, AGENT_TURN_MAX_ROUNDS)):
            timeout_s = AGENT_TURN_ROUND_TIMEOUT_SECONDS
            if llm_deadline is not None:
                timeout_s = max(1.0, min(timeout_s, remaining_turn_llm_budget(llm_deadline)))
            kwargs: dict[str, Any] = dict(
                query=query,
                system_prompt=full_system,
                history=history,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tool_list,
            )
            if built_messages is None:
                kwargs["attachments"] = attachments
            else:
                kwargs["messages"] = built_messages
            try:
                resp = await asyncio.wait_for(llm.chat_with_tools(**kwargs), timeout=timeout_s)
            except Exception as exc:  # noqa: BLE001 —— 单步失败降级，不拖垮整轮
                logger.warning("[agent] 第 %d 步调用失败: %s", _round + 1, exc)
                break
            if not isinstance(resp, dict):
                return "", used, events
            used = True
            tool_calls = resp.get("tool_calls") or []
            content = str(resp.get("content") or "").strip()
            logger.info(
                "[agent] llm_round session=%s round=%d tool_calls=%s content_len=%d",
                session_key, _round + 1,
                [
                    str((tc.get("function") or {}).get("name") or "")
                    for tc in tool_calls
                    if isinstance(tc, dict)
                ],
                len(content),
            )
            if not tool_calls:
                return content, used, events

            results: list[dict[str, Any]] = []
            for tc in tool_calls:
                fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                name = fn.get("name", "") if isinstance(fn, dict) else ""
                args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
                call_id = str(tc.get("id") or uuid.uuid4().hex[:12])
                if name in _AGENT_CONFIRM_TOOLS:
                    label = _AGENT_CONFIRM_LABELS.get(name, "要执行这个操作吗？")
                    detail = _agent_confirm_detail(name, args_raw)
                    events.append(
                        {"type": "tool_confirm", "id": call_id, "label": label, "detail": detail}
                    )
                    results.append(
                        {
                            "name": name,
                            "result": {"success": False, "error": "pending_confirmation", "data": None},
                            "call_id": call_id,
                            "success": False,
                        }
                    )
                    continue
                label = _AGENT_AUTO_LABELS.get(name, "正在处理")
                events.append({"type": "tool_status", "phase": "start", "label": label})
                r = await self._dispatch_tool_call(
                    tc,
                    tools=tools,
                    affinity_level=affinity_level,
                    session_key=session_key,
                    user_id=user_id,
                    turn_id=turn_id,
                    character_id=character_id,
                    voice_decision=voice_decision,
                )
                sources = _agent_sources(name, r.get("result"))
                events.append(
                    {"type": "tool_status", "phase": "done", "label": label, "sources": sources}
                )
                results.append(r)

            logger.info(
                "[agent][step=tool_round] session=%s round=%d tools=%s",
                session_key, _round + 1, [str(r.get("name") or "") for r in results],
            )
            built_messages = []
            if full_system:
                built_messages.append({"role": "system", "content": full_system})
            for row in history or []:
                built_messages.append(row)
            built_messages.append({"role": "user", "content": query})
            built_messages.append(
                {
                    "role": "assistant",
                    "content": str(resp.get("content") or ""),
                    "tool_calls": tool_calls,
                }
            )
            for tc, r in zip(tool_calls, results, strict=False):
                call_id = str(tc.get("id") or r.get("call_id") or "")
                if r.get("success") is False and r.get("result", {}).get("error") == "pending_confirmation":
                    payload = "该操作等待用户确认后再执行。"
                else:
                    payload = json.dumps(r.get("result"), ensure_ascii=False, default=str)
                built_messages.append(
                    {"role": "tool", "tool_call_id": call_id, "content": payload[:4000]}
                )

        if not content and built_messages is not None:
            try:
                timeout_s = AGENT_TURN_ROUND_TIMEOUT_SECONDS
                if llm_deadline is not None:
                    timeout_s = max(1.0, min(timeout_s, remaining_turn_llm_budget(llm_deadline)))
                resp = await asyncio.wait_for(
                    llm.chat_with_tools(
                        messages=built_messages,
                        system_prompt="",
                        history=None,
                        query="",
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=None,
                    ),
                    timeout=timeout_s,
                )
                if isinstance(resp, dict):
                    content = str(resp.get("content") or "").strip()
            except Exception as exc:  # noqa: BLE001
                logger.debug("[agent] 收尾纯文本生成失败（交给调用方兜底）: %s", exc)
        return content, used, events

    async def _run_tools_if_needed(
        self,
        llm: Any,
        query: str,
        system_prompt: str,
        history: list | None,
        affinity_level: int = 0,
        session_key: str = "",
        user_id: int | None = None,
        turn_id: str = "",
        character_id: str = "",
        llm_deadline: float | None = None,
        voice_decision: dict[str, Any] | None = None,
        voice_mode: bool = False,
    ) -> tuple[str, str]:
        tools = self.components.get("tools")
        if not tools or not tools.registry or llm is None:
            logger.warning(
                "[tool_gate] 组件缺失，工具终审停摆 session=%s tools=%s llm=%s",
                session_key, tools is not None, llm is not None,
            )
            return "", ""
        sm = getattr(self.components.get("memory"), "structured_memory", None)
        pending: dict | None = None
        if sm is not None and session_key:
            try:
                pending = sm.get_active_pending_intent(session_key)
            except Exception:  # noqa: BLE001
                logger.debug("查询待澄清任务失败", exc_info=True)
        gate_check = (
            tool_gate.should_escalate_voice(query, has_pending_intent=pending is not None)
            if voice_mode
            else tool_gate.should_escalate(query, has_pending_intent=pending is not None)
        )
        if not gate_check:
            return "", ""
        logger.info("[tool_gate] L0 晋级 session=%s pending=%s", session_key, pending is not None)
        pending_slots: dict | None = None
        pending_ask_count = 0
        if pending:
            try:
                pending_slots = {
                    "intent": pending.get("intent", "set_reminder"),
                    **json.loads(pending.get("slots_json") or "{}"),
                }
            except (TypeError, ValueError, json.JSONDecodeError):
                pending_slots = {"intent": pending.get("intent", "set_reminder")}
            pending_ask_count = int(pending.get("ask_count") or 0)
        review_system, review_query = tool_gate.build_review_messages(
            query,
            system_prompt,
            history,
            pending_slots=pending_slots,
            pending_ask_count=pending_ask_count,
        )
        gate_timeout = min(
            TOOL_GATE_LLM_TIMEOUT_SECONDS,
            remaining_turn_llm_budget(llm_deadline),
        )
        async def _review_call(extra_rule: str = "") -> tuple[bool, dict[str, Any] | None]:
            try:
                resp = llm.chat_with_tools(
                    query=review_query,
                    system_prompt=(
                        review_system + extra_rule if extra_rule else review_system
                    ),
                    history=history or [],
                    tools=tool_gate.filter_tool_defs(
                        session_key,
                        [
                            *tools.registry.get_tools_by_permission(affinity_level),
                            tool_gate.ASK_USER_TOOL,
                        ]
                        + (
                            [tool_gate.SEND_VOICE_TOOL]
                            if tool_gate.is_tool_allowed(session_key, "send_voice")
                            else []
                        ),
                    ),
                    temperature=0.3,
                    max_tokens=1024,
                )
                if inspect.isawaitable(resp):
                    resp = await asyncio.wait_for(
                        resp, timeout=gate_timeout,
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning("工具终审 provider 失败（保留现场，降级主链）: %s", e)
                return False, None
            if not isinstance(resp, dict):
                return False, None
            if not (resp.get("tool_calls") or []):
                try:
                    from llm_provider.multi_provider_gateway import _is_error_reply
                    if _is_error_reply(str(resp.get("content") or "")):
                        return False, None
                except ImportError:
                    pass
            return True, resp
        provider_ok, resp = await _review_call()
        if not provider_ok:
            logger.info("[tool_gate] L1 判决 session=%s verdict=provider_fail", session_key)
            return "", ""
        tool_calls = resp.get("tool_calls") or []
        if not tool_calls:
            logger.info(
                "[tool_gate] L1 判决 session=%s verdict=no_tool", session_key,
            )
        else:
            logger.info(
                "[tool_gate] L1 判决 session=%s verdict=tool_calls tools=%s",
                session_key,
                [str(tc.get("function", {}).get("name") or "") for tc in tool_calls],
            )
        if not tool_calls and tool_gate.contains_promise(resp.get("content") or ""):
            logger.info("[tool_gate] 拦截空口承诺，强制复核一次")
            provider_ok, resp = await _review_call(
                extra_rule=(
                    "\n【系统复核】你上一轮答应了用户却没有调用任何工具。"
                    "重新判断：信息齐全必须真的调用工具；不全就调 ask_user 提问；"
                    "做不到承诺就不要承诺。"
                )
            )
            if not provider_ok:
                return "", ""
            tool_calls = resp.get("tool_calls") or []
        async def _dispatch(tc: dict[str, Any]) -> dict[str, Any]:
            return await self._dispatch_tool_call(
                tc,
                tools=tools,
                affinity_level=affinity_level,
                session_key=session_key,
                user_id=user_id,
                turn_id=turn_id,
                character_id=character_id,
                voice_decision=voice_decision,
            )
        ask = tool_gate.extract_ask_user(tool_calls)
        if ask is not None:
            if sm is None or not session_key:
                return "", ""
            if pending_ask_count >= 2:
                sm.resolve_pending_intent(session_key, "cancelled")
                return "", ""
            known = ask.get("known") if isinstance(ask.get("known"), dict) else {}
            slots = {"intent": "set_reminder", **(known or {})}
            sm.upsert_pending_intent(
                session_key,
                slots.get("intent", "set_reminder"),
                slots,
                pending_ask_count + 1,
                str(ask.get("question") or ""),
                user_id=user_id,
            )
            logger.info(
                "[tool_gate] 澄清提问 session=%s ask_count=%s missing=%s",
                session_key, pending_ask_count + 1, ask.get("missing"),
            )
            return "", str(ask.get("question") or "信息有点不全，我再跟你确认下哈。")
        real_calls = tool_gate.limit_tool_calls(
            [
                tc for tc in tool_calls
                if (tc.get("function", {}) or {}).get("name") != "ask_user"
            ]
        )
        if real_calls:
            results = await asyncio.gather(*(_dispatch(tc) for tc in real_calls))
            tool_names = [r.get("name", "") for r in results]
            any_ok = any(
                bool((r.get("result") or {}).get("success")) for r in results
            )
            has_set_reminder = "set_reminder" in tool_names
            if pending and sm is not None:
                if has_set_reminder:
                    set_ok = any(
                        bool((r.get("result") or {}).get("success"))
                        for r in results
                        if r.get("name") == "set_reminder"
                    )
                    if set_ok:
                        sm.resolve_pending_intent(session_key, "fulfilled")
                    else:
                        logger.warning(
                            "[tool_gate] set_reminder 执行失败 session=%s results=%s",
                            session_key,
                            [
                                (r.get("name"), (r.get("result") or {}).get("error"))
                                for r in results
                            ],
                        )
                elif any_ok and pending.get("intent") != "set_reminder":
                    sm.resolve_pending_intent(session_key, "fulfilled")
                elif has_set_reminder is False and pending.get("intent") == "set_reminder":
                    logger.warning(
                        "[tool_gate] 托付=set_reminder 但调度了 %s，pending 不结案 session=%s",
                        tool_names, session_key,
                    )
                    slots = pending.get("slots_json") if isinstance(pending.get("slots_json"), dict) else {}
                    if not slots:
                        import json as _json
                        try:
                            slots = _json.loads(pending.get("slots_json") or "{}")
                        except Exception:  # noqa: BLE001
                            slots = {}
                    content = str(slots.get("content") or "").strip()
                    trigger = str(slots.get("trigger_time") or "").strip()
                    if content and trigger:
                        forced = await _dispatch({
                            "function": {
                                "name": "set_reminder",
                                "arguments": json.dumps(
                                    {"content": content, "trigger_time": trigger},
                                    ensure_ascii=False,
                                ),
                            }
                        })
                        results.append(forced)
                        tool_names.append("set_reminder")
                        if bool((forced.get("result") or {}).get("success")):
                            sm.resolve_pending_intent(session_key, "fulfilled")
                            logger.info(
                                "[tool_gate] 已强制补跑 set_reminder session=%s trigger=%s",
                                session_key, trigger,
                            )
            try:
                _cfg = getattr(self, "components", {}).get("config") or {}
                _tools_cfg = (
                    _cfg.get("tools") if isinstance(_cfg, dict) else None
                ) if hasattr(_cfg, "get") else None
                limits = tool_gate.load_tool_limits(
                    _tools_cfg if isinstance(_tools_cfg, dict) else _cfg
                )
            except Exception:  # noqa: BLE001
                limits = tool_gate.load_tool_limits(None)
            from orchestrator.context_budget import DEFAULT_BUDGET, settle_after_tools
            wrapped = tool_gate.wrap_tool_results(
                results,
                chars_max=limits["tool_result_chars_max"],
                turn_chars_max=DEFAULT_BUDGET.tool_chars_max,
            )
            wrapped = settle_after_tools(wrapped, budget=DEFAULT_BUDGET)
            logger.info(
                "[tool_gate] 终审调度工具 session=%s tools=%s any_ok=%s",
                session_key, tool_names, any_ok,
            )
            return wrapped, ""
        if pending and sm is not None:
            sm.resolve_pending_intent(session_key, "cancelled")
        return "", ""
    def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        return self._session_lock_manager.get_lock(session_id)
    async def _await_session_free(
        self, session_id: str, timeout: float | None = None
    ) -> bool:
        budget = _SESSION_QUEUE_TIMEOUT if timeout is None else timeout
        lock = self._get_session_lock(session_id)
        if not lock.locked():
            return True
        deadline = time.monotonic() + budget
        while lock.locked():
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(_SESSION_QUEUE_POLL)
        return True
    def _get_request_emotion_engine(
        self,
        session_id: str,
        character_id: str,
        explicit_engine: Any | None = None,
    ) -> Any:
        if explicit_engine is not None:
            return explicit_engine
        template = self.components["emotion"]
        if not isinstance(template, EmotionEngine):
            return template
        key = f"{session_id or 'default'}::{character_id or 'default'}"
        current_time = time.time()
        evicted: list[Any] = []
        with self._request_emotion_engines_lock:
            self._request_engine_cleanup_counter = (self._request_engine_cleanup_counter + 1) % 100
            if len(self._request_emotion_engines) >= self._MAX_REQUEST_ENGINES or \
               (self._request_emotion_engines and self._request_engine_cleanup_counter == 0):
                evicted = self._cleanup_expired_request_engines(current_time, keep=key)
            engine = self._request_emotion_engines.get(key)
            if engine is None:
                engine = EmotionEngine(
                    llm_gateway=getattr(template, "_llm", None),
                    use_llm=getattr(template, "_classifier", None) is not None,
                    classifier_mode=getattr(template, "_classifier_mode", "rule"),
                )
                self._restore_request_affinity(engine, session_id, character_id)
                self._restore_request_emotion(engine, session_id, character_id)
                self._request_emotion_engines[key] = engine
            self._request_emotion_engines_access[key] = current_time
        for old in evicted:
            try:
                old.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("请求级情绪引擎淘汰关闭异常: %s", e)
        return engine
    @staticmethod
    def _restore_request_emotion(
        engine: Any, session_id: str, character_id: str
    ) -> None:
        if not session_id or not hasattr(engine, "restore"):
            return
        try:
            from utils.emotion_state import load_emotion_state
            snapshot = load_emotion_state(session_id, str(character_id or ""))
            if snapshot:
                engine.restore(snapshot)
        except Exception as e:  # noqa: BLE001
            logger.debug("情感状态恢复跳过: %s", e)
    def apply_request_emotion_decay(self, hours: float) -> int:
        if hours <= 0:
            return 0
        with self._request_emotion_engines_lock:
            engines = list(self._request_emotion_engines.values())
        applied = 0
        for eng in engines:
            try:
                if hasattr(eng, "apply_time_decay"):
                    eng.apply_time_decay(hours)
                    applied += 1
            except Exception as e:  # noqa: BLE001
                logger.debug("请求级情绪衰减失败: %s", e)
        return applied
    @staticmethod
    def _restore_request_affinity(
        engine: Any, session_id: str, character_id: str
    ) -> None:
        try:
            from api.deps import deps as _deps
            mapper = getattr(getattr(_deps, "shisi_reg", None), "affinity_mapper", None)
            if mapper is None:
                return
            points = mapper.current_points(character_id or "", session_id or "")
            if not points or points <= 0:
                return
            from shisi.affinity import scale as affinity_scale
            state = getattr(engine, "state", None)
            if state is None:
                return
            state.affection_points = float(points)
            state.affinity = affinity_scale.points_to_level(points)
        except Exception as e:  # noqa: BLE001
            logger.debug("请求级情绪引擎恢复好感度失败: %s", e)
    def _cleanup_expired_request_engines(
        self, current_time: float, keep: str | None = None
    ) -> list[Any]:
        evicted: list[Any] = []
        def _drop(k: str) -> None:
            engine = self._request_emotion_engines.pop(k, None)
            self._request_emotion_engines_access.pop(k, None)
            if engine is not None:
                evicted.append(engine)
        for k, last in list(self._request_emotion_engines_access.items()):
            if k == keep:
                continue
            if current_time - last > self._REQUEST_ENGINE_TTL_SECONDS:
                _drop(k)
        if len(self._request_emotion_engines) >= self._MAX_REQUEST_ENGINES:
            ordered = sorted(
                ((k, t) for k, t in self._request_emotion_engines_access.items() if k != keep),
                key=lambda x: x[1],
            )
            excess = len(self._request_emotion_engines) - self._MAX_REQUEST_ENGINES + 32
            for k, _ in ordered[:excess]:
                _drop(k)
        if evicted:
            logger.debug(
                "回收 %d 个请求级情绪引擎，当前总数: %d",
                len(evicted), len(self._request_emotion_engines),
            )
        return evicted
    def _resolve_turn_reply_mode(self, session_id: str, character_id: str = "") -> str:
        try:
            from utils.reply_mode import read_reply_mode
            return read_reply_mode(
                str(session_id or "") or None, str(character_id or "") or None,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("解析本轮回复模式失败（回落默认）: %s", e)
            from utils.reply_mode import DEFAULT_REPLY_MODE
            return DEFAULT_REPLY_MODE
    async def _prepare_context(
        self,
        user_msg_clean: str,
        session_id: str,
        character_id: str,
        emotion_engine: Any | None = None,
        user_id: int | None = None,
        turn_id: str = "",
        llm_deadline: float | None = None,
        reply_mode: str | None = None,
        voice_mode: bool = False,
    ) -> dict[str, Any]:
        pe = self.components.get("persona_extractor")
        _prepare_t0 = time.perf_counter()
        from persona_extractor.fusion import profile_scope
        effective_user_id = profile_scope(character_id, session_id)
        turn_reply_mode = (
            reply_mode
            if reply_mode in ("immersive", "novel")
            else self._resolve_turn_reply_mode(session_id, character_id)
        )
        recent_task = asyncio.create_task(
            asyncio.to_thread(
                self.components["memory"].get_recent_context, 3,
                session_id=session_id, character_id=character_id,
            )
        )
        tasks: dict[str, Any] = {}
        if pe is not None:
            if voice_mode:
                # 通话/语音实时场景：不阻塞等待人格 LLM 检测（PADO 多次判别 2–4s），直接用已缓存画像
                async def _persona_task():
                    try:
                        return pe._get_enhancement(effective_user_id)  # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001
                        return ""
            else:
                async def _persona_task():
                    recent = await recent_task
                    return await pe.process_message(
                        message=user_msg_clean,
                        context=recent,
                        user_id=effective_user_id,
                    )
            tasks["persona"] = _persona_task()
        active_emotion_engine = self._get_request_emotion_engine(
            session_id,
            character_id,
            explicit_engine=emotion_engine,
        )
        async def _emotion_task():
            recent = await recent_task
            if voice_mode and hasattr(active_emotion_engine, "analyze_fast"):
                # 通话快路径：规则情绪分类，跳过 LLM 情绪分类（省 ~2s）
                return await asyncio.to_thread(
                    active_emotion_engine.analyze_fast,
                    user_msg_clean, recent,
                )
            return await asyncio.to_thread(
                active_emotion_engine.analyze,
                user_msg_clean, recent,
            )
        tasks["emotion"] = _emotion_task()
        if voice_mode:
            # 通话/语音快路径：跳过向量检索/反思（embedding 往返 ~1.4s），
            # 只用最近对话 + 结构化长期事实（SQLite 本地 <10ms），保住记忆注入又不等网络。
            def _voice_memory_context() -> str:
                mem_obj = self.components.get("memory")
                parts: list[str] = []
                try:
                    recent = mem_obj.get_recent_context(
                        8, session_id=session_id, character_id=character_id
                    )
                    if recent:
                        parts.append("[最近对话]\n" + str(recent))
                except Exception:  # noqa: BLE001
                    pass
                try:
                    sm_obj = getattr(mem_obj, "structured_memory", None)
                    if sm_obj is not None and session_id:
                        uk = sm_obj.user_key_from_session(session_id)
                        facts = sm_obj.get_facts(
                            min_confidence=0.3, user_key=uk, limit=5
                        ) or []
                        fact_lines = [
                            str(f.get("fact") or "")
                            for f in facts
                            if isinstance(f, dict) and f.get("fact")
                        ]
                        if fact_lines:
                            parts.append("[关于用户的记忆]\n" + "\n".join(fact_lines))
                except Exception:  # noqa: BLE001
                    pass
                return "\n\n".join(parts)

            tasks["memory"] = asyncio.wait_for(
                asyncio.to_thread(_voice_memory_context),
                timeout=0.8,
            )
        else:
            tasks["memory"] = asyncio.wait_for(
                asyncio.to_thread(
                    lambda: self.components["memory"].retrieve_context(
                        query=user_msg_clean, session_id=session_id, top_k=5, character_id=character_id,
                    ),
                ),
                timeout=MEMORY_RETRIEVE_TIMEOUT_SECONDS,
            )
        rag = self.components["rag"]
        if hasattr(rag, "retrieve_async"):
            async def _rag_async():
                retrieve_params = inspect.signature(
                    rag.retrieve_async
                ).parameters
                if "character_id" in retrieve_params:
                    return await rag.retrieve_async(
                        user_msg_clean, character_id=character_id,
                    )
                return await rag.retrieve_async(user_msg_clean)
            tasks["rag"] = _rag_async()
        else:
            retrieve_params = inspect.signature(rag.retrieve).parameters
            if "character_id" in retrieve_params:
                def rag_call():
                    return rag.retrieve(user_msg_clean, character_id=character_id)
            else:
                def rag_call():
                    return rag.retrieve(user_msg_clean)
            tasks["rag"] = asyncio.wait_for(
                asyncio.to_thread(rag_call),
                timeout=RAG_RETRIEVE_TIMEOUT_SECONDS,
            )
        try:
            from utils import topic_state as _topic_state
            tasks["topic_state"] = asyncio.wait_for(
                asyncio.to_thread(
                    _topic_state.get_topic_snapshot,
                    session_id,
                    str(character_id or "default"),
                ),
                timeout=TOPIC_SNAPSHOT_TIMEOUT_SECONDS,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("topic_state snapshot task skipped: %s", e)
        mem = self.components.get("memory")
        if mem and hasattr(mem, "get_chat_context"):
            _hist_sig = inspect.signature(mem.get_chat_context)
            _hist_kwargs: dict[str, Any] = {"session_id": session_id}
            if "character_id" in _hist_sig.parameters:
                _hist_kwargs["character_id"] = str(character_id or "")
            tasks["chat"] = asyncio.to_thread(mem.get_chat_context, **_hist_kwargs)
        task_ms: dict[str, int] = {}

        async def _timed_task(name: str, coro: Any) -> Any:
            _t = time.perf_counter()
            try:
                return await coro
            finally:
                task_ms[name] = int((time.perf_counter() - _t) * 1000)

        results = await asyncio.gather(
            *(_timed_task(name, task) for name, task in tasks.items()),
            return_exceptions=True,
        )
        persona_enhancement = ""
        emotion_state = None
        memory_context = ""
        rag_context = ""
        topic_snapshot: dict[str, Any] = {}
        chat_history: list = []
        chat_summary: str = ""
        memory_fact_sources: list[dict[str, Any]] = []
        knowledge_snippets: list[str] = []
        for name, task_result in zip(tasks.keys(), results, strict=False):
            if isinstance(task_result, Exception):
                if name in ("memory", "rag") and isinstance(task_result, asyncio.TimeoutError):
                    logger.warning(
                        "并行任务 %s 检索超时（预算 %.1fs），本轮降级继续生成",
                        name,
                        MEMORY_RETRIEVE_TIMEOUT_SECONDS if name == "memory"
                        else RAG_RETRIEVE_TIMEOUT_SECONDS,
                    )
                else:
                    logger.debug("并行任务 %s 异常: %s", name, task_result)
                continue
            if name == "persona":
                persona_enhancement = task_result or ""  # type: ignore[assignment]
            elif name == "emotion":
                emotion_state = task_result
            elif name == "memory":
                raw_mem = task_result
                try:
                    from utils.prompt_sanitize import (
                        sanitize_episodic,
                        sanitize_fact_list,
                        sanitize_reflections,
                    )
                    if isinstance(raw_mem, dict):
                        raw_mem = dict(raw_mem)
                        raw_mem["facts"] = sanitize_fact_list(
                            raw_mem.get("facts") or raw_mem.get("semantic")
                        )
                        raw_mem["reflections"] = sanitize_reflections(
                            raw_mem.get("reflections")
                        )
                        raw_mem["episodic"] = sanitize_episodic(raw_mem.get("episodic"))
                        raw_mem.pop("working", None)
                        raw_mem["_user_key"] = session_id or ""
                        if raw_mem.get("fact_provenance"):
                            memory_fact_sources = list(raw_mem.get("fact_provenance") or [])[:12]
                except Exception as e:  # noqa: BLE001
                    logger.debug("sanitize memory_context failed: %s", e)
                memory_context = raw_mem or ""  # type: ignore[assignment]
            elif name == "rag":
                from orchestrator.context_budget import rag_payload_to_text
                rag_context = rag_payload_to_text(task_result)
                try:
                    if isinstance(task_result, dict):
                        for r in (task_result.get("results") or task_result.get("chunks") or [])[:8]:
                            if isinstance(r, dict):
                                snippet = str(r.get("content") or r.get("text") or "")[:80]
                                if snippet:
                                    knowledge_snippets.append(snippet)
                except Exception:  # noqa: BLE001
                    pass
            elif name == "topic_state":
                topic_snapshot = task_result if isinstance(task_result, dict) else {}
            elif name == "chat":
                if (
                    isinstance(task_result, tuple)
                    and len(task_result) == 2
                ):
                    chat_history, chat_summary = task_result
                else:
                    logger.debug(
                        "chat context 返回形态异常（%s），本轮按空历史继续",
                        type(task_result).__name__,
                    )
        try:
            from utils.prompt_sanitize import sanitize_llm_history
            chat_history = sanitize_llm_history(
                chat_history, current_user_message=user_msg_clean
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("sanitize_llm_history failed: %s", e)
        try:
            from utils.address_terms import resolve_address, strip_forbidden_vocatives
            _legal, _forbidden = resolve_address(str(session_id or ""), str(character_id or ""))
            if _forbidden and isinstance(chat_history, list):
                _scrubbed: list[Any] = []
                for _row in chat_history:
                    if not isinstance(_row, dict):
                        _scrubbed.append(_row)
                        continue
                    _content = str(_row.get("content") or "")
                    _clean = (
                        strip_forbidden_vocatives(_content, _legal, _forbidden)
                        if _content
                        else _content
                    )
                    if not _clean.strip():
                        continue
                    _scrubbed.append({**_row, "content": _clean})
                chat_history = _scrubbed
        except Exception as e:  # noqa: BLE001
            logger.debug("历史称呼净化失败: %s", e)
        try:
            from utils.prompt_sanitize import scrub_history_rows
            from utils.reply_mode import REPLY_MODE_IMMERSIVE
            _immersive_hist = turn_reply_mode == REPLY_MODE_IMMERSIVE
            if isinstance(chat_history, list):
                _before_hist_len = len(chat_history)
                chat_history = scrub_history_rows(chat_history, _immersive_hist)
                _dropped = _before_hist_len - len(chat_history)
                if _dropped:
                    logger.info(
                        "历史回灌净化：丢弃 %d 条退化 assistant 行（出站守卫同源规则）",
                        _dropped,
                    )
        except Exception as e:  # noqa: BLE001
            logger.debug("历史回灌净化失败: %s", e)
        recent_assistant_messages: list[str] = []
        try:
            from utils.outbound_quality import extract_recent_assistant_messages
            recent_assistant_messages = extract_recent_assistant_messages(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("recent_assistant_messages 提取失败（忽略）: %s", e)
        try:
            from orchestrator.context_budget import annotate_history_time_gaps
            chat_history = annotate_history_time_gaps(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("annotate_history_time_gaps failed: %s", e)
        try:
            from orchestrator.context_budget import annotate_outbound_markers
            chat_history = annotate_outbound_markers(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("annotate_outbound_markers failed: %s", e)
        last_turn_age_seconds: float | None = None
        try:
            from utils.local_time import beijing_wall, now_local, time_anchor_line
            last_ts = next(
                (
                    row.get("timestamp")
                    for row in reversed(chat_history or [])
                    if isinstance(row, dict) and row.get("timestamp")
                ),
                None,
            )
            anchor = time_anchor_line(last_message_at=last_ts)
            if last_ts:
                _lw = beijing_wall(last_ts)
                if _lw is not None:
                    _wn = now_local()
                    if getattr(_wn, "tzinfo", None) is not None:
                        _wn = _wn.replace(tzinfo=None)
                    last_turn_age_seconds = max(0.0, (_wn - _lw).total_seconds())
            if isinstance(memory_context, dict):
                memory_context["time_anchor"] = anchor
            elif memory_context:
                memory_context = f"{memory_context}\n\n{anchor}"
            else:
                memory_context = anchor
        except Exception as e:  # noqa: BLE001
            logger.debug("time anchor injection failed: %s", e)
        try:
            from utils.local_time import now_local as _now_local
            from utils.prompt_sanitize import _extract_user_anchor_sentences
            from utils.topic_state import read_topic_config as _read_topic_cfg
            _wn = _now_local()
            _topic_cfg = _read_topic_cfg()
            _same_session_h = max(1, int(_topic_cfg.get("same_session_minutes", 120))) / 60.0
            current_topics = _extract_user_anchor_sentences(
                chat_history,
                current_user_message=user_msg_clean,
                max_age_hours=_same_session_h,
                limit=2,
                now=_wn.replace(tzinfo=None) if getattr(_wn, "tzinfo", None) is not None else _wn,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("_extract_user_anchor_sentences failed: %s", e)
            current_topics = []
        world_info = ""
        wip = self.components.get("world_info")
        if wip:
            try:
                world_info = wip.render()
            except Exception as e:  # noqa: BLE001
                logger.debug("World info render failed: %s", e)
        memory_context = _attach_topic_state(memory_context, topic_snapshot)
        from orchestrator.context_budget import DEFAULT_BUDGET, apply_budget
        budgeted = apply_budget(
            rag_context=rag_context,
            memory_context=memory_context,
            chat_summary=str(chat_summary or ""),
            chat_history=chat_history,
            budget=DEFAULT_BUDGET,
        )
        rag_context = budgeted["rag_context"]
        memory_context = budgeted["memory_context"]
        chat_summary = budgeted["chat_summary"]
        chat_history = budgeted["chat_history"]
        context_lengths = budgeted["lengths"]
        _topic_injected = (
            str(memory_context.get("topic_state_text") or "").strip()
            if isinstance(memory_context, dict)
            else ""
        )
        if _topic_injected:
            context_lengths = dict(context_lengths or {})
            context_lengths["topic_state"] = len(_topic_injected)
        if current_topics:
            if isinstance(memory_context, dict):
                memory_context["current_topics"] = current_topics
            elif isinstance(memory_context, str) and memory_context:
                memory_context = (
                    f"{memory_context}\n[当前话题] {'、'.join(current_topics)}"
                )
            else:
                memory_context = {"current_topics": current_topics}
        session_tail = ""
        hist_len = (
            len(chat_history) if isinstance(chat_history, list) else 0
        )
        if hist_len < 2 and mem is not None:
            try:
                tail_lines: list[str] = []
                if hasattr(mem, "get_cross_session_tail"):
                    tail_lines = mem.get_cross_session_tail(session_id, limit=8, character_id=character_id) or []
                elif hasattr(mem, "structured_memory") and hasattr(
                    mem.structured_memory, "get_cross_session_tail"
                ):
                    tail_lines = mem.structured_memory.get_cross_session_tail(
                        session_id, limit=8, character_id=character_id
                    ) or []
                from orchestrator.context_budget import (
                    SESSION_TAIL_INJECT_MAX_RECENT_MESSAGES,
                    format_session_tail,
                )
                if tail_lines:
                    from utils.prompt_sanitize import scrub_history_rows
                    from utils.reply_mode import REPLY_MODE_IMMERSIVE
                    tail_lines = scrub_history_rows(
                        tail_lines, turn_reply_mode == REPLY_MODE_IMMERSIVE,
                    )
                if hist_len < SESSION_TAIL_INJECT_MAX_RECENT_MESSAGES and tail_lines:
                    session_tail = format_session_tail(tail_lines)
                    if session_tail:
                        context_lengths = dict(context_lengths or {})
                        context_lengths["session_tail"] = len(session_tail)
            except Exception as e:  # noqa: BLE001
                logger.debug("跨会话尾巴注入失败（忽略）: %s", e)
        if session_tail:
            if isinstance(memory_context, dict):
                memory_context["session_tail"] = session_tail
            else:
                memory_context = (
                    f"{memory_context}\n\n{session_tail}".strip()
                    if memory_context
                    else session_tail
                )
        import uuid as _uuid
        ax_turn_id = str(turn_id or _uuid.uuid4().hex[:12])
        ax_reply_id = _uuid.uuid4().hex[:12]
        _card_for_prompt = None
        _persona_svc = self.components.get("persona")
        _card_loader = getattr(_persona_svc, "_load_character_card", None)
        if callable(_card_loader):
            _card_for_prompt = _card_loader(character_id)
        if _card_for_prompt is not None and user_id is not None:
            try:
                from utils import character_overrides
                _card_for_prompt = character_overrides.apply(
                    int(user_id), str(character_id), _card_for_prompt
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("角色私人覆盖合并失败（用原卡）: %s", e)
        system_prompt = self.components["persona"].build_system_prompt(
            emotion_state=emotion_state,
            memory_context=memory_context,
            rag_context=rag_context,
            chat_summary=chat_summary,
            world_info=world_info,
            character_id=character_id,
            user_message=user_msg_clean,
            capability_flags={
                "memory_recall": _memory_recall_available(self.components),
                "voice_enabled": _voice_sending_available(self.components),
                "tools_inline": _tools_inline_available(self.components),
                "files_inline": "[文件：" in (user_msg_clean or ""),
            },
            reply_mode=turn_reply_mode,
            character_card=_card_for_prompt,
        )
        _world_state = world_state_block(user_id, character_id)
        if _world_state:
            system_prompt = (
                f"{system_prompt}\n\n# 她此刻的状态\n{_world_state}"
            )
        if persona_enhancement:
            system_prompt = f"{system_prompt}\n\n{persona_enhancement}"
        affinity_level = self._get_affinity_level(emotion_state)
        llm = current_llm(self.components.get("llm"))
        voice_decision: dict[str, Any] = {}
        tool_results, direct_reply = await self._run_tools_if_needed(
            llm,
            user_msg_clean,
            system_prompt,
            chat_history,
            affinity_level=affinity_level,
            session_key=session_id,
            user_id=user_id,
            turn_id=ax_turn_id,
            character_id=str(character_id or ""),
            llm_deadline=llm_deadline,
            voice_decision=voice_decision,
            voice_mode=voice_mode,
        )
        if tool_results:
            from orchestrator.context_budget import inject_tool_context_before_phi, settle_after_tools
            tool_results = settle_after_tools(tool_results, budget=DEFAULT_BUDGET)
            system_prompt = inject_tool_context_before_phi(system_prompt, tool_results)
            context_lengths = dict(context_lengths or {})
            context_lengths["tool"] = len(str(tool_results))
        try:
            from utils.reply_mode import reply_mode_instruction
            system_prompt = (
                f"{system_prompt}\n\n"
                "# 输出格式（本节优先于角色卡中任何与之冲突的格式要求）\n"
                f"{reply_mode_instruction(turn_reply_mode)}"
            )
            if self._tavern_mode_enabled(user_id):
                from utils.tavern_mode import TAVERN_RULE
                system_prompt = f"{system_prompt}\n\n{TAVERN_RULE}"
            from shisi.vital_signs.vital_prompt import novel_vital_prompt_section
            vital_section = novel_vital_prompt_section(
                session_id, str(character_id or ""), mode=turn_reply_mode,
            )
            if vital_section:
                system_prompt = f"{system_prompt}\n\n{vital_section}"
        except Exception as e:  # noqa: BLE001
            logger.debug("附加回复模式指令失败（忽略）: %s", e)
        try:
            from context.realtime_context import build_realtime_block
            realtime_block = build_realtime_block(
                user_id=user_id,
                character_id=character_id,
                memory=self.components.get("memory"),
            )
            if realtime_block:
                system_prompt = f"{system_prompt}\n\n{realtime_block}"
                logger.debug("实时上下文已注入 system prompt:\n%s", realtime_block)
        except Exception as e:  # noqa: BLE001
            logger.debug("实时上下文注入失败（忽略）: %s", e)
        if voice_mode:
            try:
                from utils.reply_mode import append_voice_mode_rule
                system_prompt = append_voice_mode_rule(system_prompt)
            except Exception as e:  # noqa: BLE001
                logger.debug("语音输出规则注入失败（忽略）: %s", e)
        try:
            _cut = len(system_prompt)
            for _marker in ("# 记忆上下文", "# 对话角色说明", "# 世界与时间", "# 角色知识库"):
                _i = system_prompt.find(_marker)
                if 0 <= _i < _cut:
                    _cut = _i
            _parts = {
                "character": _cut,
                "memory": len(str(memory_context or "")),
                "rag": len(str(rag_context or "")),
                "summary": len(str(chat_summary or "")),
                "world": len(str(world_info or "")),
                "history_msgs": len(chat_history or []) if isinstance(chat_history, list) else 0,
                "total": len(system_prompt),
            }
            if context_lengths:
                _parts.update(context_lengths)
            logger.info(
                "[prompt] total=%d character=%d rag=%d memory=%d summary=%d world=%d hist_msgs=%d",
                _parts["total"], _parts["character"], _parts["rag"], _parts["memory"],
                _parts["summary"], _parts["world"], _parts["history_msgs"],
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("提示词规模埋点失败（忽略）: %s", e)
        if voice_mode:
            logger.info(
                "[voice_prepare] prepare_ms=%d task_ms=%s",
                int((time.perf_counter() - _prepare_t0) * 1000),
                task_ms,
            )
        return {
            "emotion_state": emotion_state,
            "system_prompt": system_prompt,
            "chat_history": chat_history,
            "affinity_level": affinity_level,
            "user_msg_clean": user_msg_clean,
            "direct_reply": direct_reply,
            "chat_round": len(chat_history) if isinstance(chat_history, list) else 0,
            "context_lengths": context_lengths,
            "ax_turn_id": ax_turn_id,
            "ax_reply_id": ax_reply_id,
            "memory_fact_sources": memory_fact_sources,
            "knowledge_snippets": knowledge_snippets,
            "last_turn_age_seconds": last_turn_age_seconds,
            "reply_mode": turn_reply_mode,
            "recent_assistant_messages": recent_assistant_messages,
            "voice_decision": voice_decision,
            "tool_results": tool_results,
        }
    def _enqueue_profile_sync(self, session_id, user_msg, reply, llm, *, character_id="", turn_id=""):
        from tools.builtin.profile_agent_tools import run_profile_sync_agent
        from utils.async_utils import get_shared_loop
        sm = getattr(self.components.get("memory"), "structured_memory", None)
        with self._profile_sync_lock:
            previous = self._profile_sync_tails.get(session_id)
            async def ordered():
                if previous is not None:
                    try:
                        await asyncio.wrap_future(previous)
                    except Exception:
                        logger.warning("前轮画像同步失败，继续本轮更正 session=%s", session_id)
                from orchestrator.session_locks import ProcessSessionLock
                async with ProcessSessionLock(session_id, namespace="profile"):
                    return await asyncio.wait_for(
                        run_profile_sync_agent(llm, session_id, user_msg, reply, sm,
                                               character_id=character_id, turn_id=turn_id),
                        timeout=45,
                    )
            future = asyncio.run_coroutine_threadsafe(ordered(), get_shared_loop())
            self._profile_sync_tails[session_id] = future
        def completed(done):
            with self._profile_sync_lock:
                if self._profile_sync_tails.get(session_id) is done:
                    del self._profile_sync_tails[session_id]
            if not done.cancelled():
                error = done.exception()
                if error:
                    logger.warning("画像同步失败 session=%s: %s", session_id, type(error).__name__)
        future.add_done_callback(completed)
        return future
    def _after_process(
        self,
        user_msg_clean: str,
        reply: str,
        emotion_state: Any,
        session_id: str,
        character_id: str,
        turn_id: str = "",
        reply_id: str = "",
        memory_fact_sources: list | None = None,
        knowledge_snippets: list | None = None,
        user_id: int | None = None,
    ) -> str:
        emotion_tag = emotion_state.primary_emotion.value if emotion_state else ""
        import uuid as _uuid
        ax_turn_id = str(turn_id or _uuid.uuid4().hex[:12])
        ax_reply_id = str(reply_id or _uuid.uuid4().hex[:12])
        mem_kwargs: dict[str, Any] = dict(
            user_msg=user_msg_clean,
            reply=reply,
            session_id=session_id,
            character_id=str(character_id or ""),
            turn_id=ax_turn_id,
        )
        memory = self.components["memory"]
        if hasattr(memory, "after_chat"):
            sig = inspect.signature(memory.after_chat)
            if "emotion" in sig.parameters:
                mem_kwargs["emotion"] = emotion_tag
            elif "emotion_tag" in sig.parameters:
                mem_kwargs["emotion_tag"] = emotion_tag
            if "history_already_written" in sig.parameters:
                mem_kwargs["history_already_written"] = False
            if hasattr(memory, "write_chat_history_sync"):
                try:
                    history_written = memory.write_chat_history_sync(
                        user_msg=user_msg_clean,
                        reply=reply,
                        emotion_tag=emotion_tag,
                        session_id=session_id,
                        character_id=str(character_id or ""),
                        turn_id=ax_turn_id,
                    )
                    if "history_already_written" in sig.parameters:
                        mem_kwargs["history_already_written"] = history_written is True
                except Exception as e:  # noqa: BLE001
                    logger.warning("sync history write failed: %s", e)
            def _run_topic_judge():
                try:
                    from utils import topic_state as _ts
                    _llm = None
                    try:
                        _pipeline = getattr(memory, "_pipeline", None)
                        _resolver = getattr(_pipeline, "_session_llm_resolver", None)
                    except Exception:  # noqa: BLE001
                        _resolver = None
                    if _resolver is not None:
                        try:
                            _llm = _resolver(session_id)
                        except Exception as e:  # noqa: BLE001
                            logger.debug(
                                "topic_state judge per-user llm unavailable: %s", e
                            )
                            _llm = None
                    else:
                        _llm = self.components.get("llm")
                    _ts.run_llm_judge(
                        session_key=session_id,
                        character_id=str(character_id or "default"),
                        user_message=user_msg_clean,
                        assistant_reply=reply if isinstance(reply, str) else "",
                        llm=_llm,
                        timeout=8.0,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.debug("topic_state judge skipped: %s", e)
            def _safe_topic_then_after_chat(**kw):
                _should_judge = False
                try:
                    from utils import topic_state as _ts
                    _result = _ts.update_after_turn(
                        session_key=session_id,
                        character_id=str(character_id or "default"),
                        user_message=user_msg_clean,
                        assistant_reply=reply if isinstance(reply, str) else "",
                        turn_id=ax_turn_id,
                    )
                    _should_judge = bool(_result.get("should_judge"))
                except Exception as e:  # noqa: BLE001
                    logger.debug("topic_state update skipped: %s", e)
                try:
                    memory.after_chat(**kw)
                except Exception as e:  # noqa: BLE001
                    logger.warning("after_chat failed, skipping: %s", e)
                if _should_judge:
                    try:
                        from contextvars import copy_context
                        self._get_topic_judge_executor().submit(
                            copy_context().run, _run_topic_judge
                        )
                    except RuntimeError as e:
                        logger.debug("topic judge 池已关闭: %s", e)
            def _safe_world_apply() -> None:
                if user_id is None or not str(character_id or "").strip():
                    return
                try:
                    from world import service as ws

                    ws.apply_user_message(
                        int(user_id),
                        str(character_id),
                        user_msg_clean,
                        turn_id=ax_turn_id,
                    )
                except Exception as e:  # noqa: BLE001 —— 世界回写失败不阻断回复
                    logger.debug("世界账本回写跳过（忽略）: %s", e)
            try:
                from contextvars import copy_context
                self._get_background_executor().submit(
                    copy_context().run, _safe_topic_then_after_chat, **mem_kwargs
                )
                self._get_background_executor().submit(
                    copy_context().run, _safe_world_apply
                )
            except RuntimeError as e:
                logger.warning("后处理线程池已关闭，改为同步执行: %s", e)
                _safe_topic_then_after_chat(**mem_kwargs)
                _safe_world_apply()
        ase = self.components.get("ase")
        if ase is not None and session_id:
            try:
                from proactive.ase_hub import ASEHub
                if isinstance(ase, ASEHub):
                    ase.on_chat(session_id, user_msg_clean, reply, emotion_state=emotion_state)
                elif hasattr(ase, "on_chat"):
                    ase.on_chat(user_msg_clean, reply, emotion_state=emotion_state)
            except Exception as e:  # noqa: BLE001
                logger.debug("ASE on_chat skipped: %s", e)
        if session_id:
            try:
                from shisi.agent_plane.runtime import append_chat_events
                append_chat_events(
                    session_key=session_id,
                    character_id=str(character_id or ""),
                    turn_id=ax_turn_id,
                    reply_id=ax_reply_id,
                    user_msg=user_msg_clean,
                    reply=reply if isinstance(reply, str) else "",
                    slots={
                        "emotion_tag": str(emotion_tag or ""),
                        "turn_id": ax_turn_id,
                        "memory_fact_sources": list(memory_fact_sources or [])[:12],
                        "knowledge_snippets": list(knowledge_snippets or [])[:8],
                    },
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("ledger turn events failed: %s", e)
            try:
                if user_msg_clean.strip():
                    self._enqueue_profile_sync(
                        session_id, user_msg_clean, reply,
                        current_llm(self.components.get("llm")),
                        character_id=character_id, turn_id=ax_turn_id,
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug("profile_sync_agent schedule failed: %s", e)
        if character_id and emotion_state is not None:
            try:
                from api.deps import deps as _deps
                shisi_reg = getattr(_deps, "shisi_reg", None)
                mapper = getattr(shisi_reg, "affinity_mapper", None)
                if mapper is not None:
                    affection_pts = getattr(emotion_state, "affection_points", 0.0)
                    from shisi.memory.legacy.structured_memory import (
                        StructuredMemory,
                    )
                    aura_user_key = StructuredMemory.user_key_from_session(session_id or "")
                    mapper.sync(
                        character_id=character_id,
                        affection_points=affection_pts,
                        reason=f"emotion:{emotion_tag}",
                        source="chat",
                        user_id=aura_user_key,
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug("Affinity/Stage 同步跳过: %s", e)
        if session_id:
            try:
                from utils.emotion_state import save_emotion_state
                eng = self._get_request_emotion_engine(session_id, character_id)
                snapshot = eng.snapshot() if hasattr(eng, "snapshot") else None
                if snapshot:
                    save_emotion_state(session_id, str(character_id or ""), snapshot)
            except Exception as e:  # noqa: BLE001
                logger.debug("情感状态持久化跳过: %s", e)
            try:
                ase = self.components.get("ase")
                if ase is not None and hasattr(ase, "note_user_interaction"):
                    ase.note_user_interaction(session_id)
            except Exception as e:  # noqa: BLE001
                logger.debug("ASE 交互信号记录跳过: %s", e)
        return emotion_tag
    def _finalize_reply(
        self,
        reply: str,
        character_id: str,
        character_card=None,
        user_msg: str = "",
        session_id: str = "",
        last_turn_age_seconds: float | None = None,
        reply_mode: str | None = None,
        recent_assistant_messages: list[str] | None = None,
    ) -> str:
        from utils.prompt_sanitize import (
            complete_dangling_reply,
            sanitize_reply_text,
            terminal_reply_guard,
        )
        from utils.reply_mode import read_reply_mode
        effective_mode = (
            reply_mode
            if reply_mode in ("immersive", "novel")
            else read_reply_mode(session_id or None, character_id or None)
        )
        if character_card is None:
            loader = getattr(self.components.get("persona"), "_load_character_card", None)
            if is_external_character_id(character_id) and callable(loader):
                character_card = loader(character_id)
        char_name = str(character_card.get("name") or "") if isinstance(character_card, dict) else ""
        reply = terminal_reply_guard(
            reply,
            user_msg=user_msg,
            character_name=char_name,
            last_turn_age_seconds=last_turn_age_seconds,
            reply_mode=effective_mode,
            recent_assistant_messages=recent_assistant_messages,
        )
        try:
            from utils.address_terms import resolve_address, strip_forbidden_vocatives
            _legal, _forbidden = resolve_address(str(session_id or ""), str(character_id or ""))
            if _forbidden:
                reply = strip_forbidden_vocatives(reply, _legal, _forbidden)
        except Exception as _addr_exc:  # noqa: BLE001
            logger.debug("出站称呼剥除失败（忽略）: %s", _addr_exc)
        reply = sanitize_reply_text(reply, character_name=char_name)
        reply = complete_dangling_reply(reply)
        reply = strip_internal_identifiers(reply)
        try:
            from my_character.consistency_checker import (
                detect_hard_violation,
                light_sanitize_hard_violation,
            )
            if detect_hard_violation(reply, char_name):
                reply = sanitize_reply_text(light_sanitize_hard_violation(reply), character_name=char_name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("硬违规检查跳过: %s", exc)
        if not reply:
            from utils.fallback_lines import get_fallback_line
            reply = get_fallback_line(character_id, "empty_reply", effective_mode)
        final = reply
        if effective_mode == "immersive":
            try:
                from utils.humanize_config import read_humanize
                from utils.humanize_typo import maybe_apply_typo
                final = maybe_apply_typo(
                    final, read_humanize(str(session_id or ""), str(character_id or ""))
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("口误应用跳过: %s", exc)
        try:
            import hashlib as _hashlib

            from agent_core import events as _ac_events
            _ac_turn = _ac_events.turn_key()
            _ac_sha = _hashlib.sha256(final.encode("utf-8")).hexdigest()[:16]
            _ac_events.record_event(
                "agent_msg",
                session_key=str(session_id or ""),
                character_id=str(character_id or ""),
                turn_id=_ac_turn,
                source="orchestrator",
                payload={
                    "phase": "final",
                    "reply_len": len(final),
                    "reply_sha256": _ac_sha,
                    "reply_mode": effective_mode,
                },
                dedupe_key=f"agent_msg:final:{_ac_turn}:{_ac_sha}" if _ac_turn else "",
            )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子写绝不改真实行为
            logger.debug("[agent_core][step=hook_final_skipped] %s", _agent_exc)
        return final
    async def _regenerate_action_only_reply(
        self,
        reply: str,
        *,
        request_llm: Any,
        system_prompt: str = "",
        history: list | None = None,
        user_msg: str = "",
        reply_mode: str | None = None,
        session_id: str = "",
    ) -> str:
        from utils.outbound_quality import (
            is_action_only_reply,
            regenerate_action_only_reply,
        )
        if not is_action_only_reply(reply, reply_mode):
            return reply
        logger.info(
            "[quality][gate=action_only] session=%s chars=%d",
            session_id,
            len(str(reply or "")),
        )
        regenerated = await regenerate_action_only_reply(
            request_llm,
            previous_reply=reply,
            user_msg=user_msg,
            system_prompt=system_prompt,
            history=history,
            reply_mode=reply_mode or "immersive",
        )
        logger.info(
            "[quality][step=action_only_regenerated] session=%s chars=%d",
            session_id,
            len(str(regenerated or "")),
        )
        return regenerated
    @request_scoped_llm
    async def process_message(
        self,
        user_msg: str,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = "default",
        emotion_engine: Any | None = None,
        user_llm_config: dict | None = None,
        user_id: int | None = None,
        attachments: list | None = None,
        reply_sender: Callable[[dict[str, Any]], Awaitable[str]] | None = None,
        typing_sender: Callable[[bool], Awaitable[None]] | None = None,
        voice_mode: bool = False,
    ) -> dict[str, Any]:
        voice_mode = bool(voice_mode or message_type == "voice")
        published_reply: str | None = None
        async def publish(text: str, **metadata: Any) -> str:
            nonlocal published_reply
            if reply_sender is None:
                return text
            if published_reply is not None:
                return published_reply
            published_reply = ""
            delivery = asyncio.create_task(reply_sender({"reply": text, "character_id": character_id, **metadata}))
            try:
                accepted = await asyncio.shield(delivery)
                if isinstance(accepted, str):
                    published_reply = accepted
            except asyncio.CancelledError:
                try:
                    accepted = await delivery
                    if isinstance(accepted, str):
                        published_reply = accepted
                except Exception:
                    pass
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("回复发送未确认 session=%s: %s", session_id, exc)
            return published_reply
        _bump_supersede_seq(session_id)
        if not self._initialized:
            return {"reply": await publish("系统初始化中, 请稍候..."), "error": "not_initialized"}
        lock = self._get_session_lock(session_id)
        if not await self._await_session_free(session_id):
            logger.warning(
                "[session] 排队等待超时（>%.0fs），放弃本条 session=%s",
                _SESSION_QUEUE_TIMEOUT, session_id,
            )
            return {"reply": await publish("等下，我还没回完上一条"), "error": "queue_timeout"}
        request_llm = current_llm(self.components.get("llm"))
        async with lock:
            start_time = time.perf_counter()
            llm_deadline = time.monotonic() + TOTAL_TURN_LLM_BUDGET
            user_msg_clean = ""
            ctx: dict[str, Any] = {}
            history_finished = False
            typing_started = False
            try:
                user_msg_clean, _ = self.components["pii"].anonymize(user_msg)
                is_injection, _, _ = self.components["injection"].detect(user_msg_clean)
                if is_injection:
                    user_msg_clean = self.components["injection"].sanitize(user_msg_clean)
                ctx = await self._prepare_context(
                    user_msg_clean,
                    session_id,
                    character_id,
                    emotion_engine=emotion_engine,
                    user_id=user_id,
                    llm_deadline=llm_deadline,
                    voice_mode=voice_mode,
                )
                emotion_state = ctx["emotion_state"]
                system_prompt = ctx["system_prompt"]
                chat_history = ctx["chat_history"]
                rhythm = await self._apply_humanize_rhythm(
                    session_id, user_msg_clean, ctx,
                    typing_capable=typing_sender is not None,
                    character_id=str(character_id or ""),
                )
                if rhythm["superseded"]:
                    logger.info("[humanize][step=superseded] session=%s", session_id)
                    return {"reply": "", "superseded": True}
                if typing_sender is not None and rhythm["typing"]:
                    try:
                        await typing_sender(True)
                        typing_started = True
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("typing start 失败（忽略）: %s", exc)
                if ctx.get("direct_reply"):
                    reply = ctx["direct_reply"]
                else:
                    try:
                        rebuttal_count = self._counter_rebuttal.check_and_increment(
                            user_msg_clean, session_id
                        )
                        if rebuttal_count:
                            from utils.fallback_lines import inject_rebuttal_constraint
                            system_prompt = inject_rebuttal_constraint(
                                system_prompt, rebuttal_count
                            )
                    except Exception as e:  # noqa: BLE001
                        logger.debug("计数反诘检查异常: %s", e)
                    _agent_reply, _agent_ran, _agent_events = "", False, []
                    if not (ctx.get("tool_results") or "").strip() and not attachments:
                        try:
                            _agent_reply, _agent_ran, _agent_events = await self._run_agent_turn(
                                request_llm,
                                query=user_msg_clean,
                                system_prompt=system_prompt,
                                history=chat_history,
                                attachments=attachments,
                                affinity_level=int(ctx.get("affinity_level") or 0),
                                session_key=session_id,
                                user_id=user_id,
                                turn_id=str(ctx.get("ax_turn_id") or ""),
                                character_id=str(character_id or ""),
                                llm_deadline=llm_deadline,
                                voice_decision=ctx.get("voice_decision"),
                                temperature=0.85,
                                max_tokens=2048,
                            )
                        except Exception as _agent_err:  # noqa: BLE001
                            logger.warning(
                                "[agent] 主链工具循环失败，回退单跳 session=%s err=%s",
                                session_id, _agent_err,
                            )
                            _agent_reply, _agent_ran, _agent_events = "", False, []
                    try:
                        if _agent_ran and _agent_reply:
                            reply = _agent_reply
                        else:
                            reply = await asyncio.wait_for(
                                request_llm.chat(
                                    query=user_msg_clean,
                                    system_prompt=system_prompt,
                                    history=chat_history,
                                    temperature=0.85,
                                    max_tokens=2048,
                                    attachments=attachments,
                                ),
                                timeout=min(
                                    MAIN_CHAIN_LLM_TIMEOUT_SECONDS,
                                    remaining_turn_llm_budget(llm_deadline),
                                ),
                            )
                    except asyncio.TimeoutError:
                        logger.warning("LLM 调用超时 (60s), session=%s", session_id)
                        from utils.fallback_lines import get_fallback_line
                        _fb = get_fallback_line(
                            character_id, "timeout",
                            ctx.get("reply_mode") or self._resolve_turn_reply_mode(session_id),
                        )
                        _fb = await publish(_fb)
                        try:
                            memory = self.components.get("memory")
                            if memory and hasattr(memory, "write_chat_history_sync"):
                                memory.write_chat_history_sync(
                                    user_msg=user_msg_clean,
                                    reply=_fb,
                                    session_id=session_id,
                                    character_id=str(character_id or ""),
                                    turn_id=str(ctx.get("ax_turn_id") or ""),
                                )
                                history_finished = True
                        except Exception as e:  # noqa: BLE001
                            logger.debug("timeout history write failed: %s", e)
                        return {
                            "reply": _fb,
                            "error": "timeout",
                        }
                from my_character.consistency_checker import check_and_correct_reply
                character_card = None
                persona_service = self.components.get("persona")
                if is_external_character_id(character_id):
                    card_loader = getattr(persona_service, "_load_character_card", None)
                    if callable(card_loader):
                        character_card = card_loader(character_id)
                    if character_card is not None and user_id is not None:
                        try:
                            from utils import character_overrides
                            character_card = character_overrides.apply(
                                int(user_id), str(character_id), character_card
                            )
                        except Exception as e:  # noqa: BLE001
                            logger.debug("一致性检查角色覆盖合并失败: %s", e)
                reply = await check_and_correct_reply(
                    reply=reply,
                    persona_engine=getattr(persona_service, "engine", None),
                    llm_gateway=request_llm,
                    emotion_state=emotion_state,
                    session_id=session_id,
                    memory=self.components.get("memory"),
                    character_card=character_card,
                    chat_round=len(chat_history) if chat_history else 0,
                )
                reply = await self._regenerate_action_only_reply(
                    reply,
                    request_llm=request_llm,
                    system_prompt=system_prompt,
                    history=chat_history,
                    user_msg=user_msg_clean,
                    reply_mode=ctx.get("reply_mode"),
                    session_id=session_id,
                )
                reply = self._finalize_reply(
                    reply,
                    character_id,
                    character_card,
                    user_msg=user_msg_clean,
                    session_id=session_id,
                    last_turn_age_seconds=ctx.get("last_turn_age_seconds"),
                    reply_mode=ctx.get("reply_mode"),
                    recent_assistant_messages=ctx.get("recent_assistant_messages"),
                )
                voice_audio = None
                voice_mgr = self.components.get("voice")
                explicit_voice = _detect_voice_request(user_msg)
                voice_decision = ctx.get("voice_decision") or {}
                llm_voice = bool(voice_decision.get("requested"))
                if llm_voice and not explicit_voice:
                    llm_voice = _voice_auto_allowed(session_id)
                logger.info(
                    "[voice][step=decision] session=%s explicit=%s llm=%s reason=%s",
                    session_id, explicit_voice, llm_voice,
                    str(voice_decision.get("reason") or "")[:80],
                )
                want_voice_now = explicit_voice or llm_voice
                if want_voice_now and _voice_reply_ready(
                    user_msg, reply, voice_mgr, force=llm_voice
                ):
                    try:
                        from voice.voice_script import to_spoken_script
                        voice_text = to_spoken_script(reply, max_chars=200)
                        voice_emotion = (
                            emotion_state.primary_emotion.value if emotion_state else ""
                        )
                        spec = None
                        cv_mgr = self.components.get("character_voice")
                        if cv_mgr is not None:
                            spec = cv_mgr.resolve_voice_spec(
                                character_id,
                                user_id=str(user_id) if user_id else "",
                            )
                        voice_kwargs = spec.synth_kwargs() if spec else {}
                        if not voice_text:
                            logger.info(
                                "[voice][step=script_empty] session=%s 原文无可朗读内容",
                                session_id,
                            )
                        else:
                            voice_audio = await voice_mgr.synthesize(
                                voice_text, emotion=voice_emotion, **voice_kwargs,
                            )
                        if voice_audio:
                            logger.info(
                                "[voice][step=synthesized] bytes=%d fmt=%s engine=%s emotion=%s",
                                len(voice_audio), voice_audio.fmt,
                                voice_mgr.current_engine, voice_emotion,
                            )
                        elif voice_text:
                            logger.warning("语音合成返回空, engine=%s", voice_mgr.current_engine)
                    except Exception as e:
                        logger.warning("语音合成失败: %s", e)
                if voice_audio:
                    logger.info(
                        "[voice][step=voice_only] session=%s chars=%d",
                        session_id, len(reply),
                    )
                else:
                    reply = await publish(
                        reply,
                        emotion=emotion_state.to_dict() if emotion_state else None,
                    )
                _ = self._after_process(
                    user_msg_clean,
                    reply,
                    emotion_state,
                    session_id,
                    character_id,
                    turn_id=str(ctx.get("ax_turn_id") or ""),
                    reply_id=str(ctx.get("ax_reply_id") or ""),
                    memory_fact_sources=ctx.get("memory_fact_sources"),
                    knowledge_snippets=ctx.get("knowledge_snippets"),
                    user_id=user_id,
                )
                history_finished = True
                process_time = time.perf_counter() - start_time
                result: dict[str, Any] = {
                    "reply": reply,
                    "emotion": emotion_state.to_dict() if emotion_state else None,
                    "process_time": round(process_time, 3),
                }
                if voice_audio:
                    from voice.audio_result import voice_result_payload
                    result["voice"] = voice_result_payload(voice_audio)
                    result["voice_duration_ms"] = min(60000, max(1500, len(reply) * 180))
                    result["voice_only"] = True
                return result
            except asyncio.CancelledError:
                if user_msg_clean and not history_finished:
                    memory = self.components.get("memory")
                    writer = getattr(memory, "write_chat_history_sync", None)
                    if writer is not None:
                        writer(user_msg=user_msg_clean, reply=published_reply or "",
                               session_id=session_id, character_id=character_id,
                               turn_id=str(ctx.get("ax_turn_id") or ""))
                raise
            except Exception:
                logger.exception("消息处理异常")
                from utils.fallback_lines import get_fallback_line
                _err_fb = await publish(get_fallback_line(
                    character_id, "exception",
                    ctx.get("reply_mode") or self._resolve_turn_reply_mode(session_id),
                ))
                try:
                    memory = self.components.get("memory")
                    if user_msg_clean and not history_finished and memory and hasattr(memory, "write_chat_history_sync"):
                        memory.write_chat_history_sync(
                            user_msg=user_msg_clean,
                            reply=_err_fb,
                            session_id=session_id,
                            character_id=str(character_id or ""),
                            turn_id=str(ctx.get("ax_turn_id") or ""),
                        )
                except Exception:  # noqa: BLE001
                    pass
                return {"reply": _err_fb, "error": "internal_error"}
            finally:
                if typing_started and typing_sender is not None:
                    try:
                        await typing_sender(False)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("typing stop 失败（忽略）: %s", exc)
    async def _apply_humanize_rhythm(
        self, session_id: str, user_msg: str, ctx: dict[str, Any],
        *, typing_capable: bool = False, character_id: str = "",
    ) -> dict[str, Any]:
        out: dict[str, Any] = {"superseded": False, "delay_ms": 0, "typing": False}
        try:
            from utils.humanize_config import read_humanize
            from utils.humanize_read_delay import compute_read_delay_ms
            cfg = read_humanize(str(session_id or ""), str(character_id or ""))
            typing_on = bool(typing_capable and cfg.typing_enabled)
            out["typing"] = typing_on
            if not cfg.read_delay_enabled:
                return out
            idle_ms = _history_idle_ms(ctx.get("chat_history"))
            delay_ms = compute_read_delay_ms(
                idle_ms,
                user_msg,
                cfg,
                typing_available=typing_on,
            )
            out["delay_ms"] = int(delay_ms)
            if delay_ms <= 0:
                return out
            baseline = _supersede_seq(session_id)
            await asyncio.sleep(delay_ms / 1000.0)
            if _supersede_seq(session_id) > baseline:
                out["superseded"] = True
            logger.info(
                "[humanize][step=read_delay] session=%s delay_ms=%d idle_ms=%s superseded=%s",
                session_id, delay_ms, idle_ms, out["superseded"],
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("拟人节奏应用失败（放行）: %s", e)
        return out
    def health_check(self) -> dict[str, Any]:
        results = {}
        all_ok = True
        for name, component in self.components.items():
            if hasattr(component, "health_check"):
                try:
                    status = component.health_check()
                    results[name] = status
                    if not _is_healthy(status):
                        all_ok = False
                except Exception:
                    logger.exception("组件健康检查异常: %s", name)
                    results[name] = {"error": "component_check_failed"}
                    all_ok = False
            else:
                results[name] = "no check"
        return {"healthy": all_ok, "components": results}
    async def test_voice_pipeline(self, text: str = "你好呀，今天天气真不错") -> dict[str, Any]:
        voice_mgr = self.components.get("voice")
        if not voice_mgr:
            return {"ok": False, "error": "voice_mgr not found"}
        if not voice_mgr.enabled:
            return {"ok": False, "error": "voice disabled"}
        result = {"ok": False, "timing": {}}
        import time as _time
        t0 = _time.perf_counter()
        detected = _detect_voice_request(text)
        result["detection"] = {"triggered": detected, "text": text, "latency_ms": round((_time.perf_counter() - t0) * 1000)}
        t0 = _time.perf_counter()
        try:
            audio = await voice_mgr.synthesize(text[:50])
            result["synthesis"] = {
                "success": audio is not None,
                "bytes": len(audio) if audio else 0,
                "engine": voice_mgr.current_engine,
                "latency_ms": round((_time.perf_counter() - t0) * 1000),
            }
            if audio:
                result["ok"] = True
        except Exception as e:
            result["synthesis"] = {"success": False, "error": str(e)}
        return result
