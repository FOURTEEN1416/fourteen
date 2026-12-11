from __future__ import annotations

import concurrent.futures
import logging
import re
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from shisi.config import get_config
from shisi.core.conversation_turn import HISTORY_RECENT_LIMIT
from utils.local_time import now_local

from ._legacy_diary_summarizer import DiarySummarizer
from ._legacy_episodic_memory import EpisodicMemory
from ._legacy_importance_scorer import ImportanceScorer
from ._legacy_working_memory import WorkingMemory
from .conflict_detector import ConflictDetector
from .conversation_summarizer import ConversationSummarizer
from .fact_extractor import FactExtractor
from .forgetting_manager import ForgettingManager
from .reflection_engine import ReflectionEngine
from .semantic_memory import SemanticMemory
from .structured_memory import StructuredMemory
from .vector_memory import VectorMemory

logger = logging.getLogger("memory_pipeline")
PERFUNCTORY_WORDS = ("没事", "我没事", "我很好", "还行", "还好", "无所谓", "算了")
EMOTION_KEYWORDS = (
    "难过", "伤心", "开心", "生气", "孤独", "寂寞", "怕", "害怕",
    "想", "想念", "爱", "讨厌", "焦虑", "烦躁", "崩溃", "绝望",
    "委屈", "心疼", "感动", "幸福",
)
LATE_NIGHT_EMOTION_WORDS = ("怕", "想", "孤独", "难过", "寂寞", "睡不着", "失眠", "崩溃")
_SYSTEM_ERROR_REPLIES = frozenset({
    "抱歉，处理超时，请稍后重试",
    "（处理消息时出现异常, 请稍后重试）",
    "（生成回复时出现异常, 请稍后重试）",
    "系统初始化中, 请稍候...",
    "等下，我还没回完上一条",
})
_SYSTEM_ERROR_MARKERS = (
    "处理超时",
    "消息处理异常",
    "处理消息时出现异常",
)
def _is_system_error_reply(reply: str) -> bool:
    try:
        from utils.fallback_lines import is_system_fallback_line
        return is_system_fallback_line(reply)
    except Exception:  # noqa: BLE001
        text = (reply or "").strip()
        if not text:
            return True
        return text in _SYSTEM_ERROR_REPLIES or any(m in text for m in _SYSTEM_ERROR_MARKERS)
def _is_raw_machine_sentinel(reply: str) -> bool:
    try:
        from utils.fallback_lines import is_machine_sentinel_line
        return is_machine_sentinel_line(reply)
    except Exception:  # noqa: BLE001
        text = (reply or "").strip()
        if not text:
            return True
        return text in _SYSTEM_ERROR_REPLIES or any(m in text for m in _SYSTEM_ERROR_MARKERS)
LATE_NIGHT_START_HOUR = 23
LATE_NIGHT_END_HOUR = 5
@dataclass
class MemoryConfig:
    working_limit: int = 20
    episodic_archive_trigger: int = 20
    retrieval_timeout: float = 1.0
    importance_threshold: float = 0.3
    forgetting_days: int = 30
    cache_size: int = 100
    fact_extract_interval: int = 5
    fact_min_confidence: float = 0.2
    conflict_similarity_threshold: float = 0.3
    extraction_enabled: bool = True
    fact_dedup_similarity: float = 0.85
    short_term_retention_hours: int = 24
    long_term_threshold: int = 5
def _user_key_from_session(session_id: str) -> str:
    return StructuredMemory.user_key_from_session(session_id)
DURABLE_ANCHOR_LIMIT = 3
DECAY_WRITEBACK_FLOOR = 0.35
DECAY_WRITEBACK_MAX_ROWS = 500
_DURABLE_ENV_NOUNS = (
    "空调", "暖气", "地暖", "壁挂炉", "电热毯", "风扇", "加湿器", "除湿机",
    "冰箱", "洗衣机", "烘干机", "热水器", "微波炉", "电磁炉", "路由器",
    "宽带", "wifi", "网络",
    "电梯", "楼梯", "热水",
    "宿舍", "寝室", "教室", "图书馆", "出租屋", "出租房", "合租", "公寓",
    "小区", "宿舍楼", "学校", "校园", "校区", "教学楼",
    "室友", "舍友",
    "家里", "家中", "我家", "家在", "老家", "房间", "卧室", "厨房", "阳台",
    "院子",
    "人间",
    "云南", "昆明", "东北", "北方", "南方", "江南", "高原", "海边", "山区",
    "城市",
)
_DURABLE_ASSERTION_RE = re.compile(
    r"没有|没装|没配|没得|不配|不允许|停了|坏了|没[一-龥]"
    r"|住在|家在|来自|位于|在[一-龥]{0,4}(?:学校|宿舍|寝室|教室|家)"
    r"|在[一二三四五六七八九十0-9]{1,3}(?:楼|层|栋|号|单元)"
    r"|住[一二三四五六七八九十0-9]{1,3}(?:楼|层|人间|人房)"
    r"|家里有|宿舍有|寝室有|房间有|楼里有|我们有|装了|买了"
)
_DURABLE_TRANSIENT_RE = re.compile(
    r"今天|今晚|现在|刚才|刚刚|这会儿|这会|马上|待会|等下|这周|这星期|这个月|这月"
    r"|昨天|昨晚|昨夜|前天"
)
_DURABLE_QUESTION_RE = re.compile(r"[？?]|开没开|有没有|是不是|好不好|要不要|吗\s*$")
def is_durable_env_fact(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return False
    low = s.lower()
    if not any(noun in low for noun in _DURABLE_ENV_NOUNS):
        return False
    if not _DURABLE_ASSERTION_RE.search(s):
        return False
    if _DURABLE_TRANSIENT_RE.search(s):
        return False
    return not _DURABLE_QUESTION_RE.search(s)
def _fact_age_days(updated_at: Any, now: datetime | None = None) -> float:
    ref = now if now is not None else datetime.now(tz=timezone.utc)
    if not isinstance(updated_at, str) or not updated_at.strip():
        return 0.0
    try:
        parsed = datetime.fromisoformat(updated_at.strip().replace("Z", "+00:00"))
    except ValueError:
        logger.debug("updated_at 无法解析，按 0 天龄处理: %r", updated_at)
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (ref - parsed).total_seconds() / 86400)
def _load_shisi_memory_config() -> dict:
    defaults = {
        "working_memory_capacity": 20,
        "short_term_retention_hours": 24,
        "long_term_threshold": 5,
        "similarity_threshold": 0.85,
        "extraction_enabled": True,
    }
    try:
        mem = get_config("memory") or {}
        if not isinstance(mem, dict):
            return defaults
        return {k: mem.get(k, v) for k, v in defaults.items()}
    except Exception:  # noqa: BLE001
        return defaults
class MemoryPipeline:
    def __init__(
        self,
        vector_memory=None,
        structured_memory=None,
        fact_extractor: FactExtractor | None = None,
        diary_summarizer: DiarySummarizer | None = None,
        emotion_engine: Any | None = None,
        llm_gateway: Any | None = None,
        working_limit: int = 20,
        retrieval_timeout: float = 1.0,
        forgetting_model: str = "exponential",
        lambda_low: float = 0.1,
        lambda_high: float = 0.01,
        conflict_similarity_threshold: float = 0.3,
        fact_extract_interval: int = 5,
    ):
        _mem_cfg = _load_shisi_memory_config()
        _wl = int(_mem_cfg.get("working_memory_capacity", working_limit) or working_limit)
        if working_limit != 20:
            _wl = working_limit
        _fei = int(_mem_cfg.get("long_term_threshold", fact_extract_interval) or fact_extract_interval)
        if fact_extract_interval != 5:
            _fei = fact_extract_interval
        self._config = MemoryConfig(
            working_limit=_wl,
            retrieval_timeout=retrieval_timeout,
            fact_extract_interval=_fei,
            extraction_enabled=bool(_mem_cfg.get("extraction_enabled", True)),
            fact_dedup_similarity=float(_mem_cfg.get("similarity_threshold", 0.85) or 0.85),
            short_term_retention_hours=int(_mem_cfg.get("short_term_retention_hours", 24) or 24),
            long_term_threshold=_fei,
        )
        working_limit = _wl
        fact_extract_interval = _fei
        if vector_memory is None:
            vector_memory = VectorMemory()
        if structured_memory is None:
            structured_memory = StructuredMemory()
        self.vm = vector_memory
        self.sm = structured_memory
        invalidator = getattr(self.vm, "invalidate_fact_derivatives", None)
        if invalidator is not None:
            self.sm._derived_memory_invalidator = invalidator
        self._llm = llm_gateway
        self._session_llm_resolver = None
        self._archive_lock = threading.Lock()
        self.working = WorkingMemory(limit=working_limit)
        self.episodic = EpisodicMemory(self.vm, self.sm)
        self.semantic = SemanticMemory(self.vm, self.sm)
        from utils.llm_bridge import to_sync_callable
        llm_callable = to_sync_callable(self._llm, cacheable=True)
        self.fe = fact_extractor or FactExtractor(llm_func=llm_callable)
        self.ds = diary_summarizer or DiarySummarizer(
            llm_func=llm_callable,
            structured_memory=self.sm,
        )
        self.emotion = emotion_engine
        self.scorer = ImportanceScorer()
        self.forgetting = ForgettingManager(lambda_low, lambda_high)
        self.conflict_detector = ConflictDetector(
            self.semantic, conflict_similarity_threshold
        )
        self.reflection = ReflectionEngine(
            llm_func=llm_callable,
            vector_memory=self.vm,
            structured_memory=self.sm,
            reflection_interval=max(1, fact_extract_interval * 2),
        )
        _summary_db = getattr(self.sm, "db_path", None)
        self.summarizer = ConversationSummarizer(
            llm_gateway,
            cache_db_path=_summary_db if isinstance(_summary_db, str) else None,
        )
        try:
            if hasattr(self.sm, "migrate_legacy_isolation_keys"):
                self.sm.migrate_legacy_isolation_keys()
        except Exception as e:  # noqa: BLE001
            logger.warning("isolation key migration skipped: %s", e)
        self._forgetting_model = forgetting_model
        if forgetting_model not in ("exponential", "threshold"):
            logger.warning(
                "Unknown forgetting_model '%s', fallback to 'exponential'",
                forgetting_model,
            )
            self._forgetting_model = "exponential"
        self._session_id: str = ""
        self._last_daily_summary: str | None = ""
        self._chat_count_since_extract: dict[tuple[str, str], int] = {}
        self._chat_count_lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="memory_pipeline"
        )
        logger.info(
            "MemoryPipeline initialized (forgetting=%s, working_limit=%d)",
            self._forgetting_model, working_limit,
        )
        self.ds.load_summaries_from_db()
    @property
    def session_id(self) -> str:
        if not self._session_id:
            self._session_id = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        return self._session_id
    @staticmethod
    def _is_late_night(timestamp: datetime) -> bool:
        hour = timestamp.hour
        return hour >= LATE_NIGHT_START_HOUR or hour <= LATE_NIGHT_END_HOUR
    def should_store_as_fact(self, message: str, timestamp: datetime) -> bool:
        if not message:
            return False
        has_perfunctory = any(w in message for w in PERFUNCTORY_WORDS)
        has_emotion = any(w in message for w in EMOTION_KEYWORDS)
        if has_perfunctory and not has_emotion:
            logger.debug("Skipping fact storage (perfunctory): %s", message[:30])
            return False
        if self._is_late_night(timestamp):
            has_late_night_emotion = any(
                w in message for w in LATE_NIGHT_EMOTION_WORDS
            )
            if has_late_night_emotion:
                logger.debug(
                    "Late-night emotion detected, force store: %s", message[:30]
                )
                return True
        return True
    def write_chat_history_sync(
        self,
        user_msg: str,
        reply: str,
        emotion_tag: str = "",
        session_id: str = "",
        character_id: str = "",
        turn_id: str = "",
        importance: float = 0.0,
        channel: str = "",
    ) -> bool:
        from uuid import uuid4
        effective_session = session_id or self.session_id
        turn_id = turn_id or uuid4().hex
        stored_reply = "" if _is_raw_machine_sentinel(reply) else reply
        if stored_reply:
            from utils.prompt_sanitize import strip_time_prefixes
            stored_reply = strip_time_prefixes(stored_reply)
        try:
            stored = self.sm.add_chat_turn(
                user_msg, stored_reply, session_id=effective_session,
                emotion_tag=emotion_tag, character_id=character_id,
                user_key=_user_key_from_session(effective_session), turn_id=turn_id,
                importance=importance, channel=channel,
            )
            if not stored:
                return False
            for role, text in (("user", user_msg), ("assistant", stored_reply)):
                if text:
                    self.working.add(role, text, emotion_tag, importance, session_id=effective_session,
                                     character_id=character_id, turn_id=turn_id)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("write_chat_history_sync failed: %s", e)
            return False
    def record_outbound_message(
        self,
        message: str,
        session_id: str = "",
        emotion_tag: str = "",
        character_id: str = "",
        channel: str = "",
        importance: float = 0.0,
        turn_id: str = "",
    ) -> bool:
        text = str(message or "").strip()
        effective_session = session_id or self.session_id
        if not text or not effective_session or _is_raw_machine_sentinel(text):
            return False
        from utils.prompt_sanitize import strip_time_prefixes
        text = strip_time_prefixes(text)
        if not text:
            return False
        common = dict(
            character_id=str(character_id or ""),
            user_key=_user_key_from_session(effective_session),
            turn_id=str(turn_id or ""),
            importance=float(importance or 0.0),
            channel=str(channel or ""),
        )
        try:
            self.sm.add_chat(
                "assistant", text, emotion_tag=emotion_tag,
                session_id=effective_session, **common,
            )
            self.working.add(
                "assistant", text, emotion_tag, importance,
                session_id=effective_session, character_id=character_id, turn_id=turn_id,
            )
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("record_outbound_message failed: %s", e)
            return False
    def after_chat(
        self,
        user_msg: str,
        reply: str,
        emotion_tag: str = "",
        session_id: str = "",
        history_already_written: bool = False,
        character_id: str = "",
        turn_id: str = "",
        channel: str = "",
    ) -> dict[str, Any]:
        effective_session = session_id or self.session_id
        user_key = _user_key_from_session(effective_session)
        result = {
            "stored_chat": False,
            "stored_vector": False,
            "facts_extracted": 0,
            "conflicts_detected": 0,
            "archived": False,
            "emotion_updated": False,
        }
        importance = self.scorer.score(user_msg, emotion_tag)
        local_now = now_local()
        try:
            if self._is_late_night(local_now):
                has_late_night_emotion = any(
                    w in user_msg for w in LATE_NIGHT_EMOTION_WORDS
                )
                if has_late_night_emotion:
                    importance = min(1.0, importance + 0.3)
                    logger.debug(
                        "Late-night emotion importance boost: %s", user_msg[:30]
                    )
        except Exception as e:  # noqa: BLE001
            logger.debug("Late-night importance boost failed: %s", e)
        store_assistant = bool(reply) and not _is_raw_machine_sentinel(reply)
        result["stored_chat"] = history_already_written or self.write_chat_history_sync(
            user_msg, reply, emotion_tag=emotion_tag, session_id=effective_session,
            character_id=character_id, turn_id=turn_id, importance=importance, channel=channel,
        )
        if not result["stored_chat"]:
            return result
        if store_assistant:
            try:
                result["stored_vector"] = bool(self.vm.store_chat_sync(user_msg, reply, {
                    "emotion": emotion_tag, "session_id": effective_session, "user_key": user_key,
                    "character_id": character_id, "turn_id": turn_id, "importance": importance,
                }))
            except Exception as e:  # noqa: BLE001
                logger.warning("Chat vector write failed: %s", e)
        extraction_key = (effective_session, character_id)
        with self._chat_count_lock:
            count = self._chat_count_since_extract.get(extraction_key, 0) + 1
            needs_extraction = count >= self._config.fact_extract_interval
            self._chat_count_since_extract[extraction_key] = 0 if needs_extraction else count
        if not needs_extraction:
            pending_turns = self.sm.extraction_pending_turns(effective_session, character_id)
            needs_extraction = pending_turns >= self._config.fact_extract_interval
            if needs_extraction:
                with self._chat_count_lock:
                    self._chat_count_since_extract[extraction_key] = 0
        if needs_extraction:
            from contextvars import copy_context
            self._executor.submit(copy_context().run, self._do_fact_extraction, effective_session, character_id)
            result["facts_extracted"] = 0
        if emotion_tag:
            try:
                self.vm.store_emotion_log_sync(
                    emotion_tag, importance, trigger="chat"
                )
                result["emotion_updated"] = True
            except Exception as e:  # noqa: BLE001
                logger.warning("Emotion log failed: %s", e)
        if self.working.should_archive(
            self._config.episodic_archive_trigger, session_id=effective_session, character_id=character_id,
        ):
            result["archived"] = self._archive_working_memory(session_id=effective_session, character_id=character_id)
        return result
    @staticmethod
    def _norm_fact_key(text: str) -> str:
        return "".join(str(text or "").lower().split()).rstrip("。.!！?？")
    def _anchor_durable_facts(self, context: dict[str, Any], uk: str) -> None:
        try:
            rows = self.sm.get_facts(min_confidence=0.3, user_key=uk, limit=200)
        except Exception as e:  # noqa: BLE001
            logger.debug("Durable fact anchor load failed: %s", e)
            return
        if not rows:
            return
        injected_keys = {
            self._norm_fact_key(str(f)) for f in context["facts"] if f
        }
        picked: list[dict[str, Any]] = []
        for r in rows:
            text = str(r.get("fact") or "").strip()
            if not text or not is_durable_env_fact(text):
                continue
            if self._norm_fact_key(text) in injected_keys:
                continue
            picked.append(r)
        if not picked:
            return
        picked.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
        picked.sort(key=lambda r: -(float(r.get("confidence") or 0.0)))
        for r in picked[:DURABLE_ANCHOR_LIMIT]:
            text = str(r.get("fact") or "").strip()
            context["semantic"].append(dict(r))
            context["facts"].append(text)
            context["fact_provenance"].append(
                {"fact": text, "fact_id": r.get("id"), "recall": "durable_anchor"}
            )
    def _row_decay_weight(self, row: Any) -> float:
        try:
            return self.forgetting.retrieval_weight(
                float(row.get("confidence") or 0.0),
                _fact_age_days(row.get("updated_at")),
                int(row.get("access_count") or 0),
            )
        except Exception:  # noqa: BLE001
            return 0.0
    def _merge_fact_recalls(
        self,
        *,
        structured: list[Any],
        vector: list[Any],
        user_key: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        merged: list[dict[str, Any]] = []
        provenance: list[dict[str, Any]] = []
        index_by_id: dict[int, int] = {}
        index_by_key: dict[str, int] = {}
        def _remember(text: str, fact_id: int | None, path: str, base: dict | None = None) -> None:
            key = self._norm_fact_key(text)
            if not key:
                return
            hit_id = int(fact_id) if fact_id is not None else None
            pos = index_by_id.get(hit_id) if hit_id is not None else index_by_key.get(key)
            if pos is None:
                row: dict[str, Any] = dict(base or {})
                row.update({"fact": text, "id": hit_id if hit_id is not None else 0})
                pos = len(merged)
                merged.append(row)
                provenance.append({"fact": text, "fact_id": hit_id, "recall": path})
                index_by_key[key] = pos
                if hit_id is not None:
                    index_by_id[hit_id] = pos
                return
            existing = provenance[pos]
            if existing["recall"] != path:
                existing["recall"] = "both"
            if existing.get("fact_id") is None and hit_id is not None:
                existing["fact_id"] = hit_id
                index_by_id[hit_id] = pos
                merged[pos]["id"] = hit_id
        kw_rows: list[dict[str, Any]] = []
        for row in structured or []:
            if not isinstance(row, dict):
                continue
            text = str(row.get("fact") or row.get("content") or "").strip()
            if not text:
                continue
            kw_rows.append(row)
        kw_rows.sort(key=self._row_decay_weight, reverse=True)
        for row in kw_rows:
            text = str(row.get("fact") or row.get("content") or "").strip()
            raw_id = row.get("id")
            _remember(
                text,
                int(raw_id) if raw_id is not None else None,
                "keyword",
                base=row,
            )
        vec_hits: list[tuple[str, int]] = []
        for item in vector or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("content") or item.get("fact") or "").strip()
            if not text:
                continue
            try:
                fact_id = self.sm.find_active_fact_id(text, user_key)
            except Exception as e:  # noqa: BLE001
                logger.debug("向量召回主库复核失败，按不可信丢弃: %s", e)
                continue
            if fact_id is None:
                continue
            vec_hits.append((text, fact_id))
        vec_hits = self._reorder_vec_hits_by_decay_weight(vec_hits, user_key)
        for text, fact_id in vec_hits:
            _remember(text, fact_id, "vector")
        return merged, provenance
    def _reorder_vec_hits_by_decay_weight(
        self, vec_hits: list[tuple[str, int]], user_key: str
    ) -> list[tuple[str, int]]:
        fetch = getattr(self.sm, "get_facts_by_ids", None)
        if not vec_hits or fetch is None:
            return vec_hits
        try:
            rows = fetch([fid for _, fid in vec_hits], user_key=user_key)
        except Exception as e:  # noqa: BLE001
            logger.debug("向量路权重回读失败，保持喂入序: %s", e)
            return vec_hits
        weight_by_id = {int(r["id"]): self._row_decay_weight(r) for r in rows}
        return sorted(
            vec_hits,
            key=lambda h: weight_by_id.get(int(h[1]), 0.0),
            reverse=True,
        )
    def retrieve_context(
        self,
        query: str,
        session_id: str = "",
        top_k: int = 5,
        character_id: str = "",
    ) -> dict[str, Any]:
        session_id = str(session_id or "").strip()
        uk = _user_key_from_session(session_id) if session_id else ""
        context = {  # type: ignore[var-annotated]
            "working": [],
            "episodic": [],
            "semantic": [],
            "facts": [],
            "reflections": [],
            "fact_provenance": [],
        }
        if not session_id:
            return context
        try:
            if session_id:
                context["working"] = self._load_session_history(session_id, limit=10, character_id=character_id)
            else:
                context["working"] = []
        except Exception as e:  # noqa: BLE001
            logger.debug("Working memory retrieve failed: %s", e)
            context["working"] = []
        start_episodic = time.perf_counter()
        try:
            episodic_results = self.episodic.search(
                query, top_k=top_k, session_id=session_id, character_id=character_id
            )
            context["episodic"] = episodic_results
        except Exception as e:  # noqa: BLE001
            logger.warning("Episodic retrieval failed, degraded: %s", e)
        elapsed_episodic = time.perf_counter() - start_episodic
        start_semantic = time.perf_counter()
        try:
            semantic_results = self.semantic.search(
                query,
                top_k=top_k,
                user_key=uk,
            )
            merged_facts, provenance = self._merge_fact_recalls(
                structured=semantic_results.get("structured", []),
                vector=semantic_results.get("vector", []),
                user_key=uk,
            )
            context["semantic"] = merged_facts
            context["facts"] = [f.get("fact", "") for f in merged_facts if f.get("fact")]
            context["fact_provenance"] = provenance
        except Exception as e:  # noqa: BLE001
            logger.warning("Semantic retrieval failed, degraded: %s", e)
        elapsed_semantic = time.perf_counter() - start_semantic
        if elapsed_episodic > self._config.retrieval_timeout:
            logger.warning(
                "Episodic retrieval slow (%.2fs > %.1fs)",
                elapsed_episodic, self._config.retrieval_timeout,
            )
        if elapsed_semantic > self._config.retrieval_timeout:
            logger.warning(
                "Semantic retrieval slow (%.2fs > %.1fs), facts may be degraded",
                elapsed_semantic, self._config.retrieval_timeout,
            )
        if not context["facts"] and session_id:
            try:
                facts = self.sm.get_facts(min_confidence=0.3, user_key=uk, limit=top_k)
                context["semantic"] = [
                    {"fact": f["fact"], "id": f.get("id", 0)} for f in facts[:top_k]
                ]
                context["facts"] = [f["fact"] for f in facts[:top_k]]
                context["fact_provenance"] = [
                    {"fact": f["fact"], "fact_id": f.get("id"), "recall": "recent_fallback"}
                    for f in facts[:top_k]
                ]
            except Exception as e:  # noqa: BLE001
                logger.debug("Structured fact fallback failed: %s", e)
        if uk:
            self._anchor_durable_facts(context, uk)
        try:
            context["reflections"] = self.reflection.get_insights(
                query=query, top_k=3, session_id=session_id, character_id=character_id
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("Failed to get reflections: %s", e)
            context["reflections"] = []
        return context
    def get_recent_context(self, n: int = 3, session_id: str = "", character_id: str = "") -> str:
        sess = session_id or self.working.session_id
        recent = self._load_session_history(sess, limit=max(n, 6), character_id=character_id)[-n:] if sess else []
        return "\n".join(
            f"{m.get('role', '?')}: {m.get('content', '')}" for m in recent
        )
    def daily_maintenance(self) -> str | None:
        try:
            self._apply_forgetting()
            self._decay_writeback()
            from datetime import timedelta

            from utils.llm_bridge import request_llm
            day = now_local() - timedelta(days=1)
            date_str = day.strftime("%Y-%m-%d")
            day_chats = self.sm.get_chats_for_day(day)
            buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for c in day_chats:
                sid = str(c.get("session_id") or "")
                cid = str(c.get("character_id") or "")
                if sid:
                    buckets.setdefault((sid, cid), []).append(c)
            last_summary = None
            for (sid, cid), chats in buckets.items():
                try:
                    selected = self._session_llm_resolver(sid) if self._session_llm_resolver else self._llm
                except Exception:
                    logger.warning("日记账号模型不可用，跳过该账号而不影响其他用户 session=%s", sid)
                    continue
                token = request_llm.set(selected)
                try:
                    summary = self.ds.summarize_day(chats)
                    diary_key = f"{sid}|{cid or 'unknown'}|{date_str}"
                    self.ds.save_summary(diary_key, summary)
                    last_summary = summary
                finally:
                    request_llm.reset(token)
            self._last_daily_summary = last_summary
            self._cleanup_low_confidence_facts()
            for _name in (
                "purge_expired_recycle_bin",
                "prune_deletion_watermarks",
                "dedupe_exact_facts",
            ):
                _fn = getattr(self.sm, _name, None)
                if not callable(_fn):
                    continue
                try:
                    _receipt = _fn() or {}
                    if _receipt.get("deleted") or _receipt.get("pruned"):
                        logger.info("生命周期维护 %s: %s", _name, _receipt)
                except Exception as e:  # noqa: BLE001
                    logger.warning("生命周期维护 %s 失败: %s", _name, e)
            swept = self.sweep_extraction_backlog()
            if swept:
                logger.info("Daily maintenance resumed extraction backlog for %d pair(s)", swept)
            logger.info("Daily maintenance complete: %s", date_str)
            return last_summary
        except Exception as e:  # noqa: BLE001
            logger.error("Daily maintenance failed: %s", e)
            return None
    def get_chat_context(
        self,
        session_id: str = "",
        keep_recent: int = HISTORY_RECENT_LIMIT,
        character_id: str = "",
        summarize: bool = True,
    ):
        sess = session_id or self.working.session_id
        messages = self._load_session_history(sess, limit=max(90, keep_recent + 40), character_id=character_id)
        if not messages:
            return [], ""
        if not summarize:
            return messages[-keep_recent:], ""
        return self.summarizer.get_chat_context(
            messages,
            session_id=sess,
            keep_recent=keep_recent,
            character_id=character_id,
        )
    def get_cross_session_tail(self, session_id: str = "", limit: int = 8, character_id: str = "") -> list[str]:
        sess = session_id or self.working.session_id
        sm = self.sm
        if sm is None or not hasattr(sm, "get_cross_session_tail"):
            return []
        try:
            return sm.get_cross_session_tail(sess, limit=limit, character_id=character_id) or []
        except Exception as e:  # noqa: BLE001
            logger.debug("get_cross_session_tail failed: %s", e)
            return []
    def _load_session_history(
        self, session_id: str, limit: int, character_id: str = ""
    ) -> list[dict[str, Any]]:
        if not session_id:
            return []
        try:
            if character_id:
                rows = self.sm.get_chats_by_session_limit(
                    session_id, limit, character_id=character_id,
                )
            else:
                rows = self.sm.get_chats_by_session_limit(session_id, limit)
        except Exception as e:  # noqa: BLE001
            logger.warning("按会话加载历史失败 session=%s: %s", session_id, e)
            return []
        out: list[dict[str, Any]] = []
        for r in rows or []:
            content = str(r.get("content") or "").strip()
            if not content:
                continue
            out.append({
                "id": int(r.get("id") or 0),
                "role": r.get("role", "user"),
                "content": content,
                "emotion": r.get("emotion_tag", ""),
                "importance": float(r.get("importance") or 0.0),
                "timestamp": r.get("created_at", ""),
                "character_id": str(r.get("character_id") or ""),
                "user_key": str(r.get("user_key") or "") or str(r.get("session_id") or ""),
                "turn_id": str(r.get("turn_id") or ""),
                "channel": str(r.get("channel") or ""),
            })
        return out
    def get_memory_context(
        self,
        n_chats: int = 10,
        affinity_level: int = 0,
        session_id: str = "",
        character_id: str = "",
    ) -> dict[str, Any]:
        import math
        sess = session_id or self.session_id
        k = min(4 + math.ceil(max(0, int(affinity_level)) / 2), 10)
        context = {
            "recent_chats": [],
            "user_facts": [],
            "user_fact_rows": [],
            "topics": [],
            "relationship_facts": [],
            "today_summary": "",
            "emotion_trend": {},
            "injection_k": k,
        }
        try:
            if sess:
                context["recent_chats"] = self._load_session_history(sess, limit=n_chats, character_id=character_id)
            else:
                context["recent_chats"] = []
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to get recent chats: %s", e)
        try:
            uk = _user_key_from_session(sess)
            facts = self.sm.get_facts(min_confidence=0.3, user_key=uk, limit=50)
            def _prio(row: dict) -> float:
                if is_durable_env_fact(str(row.get("fact") or "")):
                    return 0.5
                cat = str(row.get("category") or "")
                if cat in ("relationship", "commitment"):
                    return 0
                if cat == "preference":
                    return 1
                return 2
            facts_sorted = sorted(facts, key=lambda r: (_prio(r), -(r.get("confidence") or 0)))
            selected = facts_sorted[:k]
            try:
                from utils.prompt_sanitize import is_injectable_fact
                selected = [f for f in selected if is_injectable_fact(str(f.get("fact") or ""))][:k]
            except Exception:  # noqa: BLE001
                pass
            context["user_facts"] = [f["fact"] for f in selected]
            context["user_fact_rows"] = selected
            topics: list[str] = []
            rel: list[str] = []
            for f in selected:
                if f.get("category") in ("relationship", "commitment"):
                    rel.append(str(f.get("fact") or ""))
                tp = str(f.get("topics") or "")
                for t in tp.split(","):
                    t = t.strip()
                    if t and t not in topics:
                        topics.append(t)
            context["topics"] = topics[:3]
            context["relationship_facts"] = rel[:2]
            ids = [f.get("id") for f in selected if f.get("id") is not None]
            if ids and hasattr(self.sm, "increment_fact_access"):
                try:
                    self.sm.increment_fact_access(ids)
                except Exception as ie:  # noqa: BLE001
                    logger.debug("increment_fact_access failed: %s", ie)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to get facts: %s", e)
        try:
            uk = _user_key_from_session(sess) if sess else ""
            date_str = now_local().strftime("%Y-%m-%d")
            summaries = self.ds.get_all_summaries()
            if summaries and uk:
                prefix = f"{uk}|{character_id or 'unknown'}|"
                scoped = {k: v for k, v in summaries.items() if k.startswith(prefix)}
                context["today_summary"] = scoped.get(prefix + date_str, "")
                context["emotion_trend"] = self.ds.detect_mood_trend(scoped)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to detect trend: %s", e)
        return context
    def get_formatted_context(
        self,
        n_chats: int = 6,
        affinity_level: int = 0,
        session_id: str = "",
    ) -> str:
        ctx = self.get_memory_context(
            n_chats, affinity_level=affinity_level, session_id=session_id,
        )
        parts = []
        if ctx["user_facts"]:
            parts.append("# 关于用户")
            for fact in ctx["user_facts"]:
                parts.append(f"- {fact}")
        if ctx.get("topics"):
            parts.append("# 最近话题")
            parts.append("、".join(ctx["topics"][:3]))
        if ctx.get("relationship_facts"):
            parts.append("# 我们之间")
            for fact in ctx["relationship_facts"]:
                parts.append(f"- {fact}")
        if ctx["today_summary"]:
            parts.append(f"[今日回顾] {ctx['today_summary']}")
        if ctx["recent_chats"]:
            parts.append("[最近聊天]")
            for c in ctx["recent_chats"][-6:]:
                role = "你" if c["role"] == "user" else "我"
                parts.append(f"{role}: {c['content']}")
        return "\n".join(parts)
    def _apply_forgetting(self) -> int:
        iter_fn = getattr(self.sm, "iter_active_facts_oldest_first", None)
        if iter_fn is not None:
            batches: Iterable[list[dict[str, Any]]] = iter_fn(batch_size=200)
        else:
            try:
                batches = [self.sm.get_facts(min_confidence=0.0, limit=1000, user_key=None)]
            except Exception as e:  # noqa: BLE001
                logger.warning("Failed to load facts for forgetting: %s", e)
                return 0
        forgotten = 0
        try:
            for batch in batches:
                for fact in batch:
                    days_old = _fact_age_days(fact.get("updated_at"))
                    importance = fact.get("confidence", 0.5)
                    access_count = fact.get("access_count", 0)
                    should_remove = False
                    if self._forgetting_model == "exponential":
                        should_remove = self.forgetting.should_delete(
                            importance, days_old, access_count=access_count
                        )
                    elif self._forgetting_model == "threshold":
                        should_remove = not self.scorer.should_retain(
                            importance, days_old, access_count
                        )
                    if should_remove:
                        try:
                            uk = fact.get("user_key", "") or ""
                            self.sm.delete_fact(fact["id"], recycle=True, user_key=uk)
                            forgotten += 1
                        except Exception as e:  # noqa: BLE001
                            logger.warning("Failed to delete fact (id=%s): %s", fact.get("id"), e)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed forgetting scan: %s", e)
        if forgotten:
            logger.info("Forgotten %d facts (model=%s)", forgotten,
                        self._forgetting_model)
        return forgotten
    def _do_fact_extraction(self, session_id: str, character_id: str = "") -> int:
        if not session_id or not getattr(self._config, "extraction_enabled", True):
            return 0
        claim = getattr(self.sm, "claim_extraction", None)
        if claim is None:
            return self._extract_fact_snapshot(session_id, character_id)
        total = 0
        while claimed := claim(session_id, character_id):
            token, rows = claimed
            success = False
            try:
                result = self._extract_fact_snapshot(session_id, character_id, rows)
                success = result >= 0
                if success:
                    total += result
            finally:
                self.sm.finish_extraction(session_id, character_id, token, rows[-1]["id"], success)
            if not success:
                break
        return total
    def sweep_extraction_backlog(self, limit: int = 200) -> int:
        if not getattr(self._config, "extraction_enabled", True):
            return 0
        from contextvars import copy_context
        dispatched = 0
        for row in self.sm.extraction_backlog(limit=limit):
            sid = str(row.get("session_id") or "")
            cid = str(row.get("character_id") or "")
            self._executor.submit(copy_context().run, self._do_fact_extraction, sid, cid)
            dispatched += 1
        if dispatched:
            logger.info("Extraction backlog: dispatched %d session/character pair(s)", dispatched)
        return dispatched
    def _extract_fact_snapshot(self, session_id: str, character_id: str = "", source_rows=None) -> int:
        if not getattr(self._config, "extraction_enabled", True):
            logger.debug("Fact extraction disabled by config memory.extraction_enabled")
            return 0
        count = 0
        _uk = _user_key_from_session(session_id)
        try:
            recent = source_rows if source_rows is not None else self._load_session_history(session_id, limit=40, character_id=character_id)
            now = now_local()
            user_msgs = [
                c["content"] for c in recent
                if c["role"] == "user"
                and self.should_store_as_fact(c.get("content", ""), now)
            ]
            if not user_msgs:
                return 0
            facts = self.fe.extract_facts(user_msgs)
            deduped = FactExtractor.deduplicate(facts)
            for fact in deduped:
                deleted = getattr(self.sm, "is_deleted_source", None)
                if source_rows and deleted and deleted(fact["fact"], _uk, int(source_rows[-1]["id"])):
                    continue
                if not self.should_store_as_fact(fact.get("fact", ""), now):
                    continue
                conflict = self.conflict_detector.check_conflict(
                    fact["fact"], fact.get("category", "general"),
                    user_key=_uk,
                )
                if conflict:
                    logger.debug("相似事实候选保留，等待明确更正工具处理 user=%s", _uk)
                topics = fact.get("topics")
                if isinstance(topics, str):
                    topics_list: list[str] | str | None = topics
                elif isinstance(topics, (list, tuple)):
                    topics_list = list(topics)
                else:
                    topics_list = None
                if self.semantic.add_fact(
                    fact["fact"],
                    fact.get("category", "general"),
                    fact.get("confidence", 0.5),
                    fact.get("source", ""),
                    user_key=_uk,
                    topics=topics_list,
                    source_last_id=int(source_rows[-1]["id"]) if source_rows else None,
                ):
                    count += 1
                else:
                    return -1
        except Exception as e:  # noqa: BLE001
            logger.warning("Fact extraction failed: %s", e)
            return -1
        if count > 0:
            try:
                facts = self.semantic.get_facts(limit=20, user_key=_user_key_from_session(session_id))
                episodes = self.episodic.search(
                    "", top_k=3, session_id=session_id, character_id=character_id
                )
                self.reflection.maybe_reflect(
                    facts=facts,
                    episodes=episodes,
                    session_id=session_id, character_id=character_id,
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("Reflection trigger failed: %s", e)
        return count
    def _archive_working_memory(self, session_id: str = "", character_id: str = "") -> bool:
        with self._archive_lock:
            return self._archive_snapshot(session_id, character_id)
    def _archive_snapshot(self, session_id: str, character_id: str) -> bool:
        sid = str(session_id or "") or self.working.session_id
        messages = self.working.get_for_archive(session_id=sid, character_id=character_id)
        if not messages:
            return False
        summary = self.summarizer._summarize(messages)
        avg_importance = sum(m.get("importance", 0.5) for m in messages) / len(messages)
        try:
            archived = self.episodic.store_episode(
                messages, summary=summary, importance=avg_importance,
                session_id=sid, character_id=character_id,
            )
            if not archived:
                logger.warning("归档未获成功回执，保留工作记忆 session=%s", sid)
                return False
            self.working.acknowledge_archive(messages, session_id=sid, character_id=character_id)
            logger.info("Working memory archived: %d messages", len(messages))
            return True
        except Exception as e:  # noqa: BLE001
            logger.error("归档工作记忆失败，保留数据: %s", e)
            return False
    def _decay_writeback(self) -> int:
        iter_fn = getattr(self.sm, "iter_active_facts_oldest_first", None)
        if iter_fn is None or not hasattr(self.sm, "get_connection"):
            return 0
        written = 0
        try:
            for batch in iter_fn(batch_size=200):
                updates: list[tuple[float, int]] = []
                budget = DECAY_WRITEBACK_MAX_ROWS - written
                for row in batch:
                    if len(updates) >= budget:
                        break
                    if is_durable_env_fact(str(row.get("fact") or "")):
                        continue
                    try:
                        conf = float(row.get("confidence") or 0.0)
                    except (TypeError, ValueError):
                        continue
                    if conf <= DECAY_WRITEBACK_FLOOR:
                        continue
                    days = _fact_age_days(row.get("updated_at"))
                    weight = self.forgetting.retrieval_weight(
                        conf, days, int(row.get("access_count") or 0)
                    )
                    if weight >= conf:
                        continue
                    new_conf = max(weight, DECAY_WRITEBACK_FLOOR)
                    if new_conf >= conf:
                        continue
                    updates.append((round(new_conf, 6), int(row["id"])))
                if updates:
                    with self.sm.get_connection(write=True) as conn:
                        conn.executemany(
                            "UPDATE user_facts SET confidence = ? WHERE id = ?",
                            updates,
                        )
                        conn.commit()
                    written += len(updates)
                if written >= DECAY_WRITEBACK_MAX_ROWS:
                    break
        except Exception as e:  # noqa: BLE001
            logger.warning("Decay writeback failed: %s", e)
            return written
        if written:
            logger.info("Decay writeback: %d facts (floor=%.2f)", written, DECAY_WRITEBACK_FLOOR)
        return written
    def _cleanup_low_confidence_facts(self) -> None:
        iter_fn = getattr(self.sm, "iter_active_facts_oldest_first", None)
        if iter_fn is None:
            try:
                batch_size = 50
                max_batches = 20
                total_deleted = 0
                for _ in range(max_batches):
                    facts = self.sm.get_facts(min_confidence=0.0, limit=batch_size)
                    if not facts:
                        break
                    ids_to_delete = [
                        f["id"] for f in facts
                        if f.get("confidence", 0) < self._config.fact_min_confidence
                    ]
                    if not ids_to_delete:
                        break
                    for fid in ids_to_delete:
                        self.sm.delete_fact(fid)
                    total_deleted += len(ids_to_delete)
                    if len(facts) < batch_size:
                        break
                if total_deleted:
                    logger.info("Cleaned up %d low confidence facts", total_deleted)
            except Exception as e:  # noqa: BLE001
                logger.warning("Cleanup failed: %s", e)
            return
        try:
            threshold = float(self._config.fact_min_confidence)
            total_deleted = 0
            for batch in iter_fn(batch_size=200):
                for f in batch:
                    try:
                        conf = float(f.get("confidence") or 0.0)
                    except (TypeError, ValueError):
                        continue
                    if conf >= threshold:
                        continue
                    try:
                        self.sm.delete_fact(int(f["id"]))
                        total_deleted += 1
                    except Exception as e:  # noqa: BLE001
                        logger.warning("Failed to delete low-confidence fact (id=%s): %s", f.get("id"), e)
            if total_deleted:
                logger.info("Cleaned up %d low confidence facts", total_deleted)
        except Exception as e:  # noqa: BLE001
            logger.warning("Cleanup failed: %s", e)
    def health_check(self) -> dict:
        return {
            "working_count": self.working.count(),
            "working_session": self.working.session_id,
            "forgetting_model": self._forgetting_model,
            "vector_memory": self.vm.health_check(),
            "structured_memory": self.sm.health_check(),
            "fact_extractor": self.fe.health_check(),
            "diary_summarizer": self.ds.health_check(),
        }
    def reset_session(self) -> None:
        self.working.start_session()
        logger.info("Memory session reset")
    def close(self) -> None:
        if hasattr(self, "_executor") and self._executor is not None:
            try:
                self._executor.shutdown(wait=True)
                logger.info("MemoryPipeline 后台线程池已关闭")
            except Exception as e:  # noqa: BLE001
                logger.warning("MemoryPipeline 关闭线程池异常: %s", e)
