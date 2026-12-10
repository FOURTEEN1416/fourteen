"""
记忆管线编排器 — V1/V2/Optimized 深度融合统一实现

融合架构：
- 自包含三层记忆（工作/情景/语义）
- V1 FactExtractor + DiarySummarizer
- V2 ForgettingManager + ConflictDetector + CrossSessionReasoner
- 遗忘模型路由（exponential / threshold）
- 向量检索超时降级
- V1 兼容接口
"""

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


# ═══════════════════════════════════════════════════════════════
#  配置
# ═══════════════════════════════════════════════════════════════

# ── 选择性记忆规则常量 ──────────────────────────────────────
# 敷衍词：用户用来回避真实情绪的表达
PERFUNCTORY_WORDS = ("没事", "我没事", "我很好", "还行", "还好", "无所谓", "算了")

# 情感关键词：表明用户在表达真实情感
EMOTION_KEYWORDS = (
    "难过", "伤心", "开心", "生气", "孤独", "寂寞", "怕", "害怕",
    "想", "想念", "爱", "讨厌", "焦虑", "烦躁", "崩溃", "绝望",
    "委屈", "心疼", "感动", "幸福",
)

# 深夜情感关键词：深夜时段需要特别关注的情感信号
LATE_NIGHT_EMOTION_WORDS = ("怕", "想", "孤独", "难过", "寂寞", "睡不着", "失眠", "崩溃")

# 系统错误占位回复：不得写入 chat_history / 工作记忆 / 向量库（LOG 遗留项）。
# 这些文本一旦被当成 assistant 真实发言入库，会污染后续上下文——模型会把
# 「处理超时」当成角色说过的台词继续演。只存用户原话，不存罐头错误语。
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
    """是否为系统错误占位（非角色真实回复）。

    包 Q · A2：同步识别 utils.fallback_lines 的角色化兜底句，
    避免新的 timeout/empty/exception 旁路句污染 chat_history。
    """
    try:
        from utils.fallback_lines import is_system_fallback_line
        return is_system_fallback_line(reply)
    except Exception:  # noqa: BLE001
        text = (reply or "").strip()
        if not text:
            return True
        return text in _SYSTEM_ERROR_REPLIES or any(m in text for m in _SYSTEM_ERROR_MARKERS)


def _is_raw_machine_sentinel(reply: str) -> bool:
    """落库侧窄口径（2026-11-08 图片案根治）。

    走 :func:`utils.fallback_lines.is_machine_sentinel_line`（空/机器哨兵/精确
    等于池句），**不含**「≤40 字含 没收到…」模糊规则——生产实证模型自己的
    36 字回复被模糊规则吞掉，已发送的发言从 chat_history 蒸发。落到本层的
    reply 都已经真实发送/即将发送，除了裸机器哨兵都该记进历史。
    """
    try:
        from utils.fallback_lines import is_machine_sentinel_line
        return is_machine_sentinel_line(reply)
    except Exception:  # noqa: BLE001
        text = (reply or "").strip()
        if not text:
            return True
        return text in _SYSTEM_ERROR_REPLIES or any(m in text for m in _SYSTEM_ERROR_MARKERS)

# 深夜时段范围（24小时制，含两端）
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
    # ── B3：config/shisi.yaml memory: 五键接线（2026-09-20 用户裁决「全面升级」）──
    extraction_enabled: bool = True
    fact_dedup_similarity: float = 0.85  # yaml similarity_threshold：同事实去重门槛
    short_term_retention_hours: int = 24
    long_term_threshold: int = 5  # 与 fact_extract_interval 同源（长期记忆触发间隔）


def _user_key_from_session(session_id: str) -> str:
    """session_id → user_facts 归属键（**完整会话键** `N:peer`，2026-09-21 隔离修复）。"""
    return StructuredMemory.user_key_from_session(session_id)


# ── 恒常事实召回保证（2026-10-12 生产事故修复）─────────────────────
# 事故：用户前夜明说「我们这边没有空调，没有暖气」，15 秒后抽取落库；
# 次日话题切到早操/早八后，词面与语义召回都带不出它（召回命中了别的事实，
# recent_fallback 仅在召回整体为空时触发），角色上午仍在问「空调开没开」。
# 恒常事实 = 描述居住环境/长期属性的陈述，任何时候都成立，不该依赖当轮
# 查询词面命中——检索后一律补锚保证注入（与 recent_fallback 互补）。

DURABLE_ANCHOR_LIMIT = 3

# ── 衰减写回（2026-10-12 记忆域批 item1-c：confidence 只升不降根治）──
# 下限高于检索过滤线 0.3 与清理线（不把行推入检索不可见区）；单轮限速防
# 大库单次维护写放大。
DECAY_WRITEBACK_FLOOR = 0.35
DECAY_WRITEBACK_MAX_ROWS = 500

_DURABLE_ENV_NOUNS = (
    # 家电 / 设施
    "空调", "暖气", "地暖", "壁挂炉", "电热毯", "风扇", "加湿器", "除湿机",
    "冰箱", "洗衣机", "烘干机", "热水器", "微波炉", "电磁炉", "路由器",
    "宽带", "wifi", "网络",
    "电梯", "楼梯", "热水",
    # 居住 / 场所
    "宿舍", "寝室", "教室", "图书馆", "出租屋", "出租房", "合租", "公寓",
    "小区", "宿舍楼", "学校", "校园", "校区", "教学楼",
    "室友", "舍友",
    "家里", "家中", "我家", "家在", "老家", "房间", "卧室", "厨房", "阳台",
    "院子",
    # 房型（「人间」只随「住N人间」断言式放行，见 _DURABLE_ASSERTION_RE）
    "人间",
    # 地域
    "云南", "昆明", "东北", "北方", "南方", "江南", "高原", "海边", "山区",
    "城市",
)

# 恒常性陈述：否定/缺失 | 居住位置 | 存在性（命中任一组即可）。
# 2026-10-12 对抗验收补两类高频说法：
# - 单「没」+名词（「宿舍没电梯」「楼里没热水」）——与名词表共现兜底；
# - 「名词+在+数字楼层」（「宿舍在六楼」「教室在一楼」）与「住+数字楼层/房型」
#   （「我家住五楼」「我住六人间」）——中文「X在Y」语序，旧式只认「在+场所」。
_DURABLE_ASSERTION_RE = re.compile(
    r"没有|没装|没配|没得|不配|不允许|停了|坏了|没[一-龥]"
    r"|住在|家在|来自|位于|在[一-龥]{0,4}(?:学校|宿舍|寝室|教室|家)"
    r"|在[一二三四五六七八九十0-9]{1,3}(?:楼|层|栋|号|单元)"
    r"|住[一二三四五六七八九十0-9]{1,3}(?:楼|层|人间|人房)"
    r"|家里有|宿舍有|寝室有|房间有|楼里有|我们有|装了|买了"
)
# 瞬时时间词：带这类词的陈述按瞬时处理，不锚（宁漏锚不错锚）。
# 过去日事件词（昨天/昨晚等）排除「昨晚没回宿舍」类一次性事件；
# 「去年/上周装了空调」类购置完成态是恒常属性，故不列入。
_DURABLE_TRANSIENT_RE = re.compile(
    r"今天|今晚|现在|刚才|刚刚|这会儿|这会|马上|待会|等下|这周|这星期|这个月|这月"
    r"|昨天|昨晚|昨夜|前天"
)
# 疑问式：是对话不是事实，不锚
_DURABLE_QUESTION_RE = re.compile(r"[？?]|开没开|有没有|是不是|好不好|要不要|吗\s*$")


def is_durable_env_fact(text: str) -> bool:
    """是否「恒常事实」：描述居住环境/长期属性、任何时候都成立的陈述。

    判据（保守）：环境/居住名词 ×（否定 | 居住位置 | 存在性）陈述，
    且不含瞬时时间词与疑问式。供召回补锚（`_anchor_durable_facts`）与
    「# 关于用户」注入窗口保位（`get_memory_context._prio`）共用。
    """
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
    """``user_facts.updated_at`` → 距今**天数**（遗忘模型的时间输入）。

    存储层该列由 SQLite ``CURRENT_TIMESTAMP`` 写入 —— **无时区标记的 UTC**
    墙钟串（``YYYY-MM-DD HH:MM:SS``）。旧实现拿它直接与
    ``datetime.now(tz=timezone.utc)`` 相减：naive − aware 必抛 ``TypeError``，
    被 except 吞成 ``days_old = 30.0`` 恒值 → 遗忘判定与真实记忆年龄完全脱钩
    （低置信度事实每晚误删、高置信度永不遗忘，按龄指数衰减整体失效）。

    本函数即修复：
    - naive 串按项目约定解释为 **UTC**（时间差运算统一 UTC，见 utils/local_time
      使用纪律），aware ISO 串原样保留时区；
    - 解析失败/缺失返回 ``0.0``（视为"刚写入"）—— 年龄未知时**不得**触发遗忘
      （fail-safe 保留数据；垃圾数据仍由低置信度清理兜底）；
    - 负年龄（未来时间戳，坏数据）钳到 0。
    """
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
    """从 config/shisi.yaml memory: 读取（B3 接线）；失败时回落硬编码默认。"""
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


# ═══════════════════════════════════════════════════════════════
class MemoryPipeline:
    """
    融合记忆管线 — V1/V2/Optimized 统一实现

    自包含三层记忆架构：
    - Working Memory: 当前会话上下文（deque）
    - Episodic Memory: 历史对话归档（向量 + 结构化）
    - Semantic Memory: 提取的事实和知识（去重 + 冲突检测）

    内嵌组件：
    - V1 FactExtractor: 每5条对话触发事实提取
    - V1 DiarySummarizer: 日记摘要生成
    - V2 ForgettingManager: 指数衰减遗忘
    - V2 ConflictDetector: 相似度冲突检测
    - V2 CrossSessionReasoner: 跨会话推理

    遗忘模型路由：
    - "exponential" → ForgettingManager（指数衰减）
    - "threshold"  → ImportanceScorer.should_retain（阈值判断）
    """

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
        # yaml 优先；显式构造参数若非默认值则覆盖（保持单测可注入）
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

        # 存储后端
        if vector_memory is None:
            vector_memory = VectorMemory()
        if structured_memory is None:
            structured_memory = StructuredMemory()
        self.vm = vector_memory
        self.sm = structured_memory
        invalidator = getattr(self.vm, "invalidate_fact_derivatives", None)
        if invalidator is not None:
            self.sm._derived_memory_invalidator = invalidator

        # LLM 网关
        self._llm = llm_gateway
        self._session_llm_resolver = None
        self._archive_lock = threading.Lock()

        # 三层记忆
        self.working = WorkingMemory(limit=working_limit)
        self.episodic = EpisodicMemory(self.vm, self.sm)
        self.semantic = SemanticMemory(self.vm, self.sm)

        # V1 组件
        # 2026-09-21 重扫：`callable(self._llm)` 判据恒为 False（网关对象不可调用）
        # → LLM 事实抽取/日记摘要/记忆反思三条能力**从未启用**，事实只能由正则
        # 规则产出（生产实证的碎片「叫我」「上班」）。统一由 utils.llm_bridge 适配。
        from utils.llm_bridge import to_sync_callable

        llm_callable = to_sync_callable(self._llm, cacheable=True)
        self.fe = fact_extractor or FactExtractor(llm_func=llm_callable)
        self.ds = diary_summarizer or DiarySummarizer(
            llm_func=llm_callable,
            structured_memory=self.sm,
        )
        self.emotion = emotion_engine

        # V2 组件
        self.scorer = ImportanceScorer()
        self.forgetting = ForgettingManager(lambda_low, lambda_high)
        self.conflict_detector = ConflictDetector(
            self.semantic, conflict_similarity_threshold
        )
        # 2026-09-22：CrossSessionReasoner/pending_events 死链整体拆除——
        # 每轮「提取→存储→检索」后 orchestrator 第一件事就是 pop 丢弃
        # （optimized_orchestrator「待办不进 system 当对话」），resolve 零调用，
        # 表无界增长；提醒语义由 set_reminder + reminder_delivery 确定性承载。
        # 详见 docs/DELETION_LOG.md。

        # 记忆反思引擎：将零散事实沉淀为洞察
        self.reflection = ReflectionEngine(
            llm_func=llm_callable,
            vector_memory=self.vm,
            structured_memory=self.sm,
            reflection_interval=max(1, fact_extract_interval * 2),
        )

        # 对话摘要器（方案二：摘要+滑动窗口）
        # 生产多 worker 各自持内存缓存，会话轮询到不同 worker 必然 miss；
        # 把摘要落进同一个 SQLite 库，跨进程复用（2026-12-11 性能批）。
        _summary_db = getattr(self.sm, "db_path", None)
        self.summarizer = ConversationSummarizer(
            llm_gateway,
            cache_db_path=_summary_db if isinstance(_summary_db, str) else None,
        )

        # 2026-09-21：启动时一次性把「剥 owner 的裸 peer」迁到完整会话键
        try:
            if hasattr(self.sm, "migrate_legacy_isolation_keys"):
                self.sm.migrate_legacy_isolation_keys()
        except Exception as e:  # noqa: BLE001
            logger.warning("isolation key migration skipped: %s", e)

        # 遗忘模型路由
        self._forgetting_model = forgetting_model
        if forgetting_model not in ("exponential", "threshold"):
            logger.warning(
                "Unknown forgetting_model '%s', fallback to 'exponential'",
                forgetting_model,
            )
            self._forgetting_model = "exponential"

        # 会话跟踪
        self._session_id: str = ""
        self._last_daily_summary: str | None = ""
        self._chat_count_since_extract: dict[tuple[str, str], int] = {}
        self._chat_count_lock = threading.Lock()  # 保护 _chat_count_since_extract 并发读写

        # 后台任务线程池：避免每条消息都创建/销毁线程
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="memory_pipeline"
        )

        logger.info(
            "MemoryPipeline initialized (forgetting=%s, working_limit=%d)",
            self._forgetting_model, working_limit,
        )

        # 从数据库恢复已持久化的日记摘要
        self.ds.load_summaries_from_db()

    @property
    def session_id(self) -> str:
        if not self._session_id:
            self._session_id = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        return self._session_id

    # ── 核心接口 ──────────────────────────────────────────

    @staticmethod
    def _is_late_night(timestamp: datetime) -> bool:
        """判断给定时间是否处于深夜时段（23:00-05:00，含两端）。

        Args:
            timestamp: 待判断的时间戳（建议带时区）

        Returns:
            True 表示处于深夜时段
        """
        hour = timestamp.hour
        # 23:00-23:59 或 00:00-05:00
        return hour >= LATE_NIGHT_START_HOUR or hour <= LATE_NIGHT_END_HOUR

    def should_store_as_fact(self, message: str, timestamp: datetime) -> bool:
        """选择性记忆判定：是否应将消息提取为语义记忆（事实）。

        规则：
        1. 包含敷衍词且不含情感关键词 → 不存为事实（降低重要性）
        2. 深夜（23:00-05:00）含情感关键词 → 提升重要性，存为事实
        3. 其他情况默认存为事实

        Args:
            message: 用户消息文本
            timestamp: 消息时间戳

        Returns:
            True 表示应存为事实，False 表示应跳过事实提取
        """
        if not message:
            return False

        has_perfunctory = any(w in message for w in PERFUNCTORY_WORDS)
        has_emotion = any(w in message for w in EMOTION_KEYWORDS)

        # 规则1：敷衍且无情感 → 不存为事实
        if has_perfunctory and not has_emotion:
            logger.debug("Skipping fact storage (perfunctory): %s", message[:30])
            return False

        # 规则2：深夜 + 情感词 → 强制存为事实（重要性在 after_chat 中提升）
        if self._is_late_night(timestamp):
            has_late_night_emotion = any(
                w in message for w in LATE_NIGHT_EMOTION_WORDS
            )
            if has_late_night_emotion:
                logger.debug(
                    "Late-night emotion detected, force store: %s", message[:30]
                )
                return True

        # 规则3：默认存为事实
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
        """包 Q · B-a：同步轻写 chat_history 两行 + 工作记忆。

        orchestrator 在返回回复**之前**调用本方法，保证下一轮能读到刚说的内容；
        向量/事实抽取/日记等重活仍走 after_chat 异步路径。

        2026-09-21 重扫：两行都写入**归属**（``character_id``/``user_key``/
        ``turn_id``/``importance``/``channel``）—— 旧实现只有 role + session_id，
        assistant 行没有身份，同会话切换角色后新角色会把上一角色的回复当成
        自己说过的（"分不清谁说的"的存储层根因）。
        """
        from uuid import uuid4

        effective_session = session_id or self.session_id
        turn_id = turn_id or uuid4().hex
        # 2026-11-08 窄口径：只有裸机器哨兵才清空——能走到这里的 reply 都已
        # 真实发送（_after_process/超时旁路两条调用链），模糊「兜底腔」判定
        # 会把模型自己的话吞掉（生产实证 36 字「没收到」回复蒸发案）。
        stored_reply = "" if _is_raw_machine_sentinel(reply) else reply
        # 存储层纵深（2026-10-13 对抗验收）：assistant 正文落库前剥时间前缀
        # 元数据——上游 _finalize_reply 已清洗，本层兜底防新出口绕过（主链
        # 有 5 处 write_chat_history_sync 调用点，逐个追上游不可持续）。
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
        """角色**主动发出**的消息（追问 / 主动消息 / 到期提醒）回写对话历史。

        2026-09-21 自问自答根因：这三类消息只发送、从不入库，下一轮 prompt 里
        没有她自己问过的那句 → 重复发同一个问题，并把用户对追问的回应误当成
        用户新起的话题（生产实证 1032 行「我确实提过，但具体是什么事…」）。
        与 write_chat_history_sync 的区别就是**只有 assistant 一行**。

        🔴 2026-09-22 二次根治：本方法此前只落 `role + session_id`，而
        `get_chats_by_session_limit` 的角色过滤含 `OR character_id = ''`
        —— 空归属行**恒被保留** ⇒ 主动消息/提醒/追问写下的 assistant 行
        在切换角色后仍进入新角色上下文，"新角色继承上一角色台词"在这条
        出站路径上原样复发（conversation_turn 那次修复只覆盖了入站两行）。
        现与 `write_chat_history_sync` 同构：写入 `character_id` / `user_key` /
        `turn_id` / `importance` / `channel` 五项归属。
        """
        text = str(message or "").strip()
        effective_session = session_id or self.session_id
        # 2026-11-08 窄口径：主动线发出的都是真实 outbound（角色化文案），同族
        # 「模糊兜底腔误吞」不留例外——只有裸机器哨兵才不入库。
        if not text or not effective_session or _is_raw_machine_sentinel(text):
            return False
        # 存储层纵深（2026-10-13 对抗验收）：出站正文落库前剥时间前缀元数据——
        # 上游两条链（scheduler/reminder）已各自清洗，本层兜底防新调用方绕过
        # （同族事故：时间前缀学舌回库滚雪球，见 utils.prompt_sanitize）。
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

        # 1. 重要性评分
        importance = self.scorer.score(user_msg, emotion_tag)

        # 1.1 选择性记忆：深夜情感词提升重要性
        # 2026-09-20 修复：原用 datetime.now(tz=timezone.utc)，对 UTC+8 主机使
        # _is_late_night（23:00–05:00）实际落在本地 07:00–13:59 —— 深夜加权错位。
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

        # 2. 存储到结构化记忆（B-a：若 orchestrator 已同步写过则跳过，防双插）
        # 2026-11-08 窄口径（与 write_chat_history_sync 同源）：只拦裸机器哨兵。
        store_assistant = bool(reply) and not _is_raw_machine_sentinel(reply)
        result["stored_chat"] = history_already_written or self.write_chat_history_sync(
            user_msg, reply, emotion_tag=emotion_tag, session_id=effective_session,
            character_id=character_id, turn_id=turn_id, importance=importance, channel=channel,
        )
        if not result["stored_chat"]:
            return result

        # B-a：chat_history 两行已在上方**同步**写入（即使 after_chat 整体被
        # 提交到后台线程，orchestrator 会先调 write_chat_history_sync 保证返回前可见）。

        # after_chat 本身已由编排器后台执行；这里等待真实存储回执，不把入队当成功。
        if store_assistant:
            try:
                result["stored_vector"] = bool(self.vm.store_chat_sync(user_msg, reply, {
                    "emotion": emotion_tag, "session_id": effective_session, "user_key": user_key,
                    "character_id": character_id, "turn_id": turn_id, "importance": importance,
                }))
            except Exception as e:  # noqa: BLE001
                logger.warning("Chat vector write failed: %s", e)

        # 5. 事实提取（每 N 条对话触发）
        # 注意：所有对 _chat_count_since_extract 的操作必须在锁保护下完成
        # 包括读取、递增、重置，防止竞态条件导致计数不准确
        extraction_key = (effective_session, character_id)
        with self._chat_count_lock:
            count = self._chat_count_since_extract.get(extraction_key, 0) + 1
            needs_extraction = count >= self._config.fact_extract_interval
            self._chat_count_since_extract[extraction_key] = 0 if needs_extraction else count

        if not needs_extraction:
            # 缺陷 C（2026-09-27）：进程内计数重启归零——达阈值前重启、一次失败后
            # 水位未推进而无足够新轮时，积压历史永不续抽。回落持久化水位判据：
            # 与 claim_extraction 同表同键同钟，本会话积压轮数达阈值即刻续跑。
            pending_turns = self.sm.extraction_pending_turns(effective_session, character_id)
            needs_extraction = pending_turns >= self._config.fact_extract_interval
            if needs_extraction:
                with self._chat_count_lock:
                    self._chat_count_since_extract[extraction_key] = 0

        if needs_extraction:
            from contextvars import copy_context

            self._executor.submit(copy_context().run, self._do_fact_extraction, effective_session, character_id)
            result["facts_extracted"] = 0  # 后台异步提取中，具体数量由线程日志记录

        # 6. 情绪记录
        if emotion_tag:
            try:
                self.vm.store_emotion_log_sync(
                    emotion_tag, importance, trigger="chat"
                )
                result["emotion_updated"] = True
            except Exception as e:  # noqa: BLE001
                logger.warning("Emotion log failed: %s", e)

        # 8. 归档检查（只归档本会话桶）
        if self.working.should_archive(
            self._config.episodic_archive_trigger, session_id=effective_session, character_id=character_id,
        ):
            result["archived"] = self._archive_working_memory(session_id=effective_session, character_id=character_id)

        return result

    @staticmethod
    def _norm_fact_key(text: str) -> str:
        """事实去重键：折叠空白 + 小写，去尾部句读。

        与 `StructuredMemory.facts_near_duplicate` 的归一口径同构（仅等价文本），
        但这里只做**同一条事实被两路各召回一次**的去重，不做词面相似合并
        （词面相似不能证明主体/否定/日期相同，2026-09-26 归属重构已确立）。
        """
        return "".join(str(text or "").lower().split()).rstrip("。.!！?？")

    def _anchor_durable_facts(self, context: dict[str, Any], uk: str) -> None:
        """恒常事实补锚：把本用户尚未进召回结果的恒常事实补进注入面。

        2026-10-12 生产事故（fact_status=extracted_not_recalled）：用户前夜明说
        「我们这边没有空调，没有暖气」，15 秒后抽取落库；次日话题切到早操/早八
        后，词面（整句 FTS/LIKE）与语义近邻都带不出它——召回命中了**别的事实**，
        recent_fallback 又只在召回整体为空时触发，恒常事实整轮缺席，角色仍在问
        「空调开没开」。恒常事实（居住环境等长期属性）任何时候都成立，不该依赖
        当轮查询词面命中——检索后一律补锚，出处记 durable_anchor 供回放区分。
        只认当前 user_key（隔离硬约束）；删除后的事实经主库 active 过滤自然消失。
        """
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
        # 先按新近、再稳定按置信度（两段稳定排序：confidence DESC, updated_at DESC）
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
        """行的遗忘模型检索权重（Generative Agents recency 语义，arXiv:2304.03442）。

        2026-10-12 召回重排消费面：confidence / access_count / updated_at 三因子
        此前在召回排序零消费者——「越回忆越牢、久未强化者沉底」只在删除路径生效。
        """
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
        """把关键词路与向量路召回合并为一份事实列表 + 出处账。

        顺序：关键词/FTS 命中在前（精确匹配优先，2026-09-26 契约不动），
        语义近邻补后；**层内**按遗忘模型衰减权重降序稳定重排（2026-10-12：
        conf/access/updated 三因子进排序，久未强化者沉底，等权重保持喂入序）。
        去重：按主库 `fact_id` 与规范文本双重判据。
        复核：向量命中只带文本不带主键，必须回主库确认仍是本人的 active 事实，
        否则丢弃——已删除事实不得靠向量残留复活。
        """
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

        # keyword 路：先整路校验收集，再层内按衰减权重稳定降序（2026-10-12）。
        kw_rows: list[dict[str, Any]] = []
        for row in structured or []:
            if not isinstance(row, dict):
                continue
            text = str(row.get("fact") or row.get("content") or "").strip()
            if not text:
                continue
            kw_rows.append(row)
        kw_rows.sort(key=self._row_decay_weight, reverse=True)  # 稳定：等权重保持喂入序
        for row in kw_rows:
            text = str(row.get("fact") or row.get("content") or "").strip()
            raw_id = row.get("id")
            _remember(
                text,
                int(raw_id) if raw_id is not None else None,
                "keyword",
                base=row,
            )

        # vector 路：复核收集 (text, fact_id)，经组感知回读取权重后层内降序。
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
        """向量路层内按衰减权重稳定降序；缺组感知回读面（旧替身）保持喂入序。"""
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
        """
        检索记忆上下文 — 并行检索三层记忆，**全部按会话/user_key 隔离**。

        2026-09-21 生产串台修复：旧实现 working/episodic/semantic/pending/
        reflections 均无用户过滤，多用户并发时会把他人事实/回忆注入当前 prompt。
        """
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
        # 没有可信会话就没有私人上下文；不得将缺省值转换成全库检索。
        if not session_id:
            return context

        # 1. 工作记忆：分桶后直接按会话取；桶空回落 DB 会话历史
        try:
            if session_id:
                context["working"] = self._load_session_history(session_id, limit=10, character_id=character_id)
            else:
                context["working"] = []
        except Exception as e:  # noqa: BLE001
            logger.debug("Working memory retrieve failed: %s", e)
            context["working"] = []

        # 2. 情景记忆 — 按 session_id 过滤向量元数据
        start_episodic = time.perf_counter()
        try:
            episodic_results = self.episodic.search(
                query, top_k=top_k, session_id=session_id, character_id=character_id
            )
            context["episodic"] = episodic_results
        except Exception as e:  # noqa: BLE001
            logger.warning("Episodic retrieval failed, degraded: %s", e)
        elapsed_episodic = time.perf_counter() - start_episodic

        # 3. 语义检索 — 强制 user_key（有会话时禁止全库 search_facts）
        #    这里是事实召回的**唯一合并点**：`semantic.search` 分别返回
        #    `structured`（FTS/关键词）与 `vector`（语义近邻）两路。旧实现只取
        #    structured，向量一路在管线入口被整段丢弃——关键词查不到的旧事实即便
        #    语义命中也进不了 prompt（且写入侧 P1-12/块E 已把向量通道修通，
        #    等于「写进去了、永远读不出」）。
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

        # 3b. 结构化事实补充（降级回退）— 只认当前会话 user_key
        #     口径标注：这一路是「最近事实」，**不是**语义召回，出处记为
        #     recent_fallback，供预算与回放区分「靠语义找回」与「只是最近写过」。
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

        # 3c. 恒常事实补锚 — 话题切换轮也保证居住环境等长期属性在注入面
        #     （2026-10-12 生产事故：召回命中了别的事实 → recent_fallback 不触发，
        #     恒常事实整轮缺席；出处记 durable_anchor 供回放区分）。
        if uk:
            self._anchor_durable_facts(context, uk)

        # 4. 记忆反思洞察 — 按会话过滤
        try:
            context["reflections"] = self.reflection.get_insights(
                query=query, top_k=3, session_id=session_id, character_id=character_id
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("Failed to get reflections: %s", e)
            context["reflections"] = []

        return context

    def get_recent_context(self, n: int = 3, session_id: str = "", character_id: str = "") -> str:
        """获取最近对话上下文文本（会话隔离，2026-09-20：改读 DB 真源）"""
        sess = session_id or self.working.session_id
        recent = self._load_session_history(sess, limit=max(n, 6), character_id=character_id)[-n:] if sess else []
        return "\n".join(
            f"{m.get('role', '?')}: {m.get('content', '')}" for m in recent
        )

    def daily_maintenance(self) -> str | None:
        """
        每日维护

        流程：
        1. 应用遗忘模型（exponential / threshold）
        2. 生成每日摘要
        3. 清理低置信度事实
        """
        try:
            # 1. 遗忘
            self._apply_forgetting()

            # 1.5 衰减写回（2026-10-12）：confidence-only（不刷 updated_at 衰减
            # 时钟）；恒常事实豁免；下限 DECAY_WRITEBACK_FLOOR；单轮 ≤500 行。
            self._decay_writeback()

            # 2. 生成每日摘要 — 按会话分桶，禁止全员混写（2026-09-21 隔离）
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

            # 3. 清理低置信度事实
            self._cleanup_low_confidence_facts()

            # 3.5 数据生命周期维护（2026-11-21）：
            #     - 回收站 TTL 出库（restore_before + 宽限期 → 物理删，先备份）
            #     - 失效删除水位裁剪（早于最小相关 chat id 的已确认水位归档）
            #     - 存量精确同文去重（生产 1361/1367 类重复）
            # 维护方法缺失时跳过（旧替身/单测 fake sm 不要求实现全套）。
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

            # 4. 抽取积压续跑（缺陷 C）：以持久化水位全量扫描，
            #    兜住"长期低频 / 重启前未达阈值 / 失败后无新轮"三类停摆会话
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
        # 2026-09-20 根因修复：对话上下文的唯一真源改为**持久化 chat_history 表**，
        # 不再读全局 RAM deque。旧实现三重缺陷（生产实证 2026-09-20）：
        # ① 重启即失忆——deque 是进程内存，服务重启后历史为空，用户上午聊的
        #   「答应提醒起床」下午全忘（日志 hist_msgs 归零实证）；
        # ② 跨会话串扰——deque 不带 session 标签，两个好友同时聊天时消息互相
        #   混入对方上下文（违反多用户隔离硬约束）；上下文供给已改读 DB 会话真源。
        # ③ 历史裸形态遗留：owner 会话不再并入裸 peer 历史（2026-09-21）。
        # working deque 保留给后台归档/情景记忆任务，不再承担上下文供给。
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
        """B-d：跨会话尾巴（delegate structured_memory）。"""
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
        """从 chat_history 表按会话加载最近对话（**严格会话隔离 + 归属完整**）。

        2026-09-21 重扫（与「模型分不清谁说的」直接相关，三处根治）：

        ① **删除内容去重**：旧实现把结果塞进以 ``(created_at, content)`` 为键的
           dict —— 秒级时间戳下，**内容相同的两条消息被静默折叠成一条**
           （连续两条"嗯"、"好的"只剩一条），上下文缺句。
        ② **排序改用 `id`**：`created_at` 只有秒精度，用户与角色的同秒消息
           相对次序不保证（"谁先说的"取决于扫描方向）→ 现由存储层按
           AUTOINCREMENT 的 `id`（= 写入序）判序。
        ③ **不再丢弃归属**：返回体带 ``character_id`` / ``user_key`` /
           ``turn_id`` / ``channel`` / **真实 importance**（旧实现硬编码 0.5，
           属假指标）；下游据此可把每句归到具体角色，切换角色不再继承他人台词。

        owner 形态 `N:peer@im.wechat` **只读自己的 session_id**，禁止并入裸 peer
        遗留历史（旧双形态合并会让同一 peer 下多个 owner 看见同一批消息）。
        """
        if not session_id:
            return []
        try:
            if character_id:
                rows = self.sm.get_chats_by_session_limit(
                    session_id, limit, character_id=character_id,
                )
            else:
                # 不传角色时保持旧签名调用（兼容未升级的 StructuredMemory 替身）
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

    # ── V1 兼容接口 ──────────────────────────────────────

    def get_memory_context(
        self,
        n_chats: int = 10,
        affinity_level: int = 0,
        session_id: str = "",
        character_id: str = "",
    ) -> dict[str, Any]:
        """V1兼容：获取当前对话需要的记忆上下文

        包 Q · B-c：注入条数 k = min(4 + ceil(level/2), 10)；
        优先 relationship/commitment > preference > 普通 fact。

        2026-09-20 全仓复核：`recent_chats` 与事实归属必须按会话隔离——
        旧实现 `get_recent_chats` 读全局表，多用户并发时会把他人聊天
        注入当前用户的记忆上下文（违反隔离硬约束）。
        """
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
            # 完整隔离：只注入当前会话归属的事实（user_key 从 session 澄清）
            uk = _user_key_from_session(sess)
            facts = self.sm.get_facts(min_confidence=0.3, user_key=uk, limit=50)

            def _prio(row: dict) -> float:
                # 恒常事实（居住环境等长期属性）仅次于关系/承诺：低亲和度
                # 小窗口也不得把它挤出注入面（2026-10-12 生产事故）。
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
            # B4：被注入上下文即算一次「回忆」→ access_count+1
            ids = [f.get("id") for f in selected if f.get("id") is not None]
            if ids and hasattr(self.sm, "increment_fact_access"):
                try:
                    self.sm.increment_fact_access(ids)
                except Exception as ie:  # noqa: BLE001
                    logger.debug("increment_fact_access failed: %s", ie)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to get facts: %s", e)

        try:
            # 2026-09-21：日记/情绪趋势按会话隔离写读（键 = user_key|本地日）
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
        """V1兼容：获取格式化的记忆上下文文本（用于注入 prompt）

        包 Q · B-c 标题：# 关于用户 / # 最近话题 / # 我们之间
        """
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

    # ── 遗忘模型路由 ─────────────────────────────────────

    def _apply_forgetting(self) -> int:
        """根据遗忘模型路由应用遗忘。

        2026-10-12 遗忘链根治：旧实现经 get_facts(``updated_at DESC LIMIT 1000``)
        只评估**最新窗**——存量超窗后最老事实永生。现走
        ``iter_active_facts_oldest_first`` id 升序游标全覆盖（删除与游标前向
        推进安全共存）；缺游标面的旧替身/旧库回退旧 get_facts 路径（兼容面，
        test_memory_pipeline 系替身仍工作）。
        """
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
                    # 2026-09-22 修复：时间输入统一经 _fact_age_days —— 旧实现 naive/aware
                    # 相减恒抛 TypeError 被 except 吞成 30.0，按龄遗忘整体失效（见其 docstring）。
                    days_old = _fact_age_days(fact.get("updated_at"))

                    importance = fact.get("confidence", 0.5)
                    access_count = fact.get("access_count", 0)

                    should_remove = False
                    if self._forgetting_model == "exponential":
                        # B4：access_count 进入权重（越回忆越牢）
                        should_remove = self.forgetting.should_delete(
                            importance, days_old, access_count=access_count
                        )
                    elif self._forgetting_model == "threshold":
                        should_remove = not self.scorer.should_retain(
                            importance, days_old, access_count
                        )

                    if should_remove:
                        try:
                            # B5：进回收站再删主表行（数据只增不减，可 restore）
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

    # ── 内部方法 ──────────────────────────────────────────

    def _do_fact_extraction(self, session_id: str, character_id: str = "") -> int:
        """按数据库水位认领来源；旧适配器才回落_load_session_history。"""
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
        """以持久化水位盘点积压并派发续跑（缺陷 C，2026-09-27）；返回派发对数。

        进程内计数只惠及"正在收消息"的会话；长期低频会话与失败后无新轮的
        积压靠本 sweep 兜底。`_do_fact_extraction` 自身按租约逐窗认领、直到
        水位追平已写入来源；多 worker 并发 sweep 由 claim 租约互斥天然幂等。
        """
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
        """执行事实提取（V1 FactExtractor + V2 ConflictDetector）

        集成选择性记忆：通过 should_store_as_fact 过滤敷衍消息，
        避免把"没事/还行"等无信息量内容提取为事实。
        B3：`extraction_enabled=false` 时整段跳过（配置可关）。
        """
        if not getattr(self._config, "extraction_enabled", True):
            logger.debug("Fact extraction disabled by config memory.extraction_enabled")
            return 0
        count = 0
        _uk = _user_key_from_session(session_id)
        try:
            # 隔离：只抽取**本会话**消息。旧实现读全局 get_recent_chats(10)，
            # 多用户并发时会把他人消息提取后写进当前 user_key（违反隔离硬约束）。
            recent = source_rows if source_rows is not None else self._load_session_history(session_id, limit=40, character_id=character_id)
            # 选择性记忆：过滤掉敷衍且无情感的消息
            # 2026-09-20 修复：该 now 会被传入 should_store_as_fact → _is_late_night，
            # 属墙钟判定，须用本地时间（原先 UTC 使深夜规则整体错位 8 小时）。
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
                # 选择性记忆：对提取出的事实文本再次校验（防止规则模式误提取敷衍词）
                if not self.should_store_as_fact(fact.get("fact", ""), now):
                    continue

                # 冲突检测（P1-13：按本人 user_key 隔离，禁止跨用户判冲突）
                conflict = self.conflict_detector.check_conflict(
                    fact["fact"], fact.get("category", "general"),
                    user_key=_uk,
                )
                if conflict:
                    # 近邻只是待核查候选，不是矛盾结论，尤其不能丢弃用户的新更正。
                    logger.debug("相似事实候选保留，等待明确更正工具处理 user=%s", _uk)

                # B-b：near-dup 由 add_fact 内部 UPDATE 强化，不再「查到就 continue」
                # （旧逻辑 search_facts 任一命中即跳过 → 重复事实永不 reinforce）。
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

        # 记忆反思：事实足够时生成更高层洞察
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
        """成功回执后只确认该角色快照，不清掉并发追加的消息。"""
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
        """衰减权重写回 confidence（遗忘模型的「软」半边，与判死互补）。

        2026-10-12 记忆域批 item1-c：confidence 此前全部变更路径都是抬升
        （near-dup max / curator），``ForgettingManager.retrieval_weight`` 零写回者
        ——「久未强化者沉底」只在删除路径生效。本方法按衰减权重把**未判死**的
        行置信度写回下降：
        - confidence-only UPDATE（不刷 updated_at——衰减时钟自刷新=永生）；
        - 恒常事实（``is_durable_env_fact``）豁免：居住环境等长期属性不衰减；
        - 下限 ``DECAY_WRITEBACK_FLOOR``：不把行推入检索过滤线以下（已在底线
          及以下的行不抬升不写回，判死仍由遗忘链 ``should_delete`` 承担）；
        - 单轮限速 ``DECAY_WRITEBACK_MAX_ROWS`` 行（id 升序，最老先写）；
        - 缺游标/回写面的旧替身：hasattr 静默跳过（不得进异常兜底产告警噪声）。
        """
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
        """清理低置信度事实（游标全覆盖；缺面回退旧最新窗路径兼容替身）。

        2026-10-12 遗忘链根治：旧实现固定取**最新 50 条**、首窗无低置信即
        break 早退——老页低置信行永生。游标面可用时扫全部 active 行；旧替身
        （test_memory_pipeline 系）回退旧窗口算法保持兼容。
        """
        iter_fn = getattr(self.sm, "iter_active_facts_oldest_first", None)
        if iter_fn is None:
            # 兼容路径：旧最新窗算法原样保留（替身依赖）
            try:
                batch_size = 50
                max_batches = 20  # 安全上限，防止无限循环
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

    # ── 健康检查 ──────────────────────────────────────────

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
        """关闭后台线程池，释放资源。"""
        if hasattr(self, "_executor") and self._executor is not None:
            try:
                self._executor.shutdown(wait=True)
                logger.info("MemoryPipeline 后台线程池已关闭")
            except Exception as e:  # noqa: BLE001
                logger.warning("MemoryPipeline 关闭线程池异常: %s", e)
