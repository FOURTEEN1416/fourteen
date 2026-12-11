"""优化版对话编排器 — 核心对话处理与组件编排

模块结构：
- 本文件：``OptimizedOrchestrator`` 主类，负责 ``__init__`` / 会话锁 / 上下文准备 /
  ``process_message`` / 健康检查等核心流程。
- ``orchestrator._init_mixin._InitPhasesMixin``：``initialize`` 阶段化拆分
  （``initialize`` 直接调用 8 个 ``_init_*``，``_init_memory_and_rag`` 再级联
  ``_init_ase_and_scheduler`` / ``_init_tools`` / ``_init_rag``，共 11 个阶段方法）。
- ``orchestrator._stream_mixin._StreamPipelineMixin``：``process_message_stream`` SSE 流式。

Mixin 通过 ``self.components`` 与主类共享状态，公共 API 100% 兼容。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import threading
import time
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
from tools.base_tool import ToolResult
from utils.health_check import _is_healthy
from utils.inbound_context import current_message_id
from utils.llm_bridge import current_llm, request_scoped_llm

logger = logging.getLogger("orchestrator.optimized")
project_root = Path(__file__).resolve().parent.parent

# ── 会话排队参数（2026-09-19）──
# 同一 session 的两条消息必须**串行**（情感引擎 / 记忆状态不可并发写），但
# 「串行」不等于「丢弃」。微信场景下用户连发两条是**常态**，而旧实现在锁被占用时
# 直接返回「处理中, 请稍候...」—— 既把用户刚发的这句话整个丢掉，又用机器口吻播报状态
# （慢 provider 下几乎条条触发）。改为有界排队后，用户会依次收到两条**真实回复**，
# 这也正是真人的做法：先看完两条，再逐条回。
# 等待上限取 60s：上层 `wechat_connector._call_user_manager` 的共享循环桥接超时是 120s，
# 须给本轮生成留出余量，否则排队会把生成预算吃光。
_SESSION_QUEUE_TIMEOUT = 60.0
_SESSION_QUEUE_POLL = 0.2

# ── 准备阶段检索预算（W2 缺陷 D，2026-09-27）──
# 旧实现记忆检索 to_thread+gather 无界，检索挂死会烧穿整轮生成预算（30s），
# 而唯一可见性是 memory_pipeline 检索**完成之后**的 slow 事后日志。现在在
# 消费侧设界：超时即放弃本轮记忆（降级空记忆继续生成），并即时记一条
# WARNING。线程不可杀——被超时的 to_thread 会在默认执行器（有界 worker）
# 里自然跑完，不会堆积无限线程；连续超时应优先排查检索后端而非加预算。
MEMORY_RETRIEVE_TIMEOUT_SECONDS = 10.0
RAG_RETRIEVE_TIMEOUT_SECONDS = 10.0

# ── 话题状态快照预算（2026-10-27 话题状态机）────────────────────────────
# pre-turn 只读快照：内层 SQLite busy_timeout=50ms（utils.topic_state），
# 外层 wait_for 200ms 硬上限。超时/缺表/库锁 → 空快照降级，绝不拖首字。
TOPIC_SNAPSHOT_TIMEOUT_SECONDS = 0.2


def _attach_topic_state(memory_context: Any, snapshot: Any) -> Any:
    """把 topic snapshot 的 ``text`` 挂到 ``memory_context``（不改变其他键）。

    纯函数，便于单测。非空字符串形态保持原样：``persona_service`` 只消费
    dict 键 ``topic_state_text``，字符串本来就会被丢弃，不在本批扩大改动面。
    """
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

# ── 拟人节奏：supersede 序号（P0-B，2026-10-27）────────────────────────
# 阅读延迟期间同一会话又来了新消息 → 旧回合静默取消（不再生成/发送），由
# 新回合回答最新那条，避免「旧答案迟到 + 双回复」。序号是**进程内**的
# （每 worker 独立）：微信会话通常固定落在同一 worker；跨 worker 的连发属
# best-effort（新消息会正常排队生成，最多多一条回复，不会双回复同一条）。
_SUPERSEDE_SEQ: dict[str, int] = {}
_SUPERSEDE_SEQ_LOCK = threading.Lock()


def _bump_supersede_seq(session_id: str) -> int:
    """登记一次消息到达（进程内序号 +1），返回新序号。"""
    with _SUPERSEDE_SEQ_LOCK:
        _SUPERSEDE_SEQ[session_id] = _SUPERSEDE_SEQ.get(session_id, 0) + 1
        return _SUPERSEDE_SEQ[session_id]


def _supersede_seq(session_id: str) -> int:
    """读取当前到达序号（无记录 = 0）。"""
    with _SUPERSEDE_SEQ_LOCK:
        return _SUPERSEDE_SEQ.get(session_id, 0)


def _history_idle_ms(history: list | None) -> int | None:
    """会话历史最后一条消息距现在的毫秒数；无可用时间戳 → ``None``。"""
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

# ── LLM 预算阶梯（2026-10-21 FIX-1）──
#
# 🔴 不变量：``PROVIDER_READ_TIMEOUT_SECONDS ≤ TOOL_GATE_LLM_TIMEOUT_SECONDS
# ≤ MAIN_CHAIN_LLM_TIMEOUT_SECONDS``（由 ``tests/test_tool_gate_llm_budget.py::
# test_timeout_ladder_invariant`` 钉死）。
#
# 缺口的由来：agnes 读超时提到 40s（质量悬崖批）、主链外层提到 60s，但工具终审
# 那一跳仍是写死的 15s —— 慢 agnes 在工具闸白烧 15s 被杀（且失败不重试），随后
# 同一轮又进主链等第二次，单轮多出一段**纯浪费的串行时间**（生产 17:46:13
# `[tool_gate] L1 判决` 与该轮 `[prompt] total=7976` 同秒落盘，证明 L1 在关键
# 路径上）。三档改成具名常量后，规则可被断言、可被单点调整。
#
# 供应商读超时镜像 ``config/llm_providers.json`` → 首选供应商（agnes）
# ``request_timeout``；配置改了必须同步此常量（同文件用例会验一致性）。
PROVIDER_READ_TIMEOUT_SECONDS = 40.0
# 工具闸消费**完整**的供应商读预算：健康但慢的响应（agnes 实测 P90 ~40s）应当
# 在闸内拿到结果，而不是被 15s 砍掉后到主链再等一次。
TOOL_GATE_LLM_TIMEOUT_SECONDS = 40.0
# 主链外层 = 供应商读预算 + 降级位窗口（agnes 40s 用尽后切智谱仍需时间）。
MAIN_CHAIN_LLM_TIMEOUT_SECONDS = 60.0

# ── 轮次级 LLM 预算总账（2026-10-21 FIX-3）──
#
# 背景：单轮至少三跳串行 LLM（并行段情绪引擎 self-regen、工具闸 L1、主链），
# 但「一轮回复最多能花多少 LLM 时间」此前**没有单一 owner** —— 各跳各自写死
# 自己的额度（工具闸/主链/流式/画像同步/记忆检索各一套）。后果就是「提了一个
# 单跳阈值，整轮耗时反而更长」，且排障时无法回答「这轮为什么这么慢」。
#
# 🔴 不变量：``TOOL_GATE_LLM_TIMEOUT_SECONDS + MAIN_CHAIN_LLM_TIMEOUT_SECONDS
# ≤ TOTAL_TURN_LLM_BUDGET``（由 ``tests/test_turn_llm_budget.py::
# test_turn_budget_covers_all_hops`` 钉死）。各跳取
# ``min(单跳额度, remaining_turn_llm_budget(deadline))`` —— deadline 在**拿到
# 会话锁之后**建立（会话排队等的是并发，不是 LLM 时间，不应计入 LLM 预算）。
#
# 取值 100s = 工具闸 40s + 主链 60s：覆盖「晋级工具闸被慢 agnes 拖满 + 主链再
# 走一次降级链」的最坏健康路径。再往上就顶到上层 120s 共享循环桥接超时了
# （见 `_SESSION_QUEUE_TIMEOUT` 注释里的 wechat_connector 桥接口径）。
TOTAL_TURN_LLM_BUDGET = 100.0


def remaining_turn_llm_budget(deadline: float | None) -> float:
    """本轮 LLM 预算的剩余秒数（deadline 递降传递的取数入口）。

    ``None``（后台任务 / 老调用方 / 单测直接调私有方法）→ 返回整额，
    保持原行为不变。过期 → 0.0（调用方按 0 收紧，落到各自的失败兜底：
    工具闸降级主链、主链走 timeout 旁路句）。

    ⚠️ 刻意不设地板值：预算耗尽就该尽快失败并把预算让给后续跳，而不是「再多
    给几秒」把上层的桥接超时一起烧掉（那正是本轮要根治的形态）。
    """
    if deadline is None:
        return TOTAL_TURN_LLM_BUDGET
    return max(0.0, float(deadline) - time.monotonic())


def _memory_recall_available(components: dict[str, Any] | None) -> bool:
    """registry 里是否真有 ``memory`` 工具（能力声明的唯一判定函数）。

    2026-10-21 R3：能力声明必须按**真实可用性**渲染 —— ``memory`` 工具只在
    ``config/system.yaml`` 的 ``builtin_tools`` 里声明且 ``structured_memory``
    在位时才注册（``orchestrator/_init_mixin.py::_init_tools``）。把判定收在
    这里，防止 prompt 侧、API 侧各写一套「能不能查」的猜测（复核条目 #4）。

    任何异常一律按「不可用」处理（宁可不声明，也不声明一个不存在的通道）。
    """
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
    """本轮是否走「语音条」通道（2026-11-08 用户裁决：仅发语音条，不发文字气泡）。

    三条件缺一不可：要语音（显式词表命中，或 `force=True` 表示 L1 LLM 已裁决）
    + 正文够长（≥8 字，短招呼转语音无意义）+ 语音组件**真实可用**（TTS 初始化
    成功）。判定收在模块级纯函数里，便于确定性测试；合成失败由调用方回落文字
    （不静默丢内容）。
    """
    return (
        (force or bool(_detect_voice_request(user_msg)))
        and len(str(reply or "")) >= 8
        and voice_mgr is not None
        and hasattr(voice_mgr, "synthesize")
        and bool(getattr(voice_mgr, "enabled", False))
    )


#: LLM 自主语音冷却（2026-11-08 语音 LLM 化批）：隐式语境命中且 L1 判同意时，
#: 同一会话 window 秒内只发一次——防「每轮都判该用声音」烧额度。显式请求不受限。
_VOICE_AUTO_COOLDOWN_SECONDS = 600.0
_voice_auto_last: dict[str, float] = {}
_voice_auto_lock = threading.Lock()


def _voice_auto_allowed(session_id: str, *, now: float | None = None) -> bool:
    """LLM 自主语音的会话级冷却闸（放行即记账；原子）。"""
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
    """测试用：清空自主语音冷却账。"""
    with _voice_auto_lock:
        _voice_auto_last.clear()


# ── 主链 agent 化（2026-11-08 用户裁决）──────────────────────────────
# 用户原话：能力不能停在字段匹配，要 LLM 自己决定调不调工具。落地=主链
# 本轮直接带 registry 工具 + send_voice，LLM 命中即服务端执行、结果回喂、
# 重新生成（≤MAX_ROUNDS 跳）。回滚一行：MAIN_CHAIN_AGENT_ENABLED=False。
#
# 与 L1 工具闸的分工（同一条链上的两道闸，别重复执行）：
#   - L0 晋级 → L1 终审：预处理（澄清 ask_user / 落库类副作用），结果随
#     system 注入主链（既有行为不变）；
#   - L1 未产出工具结果时 → 主链 agent 循环补上「边聊边调」的能力；
#   - 有附件（图片）的轮不走循环：多模态消息与工具回喂的消息形态在部分供应商
#     上不兼容，图片轮保持单次生成（rollback 语义也更好）。
MAIN_CHAIN_AGENT_ENABLED = True
MAIN_CHAIN_AGENT_MAX_ROUNDS = 2
#: 主链单跳读预算（每跳都从轮次剩余预算里取小，不会突破 TOTAL_TURN_LLM_BUDGET）。
MAIN_CHAIN_AGENT_ROUND_TIMEOUT_SECONDS = 45.0


def _tools_inline_available(components: dict[str, Any] | None) -> bool:
    """主链是否真能直接调工具（能力声明的唯一判定函数）。"""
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
    """语音合成组件是否真实可用（能力声明的唯一判定函数，2026-11-08 语音案）。

    与 `_memory_recall_available` 同纪律：能力声明必须按**真实可用性**渲染。
    生产实证（2026-11-08 01:25）：TTSManager 因缺 MiMo Key 初始化失败 →
    ``components["voice"]`` 为 None → 用户问「可以给我发语音吗」模型只能幻觉
    「手边哪来麦克风」。判定收在这里，与 prompt 侧单一真源对齐。

    任何异常一律按「不可用」处理（宁可不声明，也不声明一个发不出的语音）。
    """
    try:
        voice = (components or {}).get("voice")
        return bool(voice) and bool(getattr(voice, "enabled", False))
    except Exception:  # noqa: BLE001
        return False


def strip_internal_identifiers(text: str) -> str:
    """剥掉回复正文里泄漏的内部标识（会话键 / user_key / call_id 形态）。

    2026-10-21 R3：``MemoryTool`` 的返回体带 ``user_key``（``tools/builtin/
    extra_tools.py:103``），L1 工具信封会把它送进 prompt；模型回显时就可能把
    ``2:alice@im.wechat`` 这类内部会话键写进给用户看的话里。出站守卫此前不拦。

    ⚠️ owner 说明：该规则的**自然 owner** 是
    ``utils/prompt_sanitize.terminal_reply_guard``（所有出站收口的单一真源）；
    本次任务的文件白名单不含该文件，故先落在编排层唯一出口 ``_finalize_reply``
    （流式与非流式共用）。**下批应迁入 prompt_sanitize**；在此之前不得在别处
    再造第二份实现。

    只匹配「像内部标识」的形态，不碰正常中文/英文。
    """
    import re

    s = str(text or "")
    if not s:
        return s
    before = s
    # 1) 会话键（微信侧 owner:peer@im.wechat / peer@im.wechat）
    s = re.sub(r"(?<![\w.])[\w.:-]*@im\.wechat\b", "", s)
    # 2) JSON 形态的键值对（含引号）
    s = re.sub(
        r'["\']?(?:user_key|call_id|turn_id|reply_id|session_key)["\']?\s*:\s*'
        r'["\'][^"\']*["\']',
        "",
        s,
    )
    # 3) 裸赋值形态（值到空白/中文标点/括号为止）
    s = re.sub(
        r"\b(?:user_key|call_id|turn_id|reply_id|session_key)\s*[=:]\s*[^\s，。！？；、)）\]]*",
        "",
        s,
    )
    # 4) 残留清理：空括号、括号内只剩逗号/空白、多余空白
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
    """
    优化版对话编排器 (fast 模式)

    简洁流程: 安全→PII脱敏→注入检测→情感→记忆→RAG→LLM→输出安全→存储→ASE
    """

    # 请求级情绪引擎缓存配置（与 session 锁同构：TTL 优先，其次按最久未访问淘汰）。
    # 旧实现只在 shutdown() 里整体清空，运行期**只增不减** —— 每个
    # (session_id, character_id) 组合都会常驻一个 EmotionEngine（含 500 条情绪历史），
    # 长跑服务下随会话数无界增长。
    _MAX_REQUEST_ENGINES = 256
    _REQUEST_ENGINE_TTL_SECONDS = 3600  # 1小时无使用后回收

    def __init__(self, character_manager=None, **_kwargs):
        self.components: dict[str, Any] = {}
        self._initialized = False
        # per-session 异步锁：委托给 SessionLockManager（TTL 缓存 + 淘汰的唯一 owner）。
        # 旧实现把同一套逻辑（常量/计数器/清理算法）在本类内联复制了一份，
        # 与 orchestrator/session_locks.py 完全重复 —— 两处必然漂移。
        self._session_lock_manager = SessionLockManager()
        self._executor = None  # 延迟初始化的共享线程池
        self._bg_executor = None  # 延迟初始化的后处理串行线程池（见 _get_background_executor）
        # 同会话画像更正必须保序执行；在飞不再等于丢弃后续输入。
        self._profile_sync_tails: dict[str, Any] = {}
        self._profile_sync_lock = threading.Lock()
        # Web/API 调用未经过 UserManager 时，也必须按“会话 × 角色”隔离情绪状态。
        # 外部显式传入 emotion_engine（如微信 UserManager）时仍优先使用外部实例。
        self._request_emotion_engines: dict[str, EmotionEngine] = {}
        self._request_emotion_engines_lock = threading.Lock()
        # 每个请求级引擎的最近访问时间，用于 TTL/最久未访问淘汰（见 _cleanup_expired_request_engines）
        self._request_emotion_engines_access: dict[str, float] = {}
        self._request_engine_cleanup_counter: int = 0
        # 后台 task 引用集合（避免被 GC 回收，asyncio.create_task 文档要求）。
        # 必须为实例变量；若为类变量会导致多实例共享同一集合引发 race condition。
        self._background_tasks: set[Any] = set()
        # 话题状态 judge 专用串行池（2026-10-27）：与 after_chat 池隔离，
        # 8s 卡住时不堵塞后续会话的记忆后处理。
        self._topic_judge_executor = None
        # 计数反诘模块：跟踪用户连续说"没事"等敷衍词的次数
        from my_character.counter_rebuttal import CounterRebuttal
        self._counter_rebuttal = CounterRebuttal()
        # 角色管理器：可从外部注入，也可在 initialize() 中由 ConfigLoader 创建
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
        """后处理专用线程池（单线程、串行）。

        `_after_process` 需要在后台跑 `memory.after_chat`（内部有
        async→sync 桥接，在主循环线程里会自死锁）。旧实现**每条消息**
        `threading.Thread(...).start()` 新建一个线程：
        高并发下线程数随消息量线性增长，线程创建/销毁本身也是开销，
        且与 memory 的 SQLite 写竞争（多个 after_chat 并发写同一库）。
        改为复用单线程 executor：串行化后处理，线程数恒定。
        """
        if self._bg_executor is None:
            import concurrent.futures
            self._bg_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="opt_after"
            )
        return self._bg_executor

    def _get_topic_judge_executor(self):
        """话题 judge 专用单线程池（2026-10-27）。

        与 `_bg_executor` 隔离：judge 8s 硬超时期间不占用 after_chat 串行队列，
        后续会话的记忆后处理照常推进。
        """
        if self._topic_judge_executor is None:
            import concurrent.futures
            self._topic_judge_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="opt_topic_judge"
            )
        return self._topic_judge_executor

    def shutdown(self):
        """关闭 OptimizedOrchestrator 并释放资源。

        注意: 必须调用此方法以确保 ThreadPoolExecutor / 调度器正确关闭，
        避免程序退出时线程池或后台线程资源泄漏。
        """
        # 话题 judge 池最先关（wait=False：不拖停机；进行中的 judge 由 8s 硬超时兜底）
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
            # wait=True：确保退出前把已入队的 after_chat（记忆落盘）写完
            self._bg_executor.shutdown(wait=True)
            self._bg_executor = None
            logger.info("OptimizedOrchestrator 后处理线程池已关闭")

    # ── backward-compatible property aliases (for rest_api etc.) ──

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

    # ── 组件快捷访问器 ──

    @property
    def _llm(self):
        return self.components.get("llm")

    @property
    def _safety(self):
        return self.components.get("safety")

    @property
    @staticmethod
    def _run_async(coro) -> Any:
        """安全运行协程，支持有/无事件循环两种情况。

        代理到 common.async_utils.run_async，保持向后兼容。
        """
        from utils.async_utils import run_async
        return run_async(coro)

    def invalidate_character_persona_cache(self, character_id: str | None = None) -> None:
        """清除角色卡人设缓存（character_id 为 None 时清空全部）。

        2026-09-21 唯一身份路径：这里**不再**自建第二套人设缓存。角色卡的读取与
        mtime 感知缓存唯一 owner 是 `PersonaService._load_character_card`；本方法
        只把 API 侧（角色增/删/改）的失效请求转发给它。
        """
        invalidate = getattr(
            self.components.get("persona"), "invalidate_character_cache", None
        )
        if callable(invalidate):
            invalidate(character_id)

    def _get_affinity_level(self, emotion_state: Any) -> int:
        """从 emotion_state 中提取整数好感度等级（0-8）。"""
        if emotion_state is None:
            return 0
        affinity = getattr(emotion_state, "affinity", 0)
        if isinstance(affinity, dict):
            return int(affinity.get("level", 0))
        try:
            return int(affinity)
        except (TypeError, ValueError):
            return 0

    # （旧 _tool_intent_names 关键词裁决已删除：关键词从"裁决"降级为"晋级"，
    #  规则 owner 迁至 orchestrator/tool_gate.should_escalate —— 2026-09-20）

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
        """执行一次工具调用（L1 终审与主链 agent 循环的唯一 owner）。

        2026-11-08 主链 agent 化批：从 `_run_tools_if_needed` 的闭包里抽出——
        同一份归属注入、send_voice 伪工具拦截、异常兜底与调用入账，禁止两处各写
        一套（否则「主链能调但账本不记」这类漂移会静默发生）。
        """
        import uuid as _uuid

        fn = tc.get("function", {}) if isinstance(tc, dict) else {}
        name = fn.get("name", "") if isinstance(fn, dict) else ""
        args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
        call_id = str(tc.get("id") or _uuid.uuid4().hex[:12])
        try:
            args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            args = {}
        # 语音裁决伪工具（无 registry 执行体）：置位本轮决策后返回回执，
        # 不进 tools.dispatch（否则会因「未知工具」被记一次失败）。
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
        # 服务端注入调用归属（仅声明需要的工具；不由 LLM 决定归属）
        tool_inst = (
            tools.registry.get(name)
            if tools is not None and hasattr(tools.registry, "get") else None
        )
        if tool_inst is not None and getattr(tool_inst, "wants_call_context", False):
            # turn_id：事实/画像写入口的来源水位与回执归属（W4 缺陷 B）
            # message_id：入站消息身份（缺陷 I）——副作用幂等的去重键成分，
            # 服务端注入，LLM 不可决定。
            # character_id（2026-11-21 验收修复）：画像/称呼闸
            # （shisi/agent_plane/runtime.py 写侧门）按 character_id 判别
            # 「角色卡自称 → 改存 user_calls_ai」。缺它时 L1/主链
            # update_user_profile 的闸门永不触发（与画像同步路径不一致）。
            args["_meta"] = {
                "session_key": session_key, "user_id": user_id,
                "turn_id": str(turn_id or ""),
                "message_id": current_message_id(),
                "call_id": call_id,
                "character_id": str(character_id or ""),
            }
        # ── agent_core 影子账本（B-1，2026-11-11）：模型请求的这次调用 ──
        # 锚点在 send_voice 提前 return 之后（伪工具不是 registry 工具，不进账本）。
        # 轮次身份**必须** turn_key()：形参 turn_id 来自 ctx['ax_turn_id']，
        # process_message 调 _prepare_context 未传 turn_id ⇒ 实得随机 UUID，
        # 拿它当轮次会与入站/出站对不上（replay 永远拼不出完整一轮）。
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
        # ── agent_core 影子账本：调用结果 + 提醒承诺 ──
        # 承诺是「我答应过要做什么」的唯一影子源：`set_reminder` 成功才写，
        # reminder_id 为确定性去重键（同 call 重放不产生第二行）。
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
                        # 提醒工具返回的是北京时间展示串；承诺账本存 UTC，
                        # 在写边界转换一次（2026-11-21 时间口径统一批）。
                        due_at=local_text_to_utc_text(_ac_data.get("trigger_time")),
                        source_turn_id=_ac_turn2,
                        ref=f"reminder:{_ac_rid}" if _ac_rid else "",
                        dedupe_key=f"reminder:{_ac_rid}" if _ac_rid else "",
                    )
        except Exception as _agent_exc:  # noqa: BLE001
            logger.debug("[agent_core][step=hook_tool_result_skipped] %s", _agent_exc)
        # 缺陷 I：逐调用入账（call_id/结果状态/关联轮），回放可定位失败调用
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
        # 2026-11-21 可观测性批：结果与调用一一对应（同一 call_id），
        # 主链 tool loop 与 L1 都走本方法，天然覆盖两条路径。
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
        """主链 agent 循环：LLM 本轮自主调工具 → 结果回喂 → 重新生成。

        返回 ``(reply, ran)``：``ran=False`` 表示未启用/无工具/首次调用即失败 ——
        调用方走旧的主链单跳路径（fail-open）。``ran=True`` 表示本轮生成已由
        本循环完成（无工具调用时也在首跳返回正文，**不得再调一次主链**），
        此时 ``reply`` 为空属极端情况（超轮次且收尾失败）→ 调用方兜底。

        预算纪律：每跳超时 = min(单跳上限, 轮次剩余预算)，与 L1/主链同一阶梯，
        不吃后面的额度；工具调用全部走 `_dispatch_tool_call`（唯一 owner，
        归属注入/入账/send_voice 拦截与 L1 完全一致）。
        """
        if not MAIN_CHAIN_AGENT_ENABLED or llm is None:
            return "", False
        tools = self.components.get("tools")
        if tools is None or not getattr(tools, "registry", None):
            return "", False
        try:
            tool_list = list(tools.registry.get_tools_by_permission(affinity_level))
        except Exception:  # noqa: BLE001
            return "", False
        if not tool_list:
            return "", False
        # 语音裁决伪工具同样开放给主链（让 LLM 自己决定用声音回）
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
            # 首跳成功即认为「本轮生成已由 agent 路径完成」——否则调用方会在
            # 无工具调用的常规轮里再调一次 LLM（每轮双倍调用+双倍延迟，
            # 2026-11-08 自查发现）。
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
            # 回喂：整包 messages（system + history + user + assistant(tool_calls) + tool 结果）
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

        # 轮次用尽仍无正文：去掉工具再要一次纯文本（保证有回复，不吃无限跳）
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
    ) -> tuple[str, str]:
        """三级意图管线：L0 零成本晋级线 → L1 LLM 终审（function calling）
        → 工具执行。

        Args:
            session_key: 会话键（微信侧即 ``owner:peer@im.wechat``），用于
                澄清状态机归属与提醒投递目标。
            user_id: 用户 id，随 ``_meta`` 注入需要归属的工具（服务端注入，
                不由 LLM 决定归属）。
            llm_deadline: 本轮 LLM 预算的 ``time.monotonic()`` 截止点（见
                ``TOTAL_TURN_LLM_BUDGET``）。终审额度取
                ``min(TOOL_GATE_LLM_TIMEOUT_SECONDS, 剩余预算)`` —— 本跳不得
                把后面的主链预算吃掉。``None`` 时取整额（老调用方不变）。

        Returns:
            ``(tool_results, direct_reply)`` —— ``tool_results`` 非空时按旧惯例
            拼入 system_prompt 交主链生成；``direct_reply`` 非空时直接作为本轮
            回复（澄清提问场景，跳过主链避免二次生成）。
        """
        tools = self.components.get("tools")
        if not tools or not tools.registry or llm is None:
            # 2026-10-11 可观测批：终审停摆必须留痕 —— 旧实现静默 return，
            # 生产"提醒 0 落库 + 日志查无对证"的直接教训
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

        # L0：零成本晋级线——未命中直接走主聊天链路（普通闲聊零影响）
        if not tool_gate.should_escalate(query, has_pending_intent=pending is not None):
            return "", ""
        # 2026-10-11 可观测批：L0 命中即留痕（不落用户原文，P0 隐私红线）。
        # 此前 L0/L1 全程零日志，生产排查"提醒为何没落库"查无对证。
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

        # 本跳额度：单跳上限与**轮次剩余预算**取小（deadline 递降传递，2026-10-21
        # FIX-3）。旧实现只读自己的常量 —— 前面几跳把轮次预算吃掉后，工具闸仍照
        # 40s 硬等，把主链预算一起吃光。
        gate_timeout = min(
            TOOL_GATE_LLM_TIMEOUT_SECONDS,
            remaining_turn_llm_budget(llm_deadline),
        )

        async def _review_call(extra_rule: str = "") -> tuple[bool, dict[str, Any] | None]:
            """L1 终审调用（独立低温度）。

            返回 ``(provider_ok, resp)`` 三态契约（W2，2026-09-27）：
            - ``(False, None)`` = ProviderFailure：网关/网络层失败。调用方必须
              原样放弃本轮终审（降级主链），**不得**当「模型判无需工具」，
              更不得动 pending；
            - ``(True, resp)`` 且 ``resp["tool_calls"]`` 非空 = ToolCalls；
            - ``(True, resp)`` 且 ``resp["tool_calls"]`` 空 = NoTool（模型在
              provider 正常应答下明确判纯闲聊）。
            """
            try:
                resp = llm.chat_with_tools(
                    query=review_query,
                    system_prompt=(
                        review_system + extra_rule if extra_rule else review_system
                    ),
                    history=history or [],
                    tools=[
                        *tools.registry.get_tools_by_permission(affinity_level),
                        tool_gate.ASK_USER_TOOL,
                        # 2026-11-08 语音 LLM 化批：语音裁决伪工具（与 ask_user
                        # 同型，无 registry 执行体；命中时置位本轮 voice 决策）。
                        tool_gate.SEND_VOICE_TOOL,
                    ],
                    temperature=0.3,
                    max_tokens=1024,
                )
                if inspect.isawaitable(resp):
                    # 预算与供应商读超时对齐（见模块顶 LLM 预算阶梯不变量）：
                    # 旧实现写死 15.0，慢 agnes 在闸内白烧 15s 被杀后进主链
                    # 再等一次 —— 单轮多出一段纯浪费的串行时间。
                    resp = await asyncio.wait_for(
                        resp, timeout=gate_timeout,
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning("工具终审 provider 失败（保留现场，降级主链）: %s", e)
                return False, None
            if not isinstance(resp, dict):
                return False, None
            if not (resp.get("tool_calls") or []):
                # 纵深防御（W2）：旧 provider 曾把异常吞成错误文案字典，源头上已改
                # 为 raise，但第三方/历史网关仍可能返回哨兵文案——同样按
                # ProviderFailure 处理，绝不当「模型判无需工具」取消 pending。
                try:
                    from llm_provider.multi_provider_gateway import _is_error_reply

                    if _is_error_reply(str(resp.get("content") or "")):
                        return False, None
                except ImportError:
                    pass
            return True, resp

        provider_ok, resp = await _review_call()
        if not provider_ok:
            # ProviderFailure：故障不是「无需工具」。pending 保持 active，
            # 用户下一轮补齐信息后可继续澄清；失败判定先于任何执行副作用。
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

        # 防假承诺：声称会做却没调任何工具（生产实证「听到啦」）→ 强制复核一次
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
            # 2026-11-08 主链 agent 化批：执行逻辑抽到 `_dispatch_tool_call`，
            # L1 与主链工具循环共用唯一 owner（避免两份 dispatch 漂移）。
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

        # 分支一：ask_user 澄清（只有 ask_user、无真工具时才走这里）
        ask = tool_gate.extract_ask_user(tool_calls)
        if ask is not None:
            if sm is None or not session_key:
                return "", ""
            if pending_ask_count >= 2:
                # 两轮澄清仍未成 → 放弃，回归闲聊（防无限追问骚扰）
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
            # 2026-09-21：禁止「先标 fulfilled 再执行」——旧实现任何工具
            # （含 calendar）都会把 pending 标完成，set_reminder 被权限拒绝时
            # 提醒未落库、状态却已完成 → 到点永不投递。
            results = await asyncio.gather(*(_dispatch(tc) for tc in real_calls))
            tool_names = [r.get("name", "") for r in results]
            any_ok = any(
                bool((r.get("result") or {}).get("success")) for r in results
            )
            has_set_reminder = "set_reminder" in tool_names
            if pending and sm is not None:
                # 仅当真正写入提醒（set_reminder 成功）或其它真工具成功时才结案
                if has_set_reminder:
                    set_ok = any(
                        bool((r.get("result") or {}).get("success"))
                        for r in results
                        if r.get("name") == "set_reminder"
                    )
                    if set_ok:
                        sm.resolve_pending_intent(session_key, "fulfilled")
                    else:
                        # 工具失败：保持 pending，允许下一轮重试；记日志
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
                    # 模型调度了别的工具但用户托付是提醒 → 不结案，防假完成
                    logger.warning(
                        "[tool_gate] 托付=set_reminder 但调度了 %s，pending 不结案 session=%s",
                        tool_names, session_key,
                    )
                    # 若调度了查询类工具且消息含托付信号，强制补跑 set_reminder
                    # （用 pending 槽位最优猜测；无时间则不补）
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
            # C1：untrusted 信封 + 失败禁称成功 + C2 结果截断（整轮合计）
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
            # 缺陷 D：单条上限 + 整轮合计上限（多工具不得各自吃满 6000）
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

        # 分支三：模型判纯闲聊（NoTool：provider 正常应答且无工具调用）——
        # pending 存在说明用户转移话题。ProviderFailure 已在上方提前返回，
        # 走到这里必然是模型的明确判断，取消 pending 才安全（W2 三态契约）。
        if pending and sm is not None:
            sm.resolve_pending_intent(session_key, "cancelled")
        return "", ""

    def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        """获取 per-session 异步锁，确保不同 session 可并行处理。

        唯一 owner 是 ``orchestrator.session_locks.SessionLockManager``：
        TTL（1 小时未访问）+ 最大 1000 的缓存淘汰都在那里实现。
        本方法只做委托——旧实现在本类内联复制了同一套逻辑，属重复 owner。
        """
        return self._session_lock_manager.get_lock(session_id)

    async def _await_session_free(
        self, session_id: str, timeout: float | None = None
    ) -> bool:
        """等待同会话上一轮处理结束（有界）。本就空闲则立即返回 True。

        为什么不直接 `await lock.acquire()`：调用方随后仍要走既有的
        `async with lock:` 分支，而 `asyncio.Lock` **不可重入** —— 在这里抢先拿到锁
        会在 `async with` 处死锁。所以这里只"等它空出来"，真正的互斥仍交给原锁。

        Args:
            timeout: 等待上限（秒）。None 时取模块级 `_SESSION_QUEUE_TIMEOUT`
                —— 用 None 而非默认值绑定，是为了让该常量可被运行期/测试覆盖。
        """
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

    # ─────────────────────────────────────────────────────────────
    # 共享预处理 / 后处理（process_message 与 process_message_stream 复用）
    # ─────────────────────────────────────────────────────────────

    def _get_request_emotion_engine(
        self,
        session_id: str,
        character_id: str,
        explicit_engine: Any | None = None,
    ) -> Any:
        """返回请求所属的情绪引擎，避免角色切换继承另一人格的情绪。"""
        if explicit_engine is not None:
            return explicit_engine

        template = self.components["emotion"]
        # 测试替身和第三方兼容引擎不强制复制，保持旧接口兼容。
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

        # close() 放到锁外：可能涉及 I/O，不应阻塞其他请求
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
        """新建请求级引擎必须从持久化情绪恢复（并按离线时长衰减）。

        2026-09-21 重扫：旧实现只恢复好感度，**情绪/能量/轮次计数一律归零** ——
        重启或引擎 LRU 淘汰后角色"记得你但心情归零"，人设状态自相矛盾。
        对标 nana `EmotionalState`：加载即 `decay_mood()`。
        """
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
        """对请求级情绪缓存扇出时间衰减（每日维护调用）。

        2026-09-22：审计 item45 只修了 UserManager 引擎（微信路径），
        web 对话主路径用的是本缓存 —— 不衰减则 web 用户情绪永不冷却。
        返回实际衰减的引擎数。
        """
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
        """审计 item42：新建请求级引擎必须从已持久化好感度恢复起点。

        旧实现从 affection_points=0 起步，而对话尾 AffinityMapper.sync 按
        delta=目标−已存 增量同步——每条消息都把 shisi 侧已存好感度向 0 拉低
        最多 3 分（聊得越久好感度越低）。恢复后首轮 delta≈0，漂移消失。
        """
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
        """回收请求级情绪引擎，返回需要 ``close()`` 的实例（由调用方在锁外关闭）。

        策略与 ``SessionLockManager._cleanup_expired_locks`` 同构：

        1. 优先回收超过 TTL 未访问的。活跃会话每轮消息都会刷新访问时间，
           因此**不会被回收**——情绪连续性不受影响；被回收的都是已闲置会话。
        2. 仍超上限时，按最久未访问淘汰。

        ``keep`` 用于保护当前正在取用的 key，避免刚拿到就被自己淘汰掉。
        """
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
        """本轮回复模式（**一轮一次解析**，R7 2026-10-21 / D-C 2026-11-08）。

        读取优先级由 `utils.reply_mode.read_reply_mode` 单一 owner 决定：
        「我 × 这个角色」快照的 ``reply_mode`` → 全局默认 → 内置默认（沉浸式）。
        ``session_id`` 即完整会话键（v1.28 形态 `N:wxid`）、``character_id`` 即
        当轮卡片 id，两者共同构成快照主键（多用户 × 多角色隔离）；空会话
        （后台任务）回落全局。

        异常一律回落默认：模式只是渲染口径，不得因为它炸掉整轮对话。
        """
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
    ) -> dict[str, Any]:
        """共享预处理逻辑。

        Args:
            turn_id: 调用方预生成的轮次 id（W2 流式生命周期：锁后即建立 turn
                上下文，准备阶段取消/异常的收尾也要有稳定归属）。空串时内部生成。
            llm_deadline: 本轮 LLM 预算截止点（``time.monotonic()`` 口径，见
                ``TOTAL_TURN_LLM_BUDGET``）。向下传给工具闸，使其按**剩余**预算
                取额度而不是吃掉主链那份（2026-10-21 FIX-3）。``None`` = 不设限
                （老调用方/后台任务行为不变）。

        执行：PersonaExtractor 设置 → 并行任务（人格/情感/记忆/RAG）
        → 对话历史 → 世界信息 → system prompt 组装 → 角色卡注入
        → 人格增强 → 工具调用。

        调用方需在调用前完成安全检查、PII 脱敏、注入检测，
        并自行管理会话锁。

        Returns:
            包含 ``emotion_state``、``system_prompt``、``chat_history``、
            ``affinity_level``、``user_msg_clean`` 的字典。
        """
        # 请求级画像 ID（多用户/多角色隔离）。禁止再切换共享组件的全局 user_id。
        # 2026-09-28 历遍批：委托唯一构造器 profile_scope，不再手拼键（控制面/生成侧同源）。
        pe = self.components.get("persona_extractor")
        from persona_extractor.fusion import profile_scope

        effective_user_id = profile_scope(character_id, session_id)

        # ── 回复模式：一轮内**单次解析**（2026-10-21 R7 / D-C 2026-11-08）──
        # 旧实现本函数内三处、终裁/兜底/流式各一处独立热读 `read_reply_mode()`，
        # 同轮若控制端切换就会出现「注入剥了括号、出站按另一模式判」的半轮混排。
        # 现在锁后解析一次并全程透传；键取「会话键 × 角色 id」（快照真源）。
        turn_reply_mode = (
            reply_mode
            if reply_mode in ("immersive", "novel")
            else self._resolve_turn_reply_mode(session_id, character_id)
        )

        # 并行执行独立任务（recent 传 session_id：会话隔离，防跨用户串扰）
        # P1-10（2026-09-21 审查修复）：get_recent_context 自 v1.17 起读 DB——
        # 旧实现直接在事件循环上同步调用（同函数内 retrieve_context 已包 executor，
        # 两种口径）。挪到 executor，与其余并行任务同规。
        recent_task = asyncio.create_task(
            asyncio.to_thread(
                self.components["memory"].get_recent_context, 3,
                session_id=session_id, character_id=character_id,
            )
        )

        tasks: dict[str, Any] = {}
        if pe is not None:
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
            return await asyncio.to_thread(
                active_emotion_engine.analyze,
                user_msg_clean, recent,
            )

        tasks["emotion"] = _emotion_task()
        tasks["memory"] = asyncio.wait_for(
            asyncio.to_thread(
                lambda: self.components["memory"].retrieve_context(
                    query=user_msg_clean, session_id=session_id, top_k=5, character_id=character_id,
                ),
            ),
            timeout=MEMORY_RETRIEVE_TIMEOUT_SECONDS,
        )
        rag = self.components["rag"]
        # 优先使用 retrieve_async（带超时保护）；回退到 run_in_executor + 同步 retrieve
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
            # 兼容无 retrieve_async 的旧实现（同样有界，与 retrieve_async 的
            # wait_for 同规——知识检索挂死不再烧穿整轮预算）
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

        # 话题状态快照（2026-10-27 话题状态机）：只读、与人格/情感/记忆/RAG
        # 并行。内层 SQLite busy_timeout=50ms，外层 200ms 硬超时；关闭态零 DB
        # （模块首行短路）。任何失败只降级为空，绝不给首字增加等待。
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

        # 对话历史 + 摘要（2026-12-11 性能批）：旧实现串行在并行组之后，
        # 摘要 LLM 的秒级耗时与情感/记忆/RAG 完全叠加。历史读取与摘要生成本身
        # 不依赖其他分支结果，且各自独立开连接，因此并入同一并行组。
        mem = self.components.get("memory")
        if mem and hasattr(mem, "get_chat_context"):
            _hist_sig = inspect.signature(mem.get_chat_context)
            _hist_kwargs: dict[str, Any] = {"session_id": session_id}
            if "character_id" in _hist_sig.parameters:
                _hist_kwargs["character_id"] = str(character_id or "")
            tasks["chat"] = asyncio.to_thread(mem.get_chat_context, **_hist_kwargs)

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)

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
                    # 即时告警（区别于 memory_pipeline 检索完成后的 slow 事后日志）：
                    # 本轮已按空记忆/空知识降级继续生成。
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
                # 清洗注入 system 的记忆：去掉对话痕迹反射与碎片事实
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
                        raw_mem.pop("working", None)  # 工作记忆走 messages，不进 system
                        raw_mem["_user_key"] = session_id or ""
                        # 缺陷 I：事实出处进回放槽（不新建全文影子库）
                        if raw_mem.get("fact_provenance"):
                            memory_fact_sources = list(raw_mem.get("fact_provenance") or [])[:12]
                except Exception as e:  # noqa: BLE001
                    logger.debug("sanitize memory_context failed: %s", e)
                memory_context = raw_mem or ""  # type: ignore[assignment]
            elif name == "rag":
                # A4：禁止 json.dumps 整包进 prompt —— 只取可读 content 文本
                from orchestrator.context_budget import rag_payload_to_text

                rag_context = rag_payload_to_text(task_result)
                # 缺陷 I：知识片段摘要进回放槽（不入库全文）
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
                # 快照只读；非 dict（含异常占位）一律当空，不让状态库故障影响主链
                topic_snapshot = task_result if isinstance(task_result, dict) else {}
            elif name == "chat":
                # get_chat_context 返回 (messages, summary)；形态异常时保持空历史，
                # 与旧实现取不到历史时的降级行为一致。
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

        # 2026-09-21：清洗交给 LLM 的历史 — 只保留 user/assistant 角色、去空/系统错误、
        # 防止「当前用户消息」与 history 重复，避免模型分不清该回哪句。
        try:
            from utils.prompt_sanitize import sanitize_llm_history

            chat_history = sanitize_llm_history(
                chat_history, current_user_message=user_msg_clean
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("sanitize_llm_history failed: %s", e)

        # 2026-10-15 称呼根治批：历史行里的非法称呼（角色名派生/被否认称呼）注入前剥除，
        # 防模型从历史里"看见什么学什么"（「夏夏」自我强化回灌的链路切断）。
        # 整行 content 变空则丢弃该行（防空行进历史）；非 list 形态原样透传不炸。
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

        # 2026-10-20 质量悬崖批·历史回灌净化：已落库的坏回复不能原样再喂回去。
        # 出站守卫只保护**本次**发送；上一轮被判死的形态（逐字复述 / 元记忆解释 /
        # 归属翻转 / 沉浸式括号动作）此刻已经作为 assistant 行存在 DB 里，下一轮
        # 又被当「我自己说过的话」few-shot 给模型 —— 这就是用户看到的「改了还犯」
        # 的自我强化回路。这里在注入前就地净化（只改内存副本，不动库），
        # 沉浸式下括号动作一并剥离（与出站同一真源 strip_stage_directions）。
        #
        # 2026-10-21 FIX-3：逐行净化规则抽到单一真源 prompt_sanitize.scrub_history_rows
        # ——跨会话尾巴（下方 session_tail 块）此前**完全没有净化**，与主链两套规则
        # 分叉；两处现共用同一函数（dict 行 = 历史，str 行 = 尾巴行）。
        try:
            from utils.prompt_sanitize import scrub_history_rows
            from utils.reply_mode import REPLY_MODE_IMMERSIVE

            # 2026-10-21 R7：用本轮已解析的模式（单次解析），不再热读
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

        # 2026-11-21 出站质量批：把最近 N 条 assistant 历史挂到 ctx，供
        # `_finalize_reply` 的闸一/闸三消费。此前终审拿不到历史，生产
        # 5641/5717 的 288 字逐字重复两轮都被原样放行。取不到时为空列表
        # （fail-open，与旧行为一致）。
        recent_assistant_messages: list[str] = []
        try:
            from utils.outbound_quality import extract_recent_assistant_messages

            recent_assistant_messages = extract_recent_assistant_messages(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("recent_assistant_messages 提取失败（忽略）: %s", e)

        # ── 时间感知（2026-10-11 批，参照 SillyTavern {{idleDuration}} 语义 +
        #    hermes-agent #62369 [time anchor] 单行锚点惯例；AGPL 项目仅语义对齐）──
        # 历史按真实间隔加时间前缀；锚点（当前时间+距上条消息时长）进
        # memory_context["time_anchor"]，由 persona_service 渲染。缺时间戳时
        # fail-open：不标注、不注锚，行为同旧版。
        try:
            from orchestrator.context_budget import annotate_history_time_gaps

            chat_history = annotate_history_time_gaps(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("annotate_history_time_gaps failed: %s", e)
        # 出站因果标记（2026-10-12 因果连贯批）：channel=proactive/reminder 的
        # assistant 行加 [主动]/[定时提醒] 前缀 —— 模型据此分清「我定时主动发
        # 的」vs「我回应用户说的」（生产实证：主动关怀被归因成「看你刚发消息」）
        try:
            from orchestrator.context_budget import annotate_outbound_markers

            chat_history = annotate_outbound_markers(chat_history)
        except Exception as e:  # noqa: BLE001
            logger.debug("annotate_outbound_markers failed: %s", e)
        # 距上一回合的真实间隔（2026-10-19 时间感知 3.0 批）：既喂锚点也喂
        # 出站时间词改写闸（terminal_reply_guard 的 last_turn_age_seconds）。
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

        # 当前话题续聊钩子（2026-09-23；2026-10-19 时间窗；2026-10-20 二轮换真源）
        # 旧实现是**关键词袋**：从整段 blob 随机切 2~6 字 token，生产实测给出
        # `['的话','哈喽']` —— 既不是话题，也没有说话人（assistant 行也参与取材），
        # 模型拿到的只是噪声，于是每轮另起炉灶 → 用户反复报「没有话题意识」。
        # 现改为**用户原话锚点**：只取 user 行的完整短句，带具体动作/状态，
        # 过滤纯寒暄；这既是真话题来源，也天然带确定说话人。
        try:
            from utils.local_time import now_local as _now_local
            from utils.prompt_sanitize import _extract_user_anchor_sentences
            from utils.topic_state import read_topic_config as _read_topic_cfg

            _wn = _now_local()
            # P10（2026-11-07 用户报障「相隔两三个小时硬连在一起」）：
            # 续聊钩子的取材窗从 24h 收窄到「同时段」——默认 120 分钟，
            # 由 topic_state.same_session_minutes 配置（出厂 120，可调）。
            _topic_cfg = _read_topic_cfg()
            _same_session_h = max(1, int(_topic_cfg.get("same_session_minutes", 120))) / 60.0
            current_topics = _extract_user_anchor_sentences(
                chat_history,
                current_user_message=user_msg_clean,
                max_age_hours=_same_session_h,
                # 2026-11-07：同一话题只留最新一条（去重后限 2 条），
                # 旧实现 3 条常是同一件事的三种说法 → 模型反复回放。
                limit=2,
                now=_wn.replace(tzinfo=None) if getattr(_wn, "tzinfo", None) is not None else _wn,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("_extract_user_anchor_sentences failed: %s", e)
            current_topics = []

        # 世界信息动态注入
        world_info = ""
        wip = self.components.get("world_info")
        if wip:
            try:
                world_info = wip.render()
            except Exception as e:  # noqa: BLE001
                logger.debug("World info render failed: %s", e)

        # 话题状态块（2026-10-27 话题状态机）：必须在 apply_budget **之前**并入
        # memory_context —— 它是记忆槽位之一，参与 memory_chars_max 扣减与
        # context_lengths["memory"] 埋点（计划 §6.4 / §17#8；槽位顺序见
        # context_budget.MEMORY_SLOT_PRIORITY 的 topic_state_text）。
        memory_context = _attach_topic_state(memory_context, topic_snapshot)

        # ── A4 上下文预算与去重（知识优先，memory 行级去重）──
        from orchestrator.context_budget import DEFAULT_BUDGET, apply_budget

        budgeted = apply_budget(
            rag_context=rag_context,
            memory_context=memory_context,  # P0-1：dict 保型下传，禁止 str() 打碎契约
            chat_summary=str(chat_summary or ""),
            chat_history=chat_history,
            budget=DEFAULT_BUDGET,
        )
        rag_context = budgeted["rag_context"]
        memory_context = budgeted["memory_context"]
        chat_summary = budgeted["chat_summary"]
        chat_history = budgeted["chat_history"]
        context_lengths = budgeted["lengths"]

        # 状态块实际注入长度（预算可能裁剪/让位；以注入后的值为准）
        _topic_injected = (
            str(memory_context.get("topic_state_text") or "").strip()
            if isinstance(memory_context, dict)
            else ""
        )
        if _topic_injected:
            context_lengths = dict(context_lengths or {})
            context_lengths["topic_state"] = len(_topic_injected)

        # ── B-d 跨会话尾巴：实时窗口尚浅时注入持久化历史切片（untrusted）──
        # 话题键并入 memory_context（persona_service 渲染续聊钩子）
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

                # 2026-10-21 FIX-3：尾巴行必须与主链历史同源净化后才注入。
                # 尾巴走的是 raw DB content（structured_memory 只滤「处理超时」），
                # 已落库的坏回复（沉浸式括号动作 / 元记忆解释 / 归属翻转）会被
                # 原样 few-shot 回去；而尾巴的命中条件恰是 hist_len<2（新会话/
                # 近史浅）——冷启动最易出问题的场景。净化只改内存副本、不动库。
                if tail_lines:
                    from utils.prompt_sanitize import scrub_history_rows
                    from utils.reply_mode import REPLY_MODE_IMMERSIVE

                    # 2026-10-21 R7：同轮同一模式（不再二次热读）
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
            # 尾巴入记忆结构体独立键（persona_service 渲染为 untrusted 段；
            # dict 契约下不得再做 f-string 拼接）
            if isinstance(memory_context, dict):
                memory_context["session_tail"] = session_tail
            else:
                memory_context = (
                    f"{memory_context}\n\n{session_tail}".strip()
                    if memory_context
                    else session_tail
                )

        # 组装 system prompt
        # 注入顺序对齐 research：角色设定（prompt_builder）→ 世界/知识/记忆/状态
        # （PersonaService）→ 角色片段 → 工具结果(历史后/PHI前) → reply_mode
        import uuid as _uuid

        ax_turn_id = str(turn_id or _uuid.uuid4().hex[:12])
        ax_reply_id = _uuid.uuid4().hex[:12]
        # 称呼段接线（2026-10-15 称呼根治批）：旧【被否认称呼】黑名单段退役 ——
        # 原实现在此把 `detect_denied_nicknames(最近历史)` 写入
        # `memory_context["denied_nicknames"]` 供 persona_service 渲染。新渲染
        # （persona_service 的【用户称呼】白名单段）由 `utils.address_terms`
        # 自读**同一双源**（runtime.denied_names_for = 窗口检测 + ledger 持久否决，
        # 且窗口检测扫**全量**账本消息而非尾部 40 条），故该写入已零消费者
        # （全仓 grep 实证）——删除，不留死接线（§1.2 不引入重复 owner）。
        # 2026-11-07：公开卡「每人一份」私人覆盖 —— 提示词用的卡必须是
        # 该用户视角下合并后的版本（改了人设，聊天里马上生效）。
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
            # 批6b 项11：仅作 prompt_builder 知识槽的检索查询，不回显进 system
            user_message=user_msg_clean,
            # 2026-10-21 R3：能力声明按**真实可用性**渲染 —— 只有 registry 里
            # 真有 memory 工具时才声明「系统可能先替你检索一次长期记忆」。
            # 2026-11-08 语音案：`voice_enabled` 同理——TTS 真实可用才声明能发
            # 语音（生产实证缺 MiMo Key 时模型幻觉「手边哪来麦克风」）。
            capability_flags={
                "memory_recall": _memory_recall_available(self.components),
                "voice_enabled": _voice_sending_available(self.components),
                # 2026-11-08 主链 agent 化：主链真能直调工具时才声明
                "tools_inline": _tools_inline_available(self.components),
            },
            # 2026-10-21 R7：本轮模式单次解析结果透传（mes_example/creator_notes/
            # 知识槽剥离开关）——旧实现 persona_service 内部再热读一次。
            reply_mode=turn_reply_mode,
            character_card=_card_for_prompt,
        )

        # 身份唯一 owner = PersonaService 解析到的那张卡（内置卡 / 文件卡），
        # 已在 build_system_prompt 内一次性注入。2026-09-21 拆除此前的第二身份段
        # （「当前必须扮演的角色（最高优先级）」+ strip_default_identity）：
        # 角色卡若与默认人格同现，才需要"以谁为准"的补丁；单一来源后不需要。

        if persona_enhancement:
            system_prompt = f"{system_prompt}\n\n{persona_enhancement}"

        # 工具调用（三级意图管线；direct_reply 为澄清提问，直接作为本轮回复）
        affinity_level = self._get_affinity_level(emotion_state)
        llm = current_llm(self.components.get("llm"))
        # 2026-11-08 语音 LLM 化批：L1 的 send_voice 决策落到本轮 out 参数
        # （不引入 self 属性——orchestrator 跨会话共享，逐轮状态走局部变量）。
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
        )
        if tool_results:
            # C 正式位次：工具结果插入「对话历史之后 / 扮演规则之前」
            from orchestrator.context_budget import inject_tool_context_before_phi, settle_after_tools

            # 缺陷 D：工具生成后二次结算（保留 untrusted 信封），并记真实用量
            tool_results = settle_after_tools(tool_results, budget=DEFAULT_BUDGET)
            system_prompt = inject_tool_context_before_phi(system_prompt, tool_results)
            context_lengths = dict(context_lengths or {})
            context_lengths["tool"] = len(str(tool_results))
            # 2026-11-21 可观测性批：工具结果的逐调用落账已前移到
            # `_dispatch_tool_call`（带 call_id / success / error / duration），
            # 这里不再写无 call_id 的聚合 tool_result——否则会与逐调用结果
            # 重复计数，账本永远无法做到 call:result 1:1。

        # ── 回复模式（web 控制端可切换，2026-09-19）──
        # 必须放在**最后**：角色卡/人格块里常写着"必须写动作神态"之类的格式要求，
        # 而另一处又要求"像真人发微信" —— 两者冲突时模型会随机挑一个，
        # 表现为同一角色在「（她停下脚步，回头看你）」和「嗯，下了一下午了」之间乱跳。
        # 放在末尾以获得最高显著性，并明确"本节优先于角色卡中的格式要求"。
        try:
            from utils.reply_mode import reply_mode_instruction

            # 2026-10-21 R7：单次解析结果透传（不再热读）
            system_prompt = (
                f"{system_prompt}\n\n"
                "# 输出格式（本节优先于角色卡中任何与之冲突的格式要求）\n"
                f"{reply_mode_instruction(turn_reply_mode)}"
            )
            # D12-L：生理读数只喂**小说式**（函数内自判模式，沉浸式返回空串）。
            # 沉浸式明令「严禁描写自己的表情、声音、心跳」，此处注入会与它打架；
            # 小说式要写动作神态，没有这组数就只能凭空编一个心跳。
            from shisi.vital_signs.vital_prompt import novel_vital_prompt_section

            vital_section = novel_vital_prompt_section(
                session_id, str(character_id or ""), mode=turn_reply_mode,
            )
            if vital_section:
                system_prompt = f"{system_prompt}\n\n{vital_section}"
        except Exception as e:  # noqa: BLE001
            logger.debug("附加回复模式指令失败（忽略）: %s", e)

        # ── 提示词规模可观测（2026-09-19）──
        # 为什么必须埋点：此前所有关于"提示词太长/设定压过对话"的判断都只能靠猜。
        # 实测（25 个角色）角色常驻段仅 364~1843 字符，中位 1415 —— 与"一万三千字"
        # 的直觉相差一个数量级。没有数字就会做出错误的架构决策。
        # 见 docs/adr/ADR-0015。含各动态块的实际占比。
        try:
            # `character` = 常驻角色段（prompt_builder 产物）长度：即 system 中第一段
            # 动态注入块之前的部分。旧实现统计的是**已删除**的第二身份段
            # （`locals().get("char_segment")`），默认角色恒为 0，曾把人引向
            # 「人设没注入」的错判（见 LOG 2026-09-21）。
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

        return {
            "emotion_state": emotion_state,
            "system_prompt": system_prompt,
            "chat_history": chat_history,
            "affinity_level": affinity_level,
            "user_msg_clean": user_msg_clean,
            "direct_reply": direct_reply,
            # A3：chat_round 由 prepare 透传，禁止 stream 内二次查库
            "chat_round": len(chat_history) if isinstance(chat_history, list) else 0,
            "context_lengths": context_lengths,
            "ax_turn_id": ax_turn_id,
            "ax_reply_id": ax_reply_id,
            # 缺陷 I：回放可答「本轮用了哪些事实版本与知识片段」
            "memory_fact_sources": memory_fact_sources,
            "knowledge_snippets": knowledge_snippets,
            # 2026-10-19 时间感知 3.0：距上一回合秒数（出站时间词改写闸输入）
            "last_turn_age_seconds": last_turn_age_seconds,
            # 2026-10-21 R7：本轮回复模式（单次解析）——下游终裁/兜底/流式透传，
            # 禁止再次热读（同一轮内模式必须一致）。
            "reply_mode": turn_reply_mode,
            # 2026-11-21 出站质量批：最近 N 条 assistant 正文（闸一/闸三输入）。
            "recent_assistant_messages": recent_assistant_messages,
            # 2026-11-08 语音 LLM 化批：L1 send_voice 裁决结果（逐轮局部状态，
            # 经 ctx 透传给 process_message 的语音块——不进 self，orchestrator
            # 跨会话共享，实例属性会串台）。
            "voice_decision": voice_decision,
            # 2026-11-08 主链 agent 化：L1 已产出的工具结果（非空则主链不再跑
            # 工具循环，避免同一托付被执行两次）。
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
    ) -> str:
        """共享后处理：after_chat → ASE on_chat → 好感度同步。

        Returns:
            emotion_tag 字符串。
        """
        emotion_tag = emotion_state.primary_emotion.value if emotion_state else ""
        import uuid as _uuid

        ax_turn_id = str(turn_id or _uuid.uuid4().hex[:12])
        ax_reply_id = str(reply_id or _uuid.uuid4().hex[:12])

        mem_kwargs: dict[str, Any] = dict(
            user_msg=user_msg_clean,
            reply=reply,
            session_id=session_id,
            # 2026-09-21 重扫：归属随写入落库（旧实现两行无身份 → 切换角色后
            # 新角色把上一角色的话当自己的；「分不清谁说的」的存储层根因）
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
            # 包 Q · B-a：chat_history 两行**同步**轻写，返回前下一轮即可读到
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
            # 话题状态（2026-10-27 话题状态机）：确定性更新 → after_chat →
            # 稀疏 LLM judge，全部在后台完成，生成/首字路径零新增 await。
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
                        # 显式 per-user BYOK 配置错误（403/None）→ 本轮不判，
                        # **绝不回落平台凭证**（api/byok.py 的隔离红线）。
                        try:
                            _llm = _resolver(session_id)
                        except Exception as e:  # noqa: BLE001
                            logger.debug(
                                "topic_state judge per-user llm unavailable: %s", e
                            )
                            _llm = None
                    else:
                        # 仅当根本没有 per-user 解析器时才用平台 LLM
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

            # 后台线程执行 after_chat 重活（向量/事实/日记），
            # 避免其内部 async→sync 桥接在主事件循环线程自死锁。
            # 2026-10-27：确定性话题更新**先于** after_chat（下一轮快照尽快可见），
            # judge 提交到独立串行池（不占 after_chat 队列）。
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

            try:
                from contextvars import copy_context

                self._get_background_executor().submit(
                    copy_context().run, _safe_topic_then_after_chat, **mem_kwargs
                )
            except RuntimeError as e:
                logger.warning("后处理线程池已关闭，改为同步执行: %s", e)
                _safe_topic_then_after_chat(**mem_kwargs)
        # ASE：按会话键记账（2026-09-21 P1）。无 session_id 时不写入全局引擎，
        # 避免把某用户的聊天写进共享紧迫度/配额。
        ase = self.components.get("ase")
        if ase is not None and session_id:
            try:
                from proactive.ase_hub import ASEHub

                if isinstance(ase, ASEHub):
                    # D12-L：情绪快照随聊天事件送入 —— ASE 引擎据此驱动生理读数
                    # （`update_on_emotion` → 落库）。此前这里不传，引擎的
                    # `_emotion_state` 恒空，紧迫度情绪加成与读数演算一起成孤岛。
                    ase.on_chat(session_id, user_msg_clean, reply, emotion_state=emotion_state)
                elif hasattr(ase, "on_chat"):
                    ase.on_chat(user_msg_clean, reply, emotion_state=emotion_state)
            except Exception as e:  # noqa: BLE001
                logger.debug("ASE on_chat skipped: %s", e)

        # 用户画像：正则关键字提取已从聊天热路径剔除（2026-09-21 用户裁决）。
        # 唯一写权威：profile_sync_agent / L1 工具 → EventLedger 投影。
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
                        # 缺陷 I：本轮事实版本与知识片段摘要（回放可溯源）
                        "memory_fact_sources": list(memory_fact_sources or [])[:12],
                        "knowledge_snippets": list(knowledge_snippets or [])[:8],
                    },
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("ledger turn events failed: %s", e)
            # 画像同步交共享循环的会话保序队列；覆盖隐含更正，不用关键词猜要不要记。
            # 不挤占after_chat单worker池，不在画像任务里切换共享LLM属性。
            try:
                # 不能由关键词排除隐含更正（如“不是，是17号”）；是否写由模型判断。
                if user_msg_clean.strip():
                    self._enqueue_profile_sync(
                        session_id, user_msg_clean, reply,
                        current_llm(self.components.get("llm")),
                        character_id=character_id, turn_id=ax_turn_id,
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug("profile_sync_agent schedule failed: %s", e)

        # 好感度同步 — user×character。
        # 🔴 块E（2026-09-22）双真源根治：`user_id` 此前传 **session_id**
        # （`<owner>:<peer>`），而写入侧 `user_scheduler._persist_affinity`
        # 用的是 **裸 user_id**（如 `o9cq80-...@im.wechat`）。两套键空间
        # 按构造**零交集** —— 该字段由 2026-09-21 隔离批（73ded57）引入
        # 「user×character」时未与写入侧对齐口径。生产实证（129 行审计 vs
        # affinity_state.json 3 键）：
        #   · `affinity_records` 主键是 `4:o9cq80...@im.wechat::62105bca`（带 owner）
        #   · `affinity_state.json` 主键是 `4:o9cq805...@im.wechat::62105bca`（带 owner）
        #   即"带 owner 的那份"被写进审计日志，"回放源"却是另一份。
        # 归类：本项目最高频缺陷家族 —— **格式类事实由推断而非生产取样确定**。
        # 现统一为 `user_key_from_session`（唯一 owner，语义 = 会话键原样返回，
        # 与 memory / 事实 / 工具记忆的归属键同口径）。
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

        # 情感状态持久化 + 主动消息「注意力」信号（2026-09-21 重扫）。
        # 旧实现：情绪仅在进程内存里 —— 重启或请求级引擎 LRU 淘汰后回到中性，
        # 而好感度（affection_points）是持久化的 → 人设状态自相矛盾
        # （"记得你但心情归零"）。对标 nana `emotional_state.py`：mood 与
        # relationship 同文件持久化、加载时按时间衰减。
        if session_id:
            try:
                from utils.emotion_state import save_emotion_state

                eng = self._get_request_emotion_engine(session_id, character_id)
                snapshot = eng.snapshot() if hasattr(eng, "snapshot") else None
                if snapshot:
                    save_emotion_state(session_id, str(character_id or ""), snapshot)
            except Exception as e:  # noqa: BLE001
                logger.debug("情感状态持久化跳过: %s", e)
            # 主动消息注意力：用户开口 = 交互信号（提升 response_rate、刷新
            # hours_since_chat 基准）。旧实现把 hours_since_chat 硬编码为 0.0。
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
        """唯一输出定稿：清洗、空回复降级、安全检查均发生在发送和落库之前。

        2026-10-14 事故批：terminal_reply_guard 前置——错误哨兵文案（全链失败
        时网关 return 的「（所有 LLM 提供商均不可用…）」曾直接发给用户）、表情
        机械复读开头、只剩角色名的退化回复，统一在此拦截后走 empty_reply 兜底。

        2026-10-15 称呼根治批：守卫之后追加**称呼剥除**（守卫负责哨兵/表情，
        剥称呼是独立动作）——非法称呼（角色名派生词/被用户否认的称呼）在
        `utils.address_terms` 单一真源里确定性剥除，不依赖模型配合。
        `session_id` 默认空串：缺省时仍按角色名派生词剥除（读不到画像昵称）。

        ``reply_mode``（2026-10-21 R7 / D-C 2026-11-08）：本轮已解析的模式。
        缺省时回落到热读真源（会话键 × 角色 id 的快照）—— 后台线/单测直接调
        本函数时仍按全局默认（旧行为）。

        ``recent_assistant_messages``（2026-11-21 出站质量批）：最近 N 条
        assistant 正文，透传给 ``terminal_reply_guard`` 做历史重复/模板复读
        闸。缺省 ``None`` 时行为与旧版完全一致（向后兼容，fail-open）。
        """
        from utils.prompt_sanitize import sanitize_reply_text, terminal_reply_guard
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
        # 2026-10-21 R3：内部标识出站剥离（memory 工具信封里的 user_key / 会话键
        # 被模型回显给用户）。放在 sanitize 之后、硬违规检查之前——剥除只减字符。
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

            # 2026-10-21 R7：兜底句也跟随本轮模式（不再二次热读）
            reply = get_fallback_line(character_id, "empty_reply", effective_mode)
        safety = self.components["safety"]
        checked = safety.check_output(reply)
        final = reply if checked.is_safe else safety.safe_alternative(checked.category)
        # Q4（2026-10-27 用户裁决）：沉浸式可选口误，默认 typo_rate=0 关闭。
        # 放在所有守卫之后——口误是有意为之，只做一次相邻汉字换位（信息不丢）。
        if effective_mode == "immersive":
            try:
                from utils.humanize_config import read_humanize
                from utils.humanize_typo import maybe_apply_typo

                final = maybe_apply_typo(
                    final, read_humanize(str(session_id or ""), str(character_id or ""))
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("口误应用跳过: %s", exc)
        # ── agent_core 影子账本（B-1，2026-11-11）：唯一终裁点 ──
        # 批量出口（process_message）与真流式（_stream_mixin）都只经此一处，
        # 选函数内而非调用点，两条出站路径一次覆盖。轮次身份 = turn_key()
        # （读请求级 ContextVar，与入站/发送同一 m:{mid}）。零行为：异常只 debug。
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
        """闸二（2026-11-21 出站质量批）：沉浸式动作-only → 同模型补一次台词。

        仅在**剥括号动作后没有任何台词**时触发；novel 模式动作是合法格式，
        ``is_action_only_reply`` 直接返回 False。重试只用当前请求的
        ``request_llm``（同模型/同供应商链），失败回退 ``SAFE_MINIMAL_REPLY``。
        非流式/流式共用此方法；流式调用点必须在**首屏前**（guard 未发任何
        内容）才允许进入，已发前缀不可撤回。
        """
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
    ) -> dict[str, Any]:
        # 通道回执返回真正被 API 受理的正文；失败/部分发送都不能把全文写成已说。
        # 回调在会话锁内完成，下一轮生成前历史已与回执一致。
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
                # 网络请求/线程已开始不能凭取消假定没发出，先取得实际回执再释放会话锁。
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

        # P0-B：登记本轮消息到达（阅读延迟期的新消息据此触发 supersede）。
        _bump_supersede_seq(session_id)

        if not self._initialized:
            return {"reply": await publish("系统初始化中, 请稍候..."), "error": "not_initialized"}

        lock = self._get_session_lock(session_id)
        # ── 会话串行：排队等待，而不是丢掉用户这条消息（2026-09-19 修复）──
        # 旧实现：`if lock.locked(): return {"reply": "处理中, 请稍候..."}`
        if not await self._await_session_free(session_id):
            logger.warning(
                "[session] 排队等待超时（>%.0fs），放弃本条 session=%s",
                _SESSION_QUEUE_TIMEOUT, session_id,
            )
            return {"reply": await publish("等下，我还没回完上一条"), "error": "queue_timeout"}
        # 注：queue_timeout / not_initialized / internal_error 走统一出口前
        # 不写历史（用户尚未进入生成链，无 assistant 行可写；user 行由调用方
        # 在成功路径的 write_chat_history_sync 负责）。

        # 用户级 LLM gateway（API Key 隔离）：若提供 user_id + user_llm_config，
        # 本次请求使用用户专属 gateway，否则回退到全局共享 gateway。
        request_llm = current_llm(self.components.get("llm"))

        async with lock:
            start_time = time.perf_counter()
            # 轮次 LLM 预算总账（2026-10-21 FIX-3）：deadline 在**拿到锁之后**建立
            # —— 会话排队等的是并发（不是 LLM 时间），不计入 LLM 预算；之后工具闸
            # 与主链都从剩余预算里取额度（见 TOTAL_TURN_LLM_BUDGET）。
            llm_deadline = time.monotonic() + TOTAL_TURN_LLM_BUDGET
            user_msg_clean = ""
            ctx: dict[str, Any] = {}
            history_finished = False
            typing_started = False

            try:
                safety_result = self.components["safety"].check_input(user_msg)
                if not safety_result.is_safe:
                    return {
                        "reply": await publish(self.components["safety"].safe_alternative(safety_result.category)),
                        "safety_triggered": True,
                    }

                user_msg_clean, _ = self.components["pii"].anonymize(user_msg)

                is_injection, _, _ = self.components["injection"].detect(user_msg_clean)
                if is_injection:
                    user_msg_clean = self.components["injection"].sanitize(user_msg_clean)

                # ── 共享预处理（并行任务、prompt 组装、工具调用） ──
                ctx = await self._prepare_context(
                    user_msg_clean,
                    session_id,
                    character_id,
                    emotion_engine=emotion_engine,
                    user_id=user_id,
                    llm_deadline=llm_deadline,
                )
                emotion_state = ctx["emotion_state"]
                system_prompt = ctx["system_prompt"]
                chat_history = ctx["chat_history"]

                # ── P0-B 拟人节奏：阅读延迟 + supersede + typing（2026-10-27）──
                # 延迟在生成前（用户感知的「秒回」主要来自生成前零延迟）；
                # 延迟期收到同一会话新消息 → 本回合静默取消，由新回合回答。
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

                # ── 澄清直复通道：终审产出澄清提问时跳过主链生成 ──
                # （提问文本已带角色口吻，再过一次主链反而会稀释追问意图）
                if ctx.get("direct_reply"):
                    reply = ctx["direct_reply"]
                else:
                    # ── A2 反诘：生成前检查，连续否认 N 次写入 system（不 append 机器腔）──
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

                    # ── 主 LLM 对话（带 60s 超时保护，使用用户级或全局 gateway） ──
                    # 2026-10-20 质量悬崖批：30→60s。网关内 agnes 读超时 40s
                    #（实测延迟分布 1.1~51.7s，P90 需 40s）+ 降级到智谱约 15s，
                    # 30s/45s 外层都可能在**降级链还没走完**时切断，把用户打到
                    # timeout 旁路句（等于白丢一轮对话）。60s 覆盖最坏健康路径；
                    # 用户体感由 typing 指示承担，宁可慢也不要错模型代写。
                    # 2026-10-21 FIX-1：改具名常量 MAIN_CHAIN_LLM_TIMEOUT_SECONDS，
                    # 与工具闸/供应商读预算构成可断言的阶梯（见模块顶不变量）。
                    # 2026-10-21 FIX-3：再与**轮次剩余预算**取小 —— 前面几跳（工具闸/
                    # 并行准备段）花掉的时间会从这里扣，整轮不再无上限。
                    # ── 主链 agent 循环（2026-11-08 用户裁决：能力不能停在
                    # 字段匹配）──L1 未产出工具结果且无附件时，本轮直接带工具
                    # 生成：LLM 命中工具 → 服务端执行 → 结果回喂 → 重新生成。
                    # 失败/未启用回退旧单跳路径（fail-open）；有附件不跑循环
                    #（多模态消息与 tool 回喂形态在部分供应商不兼容）。
                    _agent_reply, _agent_ran = "", False
                    if not (ctx.get("tool_results") or "").strip() and not attachments:
                        try:
                            _agent_reply, _agent_ran = await self._main_chain_tool_loop(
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
                            # agent 化是增强不是必需品：任何异常都退回单跳
                            logger.warning(
                                "[agent] 主链工具循环失败，回退单跳 session=%s err=%s",
                                session_id, _agent_err,
                            )
                            _agent_reply, _agent_ran = "", False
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
                        # 2026-10-21 R7：超时旁路同样用本轮已解析的模式（透传，不热读）
                        _fb = get_fallback_line(
                            character_id, "timeout",
                            ctx.get("reply_mode") or self._resolve_turn_reply_mode(session_id),
                        )
                        _fb = await publish(_fb)
                        # 超时旁路也必须落历史：否则用户这句话凭空消失，
                        # 下一轮她「不记得你说过」甚至把旧话当成你刚说的。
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

                # === 一致性检查（复用 my_character/consistency_checker.py） ===
                from my_character.consistency_checker import check_and_correct_reply

                character_card = None
                persona_service = self.components.get("persona")
                if is_external_character_id(character_id):
                    card_loader = getattr(persona_service, "_load_character_card", None)
                    if callable(card_loader):
                        character_card = card_loader(character_id)
                    # 2026-11-07：公开卡每人一份私人覆盖，一致性检查也看用户的版本
                    if character_card is not None and user_id is not None:
                        try:
                            from utils import character_overrides

                            character_card = character_overrides.apply(
                                int(user_id), str(character_id), character_card
                            )
                        except Exception as e:  # noqa: BLE001
                            logger.debug("一致性检查角色覆盖合并失败: %s", e)
                # B4 优化：传入 chat_round 避免重复 get_chat_context 查询
                # chat_history 已在 _prepare_context 中获取，直接复用长度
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
                # === 检查结束 ===

                # 2026-11-21 出站质量批（闸二）：沉浸式「只有动作没有台词」→
                # 同模型补一次台词；失败回退安全句。必须在 _finalize_reply 前
                # 执行——终审剥完动作只会走 empty_reply，不会再有生成机会。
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
                    # 2026-10-21 R7：本轮模式透传（终裁内不再热读）
                    reply_mode=ctx.get("reply_mode"),
                    # 2026-11-21 出站质量批（闸一/闸三）：最近 assistant 历史
                    recent_assistant_messages=ctx.get("recent_assistant_messages"),
                )

                # ── 语音轮（2026-11-08 用户裁决「仅发语音条，不要发文字气泡了」）──
                # 顺序改为「先合成、后决定发什么」：合成成功 → 不 publish 文字，
                # 本轮只发语音条；合成失败/不可用 → 照旧发文字（不让用户空等）。
                # 历史仍记正文（assistant 行=她说过的话，语音只是载体）。
                # W7：合成按角色语音契约快照（model/voice_id/speed/pitch）。
                voice_audio = None
                voice_mgr = self.components.get("voice")
                # 双轨：显式请求=硬保证（词表兜底，不让用户点单落空）；
                # 隐式=LLM 裁决（L1 send_voice）+ 冷却，防自主语音过频烧额度。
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
                        # 朗读稿：剥动作括号/Markdown/链接/注入元数据，按文本自带
                        # 标点断句（**不插语气词、不凭空造停顿**）；截断发生在
                        # 剥除之后，避免长度预算浪费在不会念的符号上。
                        from voice.voice_script import to_spoken_script

                        voice_text = to_spoken_script(reply, max_chars=200)
                        # 情感标签与 _after_process 同源（emotion_state 主情绪），
                        # 旧实现用 after_process 的返回值——现合成先于 after_process，
                        # 直接取同一真源，避免两处口径分叉。
                        voice_emotion = (
                            emotion_state.primary_emotion.value if emotion_state else ""
                        )
                        spec = None
                        cv_mgr = self.components.get("character_voice")
                        if cv_mgr is not None:
                            # W14 专属语音门禁：带 user 校验亲和阈值（未解锁
                            # 回落引擎默认）；无用户上下文不启用门禁（fail-open
                            # 仅限此场景，契约见 resolve_voice_spec docstring）
                            spec = cv_mgr.resolve_voice_spec(
                                character_id,
                                user_id=str(user_id) if user_id else "",
                            )
                        voice_kwargs = spec.synth_kwargs() if spec else {}
                        if not voice_text:
                            # 整条回复只有动作/标记/符号时没有可朗读内容：
                            # 不发空语音，走文字兜底（不消耗一次 TTS 调用）。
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
                    # 语音轮：不发明文气泡（传输层据 voice_only 只发语音条）
                    logger.info(
                        "[voice][step=voice_only] session=%s chars=%d",
                        session_id, len(reply),
                    )
                else:
                    reply = await publish(
                        reply,
                        emotion=emotion_state.to_dict() if emotion_state else None,
                    )

                # ── 共享后处理（after_chat → ASE → 好感度同步）──
                # 返回值 emotion_tag 自 2026-11-08 语音轮改序后不再消费（合成已
                # 前置并直接用 emotion_state 主情绪同源），保留调用的副作用。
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
                )
                history_finished = True

                process_time = time.perf_counter() - start_time

                result: dict[str, Any] = {
                    "reply": reply,
                    "emotion": emotion_state.to_dict() if emotion_state else None,
                    "process_time": round(process_time, 3),
                }
                if voice_audio:
                    # W7：统一音频对象（data/format/mime），格式由实际来源决定
                    from voice.audio_result import voice_result_payload
                    result["voice"] = voice_result_payload(voice_audio)
                    # 微信 silk: ~2.4KB/s, 按字数估算时长
                    result["voice_duration_ms"] = min(60000, max(1500, len(reply) * 180))
                    # 2026-11-08：语音轮标记——传输层只发语音条、不发明文；
                    # 语音发送失败时传输层据 reply 补发文字兜底。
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

                # 2026-10-21 R7：异常兜底也跟随本轮模式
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
        """阅读延迟 + supersede 判定（P0-B，2026-10-27）。

        返回 ``{"superseded": bool, "delay_ms": int, "typing": bool}``。
        ``typing`` = 该通道**有** typing 能力（调用方传了 ``typing_sender``）
        且用户配置开启；无 typing 能力的通道延迟按 5s 硬封顶（避免沉默被
        感知为「掉线/变卡」）。

        任何异常都放行：阅读延迟是体验增强，**不得**阻断主链生成。
        """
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
                    # 用 _is_healthy 过滤掉懒加载字段（card_loaded 等，见 utils/health_check）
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
        """端到端语音管线测试（供调试用）"""
        voice_mgr = self.components.get("voice")
        if not voice_mgr:
            return {"ok": False, "error": "voice_mgr not found"}
        if not voice_mgr.enabled:
            return {"ok": False, "error": "voice disabled"}

        result = {"ok": False, "timing": {}}
        import time as _time

        # 1. 测试触发检测
        t0 = _time.perf_counter()
        detected = _detect_voice_request(text)
        result["detection"] = {"triggered": detected, "text": text, "latency_ms": round((_time.perf_counter() - t0) * 1000)}

        # 2. 测试合成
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
