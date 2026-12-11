"""
定时调度器 — 基于 APScheduler

统一注册并管理后台定时任务（启动时十项 + 按开关动态挂载 ``vault_collect``）：
- ``reminder_check`` 提醒到期投递检查（每分钟）
- ``ase_check`` ASE 主动消息检查（每 5 分钟）
- ``daily_maintenance`` 每日维护（00:05）
- ``memory_curator`` 夜间记忆整理（默认 03:40，env 可覆盖）
- ``daily_reset`` 每日 ASE 重置（00:00）
- ``save_state`` 状态持久化（每 10 分钟）
- ``health_check_channels`` 通道健康检查（每 60 秒）
- ``important_dates`` 重要日期补发检查（每小时）
- ``hot_topics_collect`` 热点知识采集（每 60 分钟）
- ``control_commands`` 跨 worker 控制命令消费（每 5 秒）

早安/晚安由 ASE 场景触发处理，不再独立注册定时任务。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import json
import logging
import math
import os
import random
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

# 消息清洗（拦截 LLM 推理过程泄漏为消息内容）+ 统一本地时钟。
# proactive.ase_engine 不反向依赖 scheduler，不存在循环导入。
# ⚠️ 静默时段判定必须与 ASE 引擎共用 _local_now()：引擎在非 UTC+8 主机
# （GitHub Actions / 容器默认 UTC）会强制换算到北京时间，若调度器仍用
# datetime.now().hour，两边小时数差 8，静默短路会静默失效（2026-09-19 CI 实证）。
from proactive.ase_engine import _local_now, sanitize_message
from utils import character_resolver, json_state
from utils import proactive_config as proactive_config_mod
from utils import session_key as session_key_mod
from utils.project_paths import project_path

# 回复模式单一真源（沉浸式/小说式）。出站守卫需要它来决定是否剥括号动作段
# ——不传时 terminal_reply_guard 的 reply_mode 缺省空串，沉浸式括号会原样
# 发给用户（2026-10-21 FIX-1：主动链「把带括号的示例喂进 prompt 又不拦」）。
from utils.reply_mode import read_reply_mode

logger = logging.getLogger("scheduler")

# 2026-11-21 可观测性批：后台 job 起止只记 DEBUG，避免 5 秒一次的
# 「控制命令消费」把 app.log 刷成心跳噪声；只有超过该阈值的慢 job 打
# WARNING（仍保留异常 ERROR 与慢任务可观测性）。
_SLOW_JOB_WARN_SECONDS = 30.0


def apply_wait_jitter(
    now: float,
    wait_minutes: int,
    jitter_seconds: float,
    *,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    """模型等待窗 + 随机抖动（T-4，2026-10-27「仿真人机制」）。

    ``jitter_seconds <= 0`` → 行为与旧实现逐位一致（``now + wait*60``）；
    否则在 ``[0, jitter_seconds]`` 均匀取一个正向偏移——主动消息不再精确
    卡在「模型说的第 N 分钟」这种机器节奏上。随机源可注入，测试可确定。
    """
    base = float(now) + float(wait_minutes) * 60.0
    if jitter_seconds <= 0:
        return base
    return base + float(rng(0.0, float(jitter_seconds)))


def _classify_deliver_error(err: str) -> str:
    """投递失败原因分类（2026-10-17 批，纯函数）。

    窗口拒收/通道掉线/静默时段/其他异常是几种不同的病——生产实证连续 11
    次失败全是「平台窗口拒收」，旧账本只有 backoff 阶梯看不出病型。返回
    账本 reason 后缀（空串=无分类）。
    """
    e = str(err or "")
    if not e:
        return ""
    if "send_api_rejected" in e or "prepare failed" in e:
        return "|window_rejected"
    if "channel_unavailable" in e or "通道不可用" in e:
        return "|channel_down"
    if "quiet_hours" in e:
        return "|quiet_hours"
    return "|send_error"

# ── N 规模批（2026-11-10）模块级常量 ─────────────────────
#: A1：每拍 LLM 决策的有界并发默认宽度（env `PROACTIVE_TICK_CONCURRENCY`
#: 可覆盖；≤1 钳到 1 = 原串行内联路径，非法值回落本默认）。
_TICK_CONCURRENCY_DEFAULT = 4
#: A4：账本驱逐 TTL（秒）——next_ok 与退避盖章 sidecar 共用 7 天，与
#: thread_plan 的 7 天 TTL 对齐；超期条目的 window_expired 消费路径（迟到
#: >7 天）被放弃，残余为可观测性微损（非投递语义变化）。
_LEDGER_TTL_SECONDS = 7 * 86400.0
#: A4：judge stash 上限——正常消费路径是 `_deliver` 投递时 pop（pop-at-
#: deliver，在飞 ≤ tick workers），上限远大于任何真实并发即可兜底残留。
_JUDGE_STASH_CAP = 64
#: A4：账本驱逐总开关（env `SCHEDULER_LEDGER_EVICT=0` 一行回滚）。
_LEDGER_EVICT_DISABLED = {"0", "false", "off", "no"}

# ── 主动线治理批（2026-11-21）模块级常量 ──────────────────
#: 连续投递失败熔断阈值：同一会话连续失败 ≥N 次即停止周期性重决策。
_DELIVER_CIRCUIT_THRESHOLD = 5
#: 半开探测基础冷却（分钟）：第 5 次失败后 30 分钟才放行一次探测，之后
#: 每次再失败翻倍，封顶 6 小时。
_DELIVER_CIRCUIT_BASE_MINUTES = 30
_DELIVER_CIRCUIT_MAX_MINUTES = 360
_CIRCUIT_DISABLED = {"0", "false", "off", "no"}
_TARGET_GATE_DISABLED = {"0", "false", "off", "no"}

# ── 主动线治理批（2026-11-22 L11）─────────────────────────
#: ``_deliver`` 的内容质量拦截类 outcome（per-session 镜像值）。这些是
#: 「草稿被守卫/judge 拒绝」，通道本身可能是好的——**不计入**投递熔断
#: 阶梯（连续 5 次守卫拦截就开 30 分钟熔断会把好线路误判成死线路），
#: 由调用方单独记账（reason 直接用 outcome 值，如 ``guard_intercepted``）。
_CONTENT_REJECT_OUTCOMES = frozenset({"guard_intercepted", "judge_rejected"})


def _deliver_circuit_enabled() -> bool:
    """熔断开关（env ``PROACTIVE_DELIVER_CIRCUIT=0`` 一行回滚）。"""
    return str(os.environ.get("PROACTIVE_DELIVER_CIRCUIT", "1")).strip().lower() not in (
        _CIRCUIT_DISABLED
    )


def _target_eligibility_enabled() -> bool:
    """目标集合资格门开关（env ``PROACTIVE_TARGET_ELIGIBILITY=0`` 一行回滚）。"""
    return str(
        os.environ.get("PROACTIVE_TARGET_ELIGIBILITY", "1")
    ).strip().lower() not in _TARGET_GATE_DISABLED


def _memory_curator_cron() -> tuple[int, int]:
    """夜间记忆整理的执行时刻（北京墙钟），返回 ``(hour, minute)``。

    2026-11-21 免费限流优化批：默认从 02:17 挪到 **03:40**——生产 02:17 的
    memory_curator 连续 10 次 agnes 调用触发 429+120s 熔断；02:17 与其他夜间
    任务（00:05 每日维护的余波、每小时重要日期检查）存在叠加可能，挪到更
    低谷时段降低撞限概率。env ``AI_GF_MEMORY_CURATOR_AT``（"HH:MM"）可覆盖；
    非法值回落默认，不因配置错误炸调度器。
    """
    raw = str(os.environ.get("AI_GF_MEMORY_CURATOR_AT", "")).strip()
    if not raw:
        return 3, 40
    try:
        hour_s, _, minute_s = raw.partition(":")
        hour = int(hour_s.strip())
        minute = int(minute_s.strip()) if minute_s.strip() else 0
    except ValueError:
        return 3, 40
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return 3, 40
    return hour, minute


#: 固定时刻的夜间 cron（北京墙钟）。🔴 新增固定夜间任务时必须登记到这里，
#: 供 memory_curator 的同分钟撞车检测使用（L10，2026-11-22）。
_FIXED_NIGHT_CRONS: dict[str, tuple[int, int]] = {
    "daily_maintenance": (0, 5),   # 每日维护
    "daily_reset": (0, 0),         # 每日重置
}

#: 撞车自动错峰步长（分钟）：足以错开同分钟并发起点，又不把任务挪出夜间低谷。
_NIGHT_CRON_STAGGER_STEP_MINUTES = 7


def _resolve_memory_curator_cron() -> tuple[int, int]:
    """memory_curator 的**最终**执行时刻：与既有夜间 cron 同分钟时自动错开
    并 WARNING 留痕（L10，2026-11-22）。

    取舍：不选「仅告警不挪」——同分钟叠加正是本批要治的「夜间 LLM 叠加
    → 429」病灶，告警不改行为等于没修；也不静默挪——WARNING 写明
    「配置值 → 实际值」，运维能在日志里看到显式配置被改写。按 7 分钟步长
    循环避让，直到不与任何已登记夜间 cron 同分钟。
    """
    hour, minute = _memory_curator_cron()
    occupied = dict(_FIXED_NIGHT_CRONS)
    final = (hour, minute)
    for _ in range(60):  # 步长 7 分钟，60 步覆盖全天；上限防意外死循环
        if final not in occupied.values():
            break
        total = (
            final[0] * 60 + final[1] + _NIGHT_CRON_STAGGER_STEP_MINUTES
        ) % 1440
        final = (total // 60, total % 60)
    if final != (hour, minute):
        hit = [name for name, hm in occupied.items() if hm == (hour, minute)]
        logger.warning(
            "memory_curator 配置时刻 %02d:%02d 与夜间任务(%s)同分钟，"
            "自动错开到 %02d:%02d（夜间 LLM 叠加防护）",
            hour, minute, ",".join(hit) or "unknown", final[0], final[1],
        )
    return final

# 成就兜底重算的角色库目录。锚定项目根而非 CWD（从非仓库根启动时
# CWD 相对路径会扫到空目录，导致成就兜底静默失效）；
# 同时保留为模块级常量，便于测试注入临时目录。
_CHARACTERS_DIR = project_path("config", "characters")

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    HAS_APSCHEDULER = True
except ImportError:
    HAS_APSCHEDULER = False
    logger.warning("APScheduler not installed, scheduler disabled")


def run_achievement_maintenance() -> int:
    """成就每日兜底重算（ADR-0014 每日维护路径，2026-09-01 第二阶段）。

    对角色库（config/characters/*.json 内部 id 字段）全部角色幂等重算：
    修复漏事件/历史数据漂移；读取时重算（GET achievements）仍是主路径。
    返回处理的角色数；角色库缺失或为空时返回 0。
    """
    import json as _json

    from api.achievement_engine import recalculate_achievements
    from api.database import _async_session as _ach_session_factory
    from api.path_security import sanitize_id as _sanitize_id

    # 锚定项目根，避免从非仓库根 CWD 启动时扫到空目录（扫不到 = 成就兜底静默失效）
    characters_dir = _CHARACTERS_DIR
    if not characters_dir.exists():
        return 0
    ids: list[str] = []
    for card_file in characters_dir.glob("*.json"):
        try:
            data = _json.loads(card_file.read_text(encoding="utf-8"))
            cid = _sanitize_id(str(data.get("id", "")))
            if cid:
                ids.append(cid)
        except Exception:  # noqa: BLE001
            logger.warning("成就兜底跳过无法解析的角色文件: %s", card_file.name)

    async def _recalc_all() -> None:
        async with _ach_session_factory() as session:
            for cid in ids:
                try:
                    await recalculate_achievements(session, cid)
                except Exception:  # noqa: BLE001
                    logger.warning("成就兜底重算失败: %s", cid, exc_info=True)

    asyncio.run(_recalc_all())
    return len(ids)


class ProactiveScheduler:
    """
    主动消息调度器

    定时检查 ASE 引擎，判断是否该主动发消息。
    早安/晚安由 ASEEngine._check_scene_triggers() 统一处理。
    """

    def __init__(
        self,
        ase_engine: Any | None = None,
        send_message_func: Callable[[str], None] | None = None,
        daily_maintenance_func: Callable[[], None] | None = None,
    ):
        self.ase = ase_engine
        self._send = send_message_func
        self._daily_maintenance = daily_maintenance_func
        # LLM 主动决策（用户裁决：时机与内容由模型判断，无策略闸）
        self._llm_provider: Any | None = None
        self._session_llm_resolver: Callable | None = None
        # 自问自答根治：主动消息送达后回写历史需要记忆服务
        self._memory: Any | None = None
        # AX 审查 B3：执行 LLM 自己给出的 wait_minutes（非硬编码日程表）
        # ── 节流账本（三步：init → _load_throttle_ledger → 变更时 _persist）──
        # 🔴 块E（2026-09-22 二次根治）：这四个账本此前**只存内存**，进程重启
        # 即归零。后果按账本分述：
        #   · `_llm_proactive_next_ok`：LLM 自判的 wait_minutes 与**投递失败的
        #     指数退避**一起丢 ⇒ 重启后立刻重试 → 形成「重启即打满」的循环。
        #   · `_deliver_fail_counts`：退避阶梯从 0 重新开始（5m 永远重新开始，
        #     永远升不到 120m 封顶）——不可达用户依旧每 5 分钟烧一次 LLM。
        #   · `_disabled_event_day`：每用户每日去重失效 ⇒ 重启当日再写一行。
        #   · `_important_dates_sent`：当日已发祝福重启后再发一遍（重复祝福）。
        # 现统一落盘到 `data/scheduler_config.json` 的 `throttle` 段（走
        # `utils.json_state` 原子写 + flock，与 `last_emotion_decay` 同源）。
        self._llm_proactive_next_ok: dict[str, float] = {}
        #: 决策线最近对话摘要（供 post-draft judge 使用，投递时弹出，不累积）。
        self._judge_recent: dict[str, list[str]] = {}
        #: parked 复提的「更早聊过的话题」摘要（2026-10-27 话题状态机 Q3）：
        #: 决策线投递前写入，`_deliver` 内弹出传给 judge；手动/祝福线为空。
        self._judge_topic: dict[str, str] = {}
        # P1-22：投递连续失败计数（指数退避；旧实现失败零退避，
        # 不可达用户每 5 分钟「生成→失败→再生成」，一天 288 次 LLM 零投递）
        self._deliver_fail_counts: dict[str, int] = {}
        # 2026-11-21 主动线治理批：连续失败熔断。键 = 会话键，值 = 半开探测
        # 时刻（epoch 秒）。连续失败达阈值后写入，到期后放行**一次**探测；
        # 探测成功清计数与熔断，失败按指数拉长下一窗口（跨重启随节流账本
        # 持久化）。熔断只跳过决策/生成，不写 vital_signs、不烧 provider。
        self._deliver_circuit_open: dict[str, float] = {}
        # P1-23：通道资产（WebSocketServer 连接/锁）所属事件循环的 getter，
        # 由装配层注入——调度线程直接 asyncio.run 跨循环调用属未定义行为
        self._delivery_loop_getter: Callable[[], Any] | None = None
        # P1-51：web_disabled 账本事件每用户每日至多一条（旧实现每 tick 写一行，
        # 关闭态反而涨得最快）
        self._disabled_event_day: dict[str, str] = {}
        # skip 账本治理（2026-10-12）：llm_wait_window（96% 账本噪声）与静默闸
        # （现状只 debug 不落账）套用同款每用户每日至多一条口径。与上面三个
        # 账本同走 init/load/persist/purge 四处同步纪律。
        self._wait_window_event_day: dict[str, str] = {}
        self._quiet_event_day: dict[str, str] = {}
        # 模型闸（2026-10-15 质量回调批）：model_degraded 账本事件每用户每日
        # 至多一条（与 quiet_hours 同口径噪声治理）。与上面各账本同走
        # init/load/persist/purge 四处同步纪律。
        self._model_degraded_event_day: dict[str, str] = {}
        # 确定性节奏闸账本治理（2026-10-17 批）：min_interval /
        # cooldown_after_reply / unanswered_limit / token_window_dead /
        # token_window_dying 这类**确定性** skip 按 「user|reason」每日至多
        # 一条（生产实证：unanswered_limit 每 5 分钟一行刷屏，P1-51 的每日
        # 治理当时只覆盖了 wait_window/quiet/disabled 三个 reason）。
        self._gate_skip_event_day: dict[str, str] = {}
        # 投递失败最近一次底层原因（供账本分类入账；_send_targeted 写入）。
        self._last_deliver_error: str = ""
        # ── N 规模批（2026-11-10）：并发化三件套 ─────────────
        # A2：账本互斥锁。tick 并发化（A1）后，LLM 决策/投递/账本写点跨线程
        # 并发，persist 快照与写点竞争会炸 "dict changed size during
        # iteration"（被 persist 的 except 吞掉 = 落盘丢失，R10 红测实证
        # 254/300 次）。🔴 锁序纪律：**锁内只动内存 dict，绝不调用
        # _persist_throttle_ledger / json_state.update_json** —— persist 的
        # 结构是「锁内快照 → 锁外 flock 写盘」，flock 与本锁禁止交叉获取
        # （交叉 = 死锁）。写点一律 `with self._ledger_scope(): 写`、锁外
        # persist；读点单键 get/pop 为 GIL 原子，不落锁（与旧串行语义一致）。
        self._ledger_lock = threading.Lock()
        # A3：投递失败原因 per-session 镜像（键 = str(session_key or "")）。
        # 旧实现只有 `_last_deliver_error` 标量——并发下 A 用户的失败原因会
        # 被串到 B 用户的账本事件 reason 后缀上（祝福线/手动线/tick worker
        # 跨线程共享标量，今天就在竞争）。镜像不进 persist 快照（内存瞬态，
        # GIL 原子写足够），读侧 pop 即消费、miss 回落旧标量（旧替身契约）。
        self._last_deliver_errors: dict[str, str] = {}
        # L11（2026-11-22）：_deliver 的结果标注 per-session 镜像（键 =
        # str(session_key or "")）。值为 _CONTENT_REJECT_OUTCOMES 之一时，
        # 决策线失败分支不计熔断阶梯、单独记账；"judge_unavailable"（judge
        # 供应商故障）不在豁免面内，按投递失败计入退避/熔断阶梯。与
        # _last_deliver_errors 同 A3 纪律：内存瞬态不落盘、_deliver 入口先清、
        # 读侧 pop 即消费。
        self._last_deliver_outcomes: dict[str, str] = {}
        # A4：`_deliver_fail_counts` 的盖章 sidecar（键集与 fail_counts 对应，
        # 计数自增时盖章）。本体**不做目标外驱逐**——P1-22 契约要求不可达
        # 用户的退避阶梯跨重启保留（test_p1_batch4_proactive_hub）；驱逐仅按
        # 盖章超 7 天 TTL 成对删除。缺章（旧数据/回填失败）= 永不驱逐。
        self._deliver_fail_seen: dict[str, float] = {}

        self._scheduler: Any = None
        self._active_tasks: dict[str, bool] = {}

        # 情绪时间衰减的独立基准（2026-09-22 修复，同日二次根治）。
        # 旧实现误用「距上次 ASE tick」当衰减时长——ASE 每 5 分钟跑一次并刷新
        # 基准，每日维护时刻 hours≈0.08，`apply_time_decay`（线性按小时）形同
        # 关闭，用户级引擎情绪永不冷却。
        # 🔴 首版修复（同日 9a54fca）以 `None` 作「本进程尚未衰减」哨兵，而
        # `_hours_since_last_emotion_decay()` 对 None 返回 0.0、`if hours > 0`
        # 永假、**推进基准的赋值语句又在该 if 内** —— 基准永远停在 None，
        # 衰减依然从未发生（换了一种死法，生产实证 00:05 日志 hours=0.01）。
        # 现改为**落盘 + 缺失即回填**：
        #   · 真源 = `data/scheduler_config.json` 的 `last_emotion_decay`
        #     （跨进程/重启一致，走 utils.json_state 原子写 + flock）；
        #   · 文件缺失/损坏 → 回填为「昨日维护时刻」，使下次维护得到 24h
        #     量级时长（而非 0），衰减立刻生效且不重复计（离线冷却另由引擎
        #     restore 按真实离线时长承担）。
        self._last_emotion_decay: datetime | None = self._load_last_emotion_decay()

        # 通道注册表（支持多通道投递）
        self._channels: dict[str, Callable[[], Any]] = {}        # name → sender_factory
        self._channel_instances: dict[str, Callable | None] = {}  # name → instantiated sender
        self._health_check_interval = 60  # 秒
        # 提醒到期投递任务（api 装配层注入；每分钟轮询，豁免静默时段）
        self._reminder_task: Callable[[], None] | None = None
        self._quiet_hours = (23, 7)       # 23:00-07:00 免打扰（web 端可调）
        # 块4（缺陷 D）：**暂停**此前只存在于 `orch._ase._paused`（单 worker 内存），
        # 生产 4 uvicorn worker 下 POST 落在任一 worker、调度器只在 master ——
        # 于是「按了暂停，她照发」；重启亦归零。现与 quiet_hours 同级：文件为真源、
        # master 每 tick 重载、LLM 决策**之前**生效。
        self._paused = False
        # 重要日期当日幂等记录（每小时任务 + 00:05 维护可能同日命中）
        self._important_dates_sent: set[str] = set()
        # AX P2：夜间记忆 curator
        self._curator_enabled = True

        # 知识库定期采集（Vault collect）— web 控制端开关
        self._vault_enabled = False
        self._vault_interval_min = 60
        # 配置以 data/scheduler_config.json 为跨 worker 真源（4 uvicorn worker
        # 中仅 master 持有调度器，GET/POST 可能落到任一 worker——文件保证读一
        # 致，master 每次 _check_ase 重载保证写最终生效 ≤5 分钟）。
        # 路径锚定项目根（见 _CONFIG_PATH）：相对路径按 CWD 解析，从非仓库根
        # 启动时会静默读写另一个文件，表现为"开关保存成功但不生效"。
        self._load_config_file()
        # 节流账本从同一真源回填（必须在 _load_config_file 之后：两者共用
        # `_CONFIG_PATH`，且账本不参与上面那几个开关的同步逻辑）。
        self._load_throttle_ledger()

        logger.info("ProactiveScheduler initialized (APScheduler=%s)", HAS_APSCHEDULER)

    def set_llm_provider(self, llm: Any | None) -> None:
        """注入 LLM，供主动消息决策（P1：LLM 判时机与文案）。"""
        self._llm_provider = llm

    def set_session_llm_resolver(self, resolver: Callable) -> None:
        self._session_llm_resolver = resolver

    def set_memory(self, memory: Any | None) -> None:
        """注入记忆服务，供主动消息**送达后回写对话历史**（自问自答根治）。"""
        self._memory = memory

    def _resolve_memory(self) -> Any | None:
        if self._memory is not None:
            return self._memory
        try:
            from api.deps import deps

            orch = getattr(deps, "orch", None)
            comps = getattr(orch, "components", None)
            if isinstance(comps, dict):
                return comps.get("memory")
        except Exception:  # noqa: BLE001
            pass
        return None

    def _record_outbound(
        self, message: str, session_key: str | None, character_id: str | None = None,
        channel: str = "proactive",
    ) -> None:
        """定向投递成功后把这句写进该会话历史（无会话键的广播无法归属，不写）。

        🔴 2026-09-22：必须带 **character_id**。出站 assistant 行此前无归属，
        而角色过滤含 `OR character_id = ''`（空归属恒保留）→ 切角色后新角色
        把上一角色的主动消息当成自己说过的。
        """
        if not session_key:
            return
        mem = self._resolve_memory()
        record = getattr(mem, "record_outbound_message", None)
        if record is None:
            return
        try:
            record(
                message=message,
                session_id=str(session_key),
                character_id=self._resolve_character_id(str(session_key)) if character_id is None else character_id,
                channel=str(channel or "proactive"),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("主动消息回写历史失败 session=%s: %s", session_key, e)

    @staticmethod
    def _resolve_character_id(session_key: str) -> str:
        """会话键 → 角色 id（唯一 owner：utils.character_resolver）。

        `"default"`（内置十四）是合法值非"解析失败"；解析不到时回落内置卡。
        """
        try:
            from api.deps import deps

            gf = getattr(deps, "gf", None)
        except Exception:  # noqa: BLE001
            gf = None
        cid = character_resolver.resolve_character_id(session_key, gf)
        if character_resolver.is_builtin(cid):
            return session_key_mod.character_suffix_of(session_key) or cid
        return cid

    def _resolve_proactive_llm(self, eng: Any | None = None) -> Any | None:
        if self._llm_provider is not None:
            return self._llm_provider
        if eng is not None:
            llm = getattr(eng, "_llm", None)
            if llm is not None:
                return llm
        try:
            from api.deps import deps

            orch = getattr(deps, "orch", None)
            comps = getattr(orch, "components", None)
            if isinstance(comps, dict):
                return comps.get("llm")
        except Exception:  # noqa: BLE001
            pass
        return None

    def _primary_model_ok(self) -> bool:
        """首选供应商（链首位）是否可用：熔断开闸期间主动消息不生成。

        2026-10-15 质量回调批：生产实证 agnes 熔断窗内全量流量降级免费档
        智谱，主动消息出客服腔——宁可不发也不让降级模型代写（用户裁决）。
        网关无该方法（旧对象/stub）→ True（不拦，向后兼容）。
        ⚠️ getattr 防御：既有测试以 __new__ 构造 stub 不设 _llm_provider，
        真实实例 __init__ 必然有该属性。
        """
        llm = getattr(self, "_llm_provider", None)
        if llm is None:
            with contextlib.suppress(Exception):
                from api.deps import deps
                comps = getattr(getattr(deps, "orch", None), "components", None)
                if isinstance(comps, dict):
                    llm = comps.get("llm")
        if llm is None:
            return True
        try:
            status = getattr(llm, "primary_provider_status", None)
            if not callable(status):
                return True
            return bool(status()[1])
        except Exception:  # noqa: BLE001
            return True

    def _record_model_degraded(self, user_key: str, character_id: str = "") -> None:
        """model_degraded 账本落账（每用户每日至多一条，与 quiet_hours 同口径）。

        两处共用（2026-10-16 三连同义批 A）：① 事前闸 `_primary_model_ok` 命中；
        ② 决策调用 allow_fallback=False 抛 ProviderError（in-call 降级被禁）——
        事前闸只覆盖「tick 时已熔断」，覆盖不到「调用当场超时、链内静默降级」。
        getattr 防御：__new__ stub 只补部分账本属性（真实实例 __init__ 必有）。
        时钟用函数内局部导入（与 `_llm_proactive_one_user` 同规）——测试对
        `ase_engine._local_now` 的 monkeypatch 才能生效。
        """
        from proactive.ase_engine import _local_now

        today_m = _local_now().date().isoformat()
        degraded_day = getattr(self, "_model_degraded_event_day", None)
        if degraded_day is None:
            degraded_day = self._model_degraded_event_day = {}
        # A2：判定与写入在锁内完成；append（agent_plane IO）与 persist 在锁外
        # ——「当日首条」语义与串行等价（同拍并发只有一线程拿到 _first_today）。
        _first_today = False
        with self._ledger_scope():
            if degraded_day.get(str(user_key)) != today_m:
                degraded_day[str(user_key)] = today_m
                _first_today = True
        if _first_today:
            from shisi.agent_plane.runtime import append_proactive_event

            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="model_degraded",
                character_id=character_id or self._resolve_character_id(str(user_key)),
            )
            self._persist_throttle_ledger()
        logger.debug("proactive 首选模型不可用（禁降级跳过）user=%s", user_key)

    def _emit_skip_event_daily(
        self,
        user_key: str,
        reason: str,
        *,
        character_id: str = "",
        wait_minutes: int | None = None,
        message: str = "",
    ) -> bool:
        """确定性 skip 账本落账（**每 user|reason 每日至多一条**，2026-10-17 批）。

        生产实证：unanswered_limit 硬闸命中期间每 5 分钟 tick 写一条完全相同的
        skip 事件（一天 288 行零信息量），把账本里真正有信号的事件（决策结果/
        投递失败）淹掉——与 P1-51 治理 llm_wait_window 前的 96% 噪声同型。
        口径与 `_record_model_degraded` 一致：首日首条落账，当日后续命中只
        留 debug；账本变更即落盘。返回是否真落了账（测试钉降噪语义用）。
        """
        from proactive.ase_engine import _local_now

        today_s = _local_now().date().isoformat()
        dedup_key = f"{user_key}|{reason}"
        day_map = getattr(self, "_gate_skip_event_day", None)
        if day_map is None:
            day_map = self._gate_skip_event_day = {}
        # A2：判定与写入在锁内；append/persist 在锁外（锁序纪律）
        _first_today = False
        with self._ledger_scope():
            if day_map.get(dedup_key) != today_s:
                day_map[dedup_key] = today_s
                _first_today = True
        if not _first_today:
            logger.debug("proactive 确定性闸命中（当日已落账，降噪跳过）user=%s reason=%s", user_key, reason)
            return False
        from shisi.agent_plane.runtime import append_proactive_event

        append_proactive_event(
            session_key=user_key,
            sent=False,
            reason=reason,
            wait_minutes=wait_minutes,
            message=message,
            character_id=character_id or self._resolve_character_id(str(user_key)),
        )
        self._persist_throttle_ledger()
        return True

    # ── 连续投递失败熔断（2026-11-21 主动线治理批） ─────────────

    def _deliver_circuit_active(self, user_key: str) -> bool:
        """熔断是否仍拦截该会话；到期则原子放行**一次**半开探测。

        ``_deliver_circuit_open`` 的值是「允许下一次探测的时刻」。到期时
        把它改写成一个很短的**探测租约**（60s）：第一个 tick 领取并放行，
        其余并发 tick 在租约内继续被拦下，避免半开瞬间并发探测打爆
        provider；探测失败由 `_register_deliver_failure` 覆盖为完整冷却。
        """
        key = str(user_key or "")
        now = time.time()
        with self._ledger_scope():
            circuit = getattr(self, "_deliver_circuit_open", None)
            if not isinstance(circuit, dict):
                return False
            until = circuit.get(key)
            if until is None:
                # 跨重启兜底：熔断映射丢失但失败计数已到阈值 → 重新开闸
                fails = int(self._deliver_fail_counts.get(key, 0) or 0)
                if fails >= _DELIVER_CIRCUIT_THRESHOLD:
                    circuit[key] = now + _DELIVER_CIRCUIT_BASE_MINUTES * 60.0
                    until = circuit[key]
                else:
                    return False
            if now < float(until):
                return True
            # 到期：写入探测租约（不是 pop；pop 会让并发第二线程也看到 None）
            circuit[key] = now + 60.0
            # 2026-11-21 治理批：登记「本轮是半开探测放行」。若这次决策最终
            # 未产生真实投递（should_contact=False 且无等待窗），由
            # `_rearm_deliver_circuit_after_probe` 把该会话重置回完整冷却，
            # 避免死会话每 60s 租约到期就再烧一次决策 LLM。
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if not isinstance(probe_keys, set):
                probe_keys = self._deliver_circuit_probe_keys = set()
            probe_keys.add(key)
        persist = getattr(self, "_persist_throttle_ledger", None)
        if callable(persist):
            persist()
        return False

    def _rearm_deliver_circuit_after_probe(self, user_key: str) -> None:
        """半开探测未产生真实投递 → 重新置回完整熔断冷却（2026-11-21 治理批）。

        半开探测租约（60s）放行的决策若 ``should_contact=False`` 且未给出
        等待窗（wait_minutes<=0），本轮既没有投递、也没有退避窗——60s 后
        探测租约到期又会放行一次决策，死会话从此每分钟白烧一次决策 LLM
        （真失败路径有 `_register_deliver_failure` 兜底，此路径没有）。
        处理：按**当前失败计数**对应的完整冷却重新开闸（不递增失败计数——
        本轮没有真实投递，不应污染失败退避阶梯），并同步覆盖 wait-window 闸
        （与 `_register_deliver_failure` 同纪律）。非探测轮次（标记不在册）
        与熔断开关关闭时是 no-op。
        """
        key = str(user_key or "")
        probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
        if not isinstance(probe_keys, set) or key not in probe_keys:
            return
        # 消费探测标记：无论后续是否真的重开闸，本轮探测已闭环
        probe_keys.discard(key)
        if not _deliver_circuit_enabled():
            return
        now = time.time()
        with self._ledger_scope():
            fails = int(self._deliver_fail_counts.get(key, 0) or 0)
            if fails >= _DELIVER_CIRCUIT_THRESHOLD:
                cooldown_min = min(
                    _DELIVER_CIRCUIT_BASE_MINUTES
                    * (2 ** (fails - _DELIVER_CIRCUIT_THRESHOLD)),
                    _DELIVER_CIRCUIT_MAX_MINUTES,
                )
            else:
                # 计数不足阈值（如重启丢账）：按基础冷却兜底重开
                cooldown_min = _DELIVER_CIRCUIT_BASE_MINUTES
            circuit = getattr(self, "_deliver_circuit_open", None)
            if not isinstance(circuit, dict):
                circuit = self._deliver_circuit_open = {}
            circuit[key] = now + cooldown_min * 60.0
            # 半开时刻必须同时覆盖 wait-window 闸（同 `_register_deliver_failure`）
            next_ok = getattr(self, "_llm_proactive_next_ok", None)
            if not isinstance(next_ok, dict):
                next_ok = self._llm_proactive_next_ok = {}
            next_ok[key] = circuit[key]
        persist = getattr(self, "_persist_throttle_ledger", None)
        if callable(persist):
            persist()
        logger.info(
            "proactive 半开探测未投递，重置熔断冷却 user=%s cooldown=%smin",
            key, cooldown_min,
        )

    def _register_deliver_failure(self, user_key: str) -> tuple[int, int]:
        """记一次投递失败，返回 ``(连续失败数, 本次退避分钟)``。

        失败数达 ``_DELIVER_CIRCUIT_THRESHOLD`` 时写熔断时刻：第 5 次后
        30 分钟、之后每次再失败翻倍，封顶 6 小时。计数、退避与熔断在同一
        临界区一次算好（A2 并发纪律），落盘由调用方在锁外执行。
        """
        import time as _time

        key = str(user_key or "")
        now = _time.time()
        with self._ledger_scope():
            # 真实投递失败：本轮不再是「未投递的半开探测」（下方会按完整
            # 冷却重开闸），消费探测标记防残留。
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if isinstance(probe_keys, set):
                probe_keys.discard(key)
            fails = self._deliver_fail_counts.get(key, 0) + 1
            self._deliver_fail_counts[key] = fails
            backoff_min = min(5 * (3 ** (fails - 1)), 120)
            self._llm_proactive_next_ok[key] = now + backoff_min * 60.0
            seen = getattr(self, "_deliver_fail_seen", None)
            if seen is None:
                seen = self._deliver_fail_seen = {}
            seen[key] = now
            if fails >= _DELIVER_CIRCUIT_THRESHOLD and _deliver_circuit_enabled():
                circuit = getattr(self, "_deliver_circuit_open", None)
                if circuit is None:
                    circuit = self._deliver_circuit_open = {}
                cooldown = min(
                    _DELIVER_CIRCUIT_BASE_MINUTES
                    * (2 ** (fails - _DELIVER_CIRCUIT_THRESHOLD)),
                    _DELIVER_CIRCUIT_MAX_MINUTES,
                )
                circuit[key] = now + cooldown * 60.0
                # 半开时刻必须同时覆盖 wait-window 闸：否则熔断到期后仍会被
                # 120 分钟的退避封顶挡住，30 分钟探测永远到不了投递层。
                self._llm_proactive_next_ok[key] = circuit[key]
                # 日志/账本写实际等待（30/60/...），不写阶梯封顶的 120m
                backoff_min = int(cooldown)
        return fails, backoff_min

    def _clear_deliver_failure(self, user_key: str) -> bool:
        """成功送达：清连续失败计数、盖章 sidecar 与熔断（自动解除）。"""
        key = str(user_key or "")
        cleared = False
        with self._ledger_scope():
            # 真实投递成功：探测闭环，消费半开探测标记
            probe_keys = getattr(self, "_deliver_circuit_probe_keys", None)
            if isinstance(probe_keys, set):
                probe_keys.discard(key)
            if self._deliver_fail_counts.pop(key, None) is not None:
                cleared = True
            seen = getattr(self, "_deliver_fail_seen", None)
            if isinstance(seen, dict) and seen.pop(key, None) is not None:
                cleared = True
            circuit = getattr(self, "_deliver_circuit_open", None)
            if isinstance(circuit, dict) and circuit.pop(key, None) is not None:
                cleared = True
        return cleared

    def register_channel(self, name: str, sender_factory: Callable[[], Any]) -> None:
        """
        注册并初始化消息通道

        参数:
            name: 通道名称 (如 "wechat", "websocket", "console")
            sender_factory: 返回 async send(message) 可调用对象的工厂函数
        """
        if name in self._channels:
            logger.warning("通道 '%s' 重复注册，将覆盖旧通道", name)
        self._channels[name] = sender_factory
        try:
            instance = sender_factory()
            self._channel_instances[name] = instance
            logger.info("消息通道已注册并初始化: %s", name)
        except Exception as e:
            logger.warning("消息通道初始化失败: %s - %s（稍后重试）", name, e)
            self._channel_instances[name] = None

    def register_reminder_task(self, task: Callable[[], None]) -> None:
        """注册提醒到期轮询任务（每分钟；静默豁免与定向投递由 task 内部负责）。

        可在 start() 之后调用（api 装配时序晚于 scheduler.start()），
        此时立即挂 job；start() 之前注册则由 start() 统一挂。
        """
        self._reminder_task = task
        if self._scheduler is not None and getattr(self._scheduler, "running", False):
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_reminder_check, "reminder_check"),
                IntervalTrigger(minutes=1),
                id="reminder_check",
                name="提醒到期投递检查",
                replace_existing=True,
                misfire_grace_time=30,
                coalesce=True,
            )
            logger.info("提醒到期投递任务已注册（scheduler 运行中，立即挂载）")

    def _safe_job_wrapper(self, job_fn: Callable, job_name: str) -> Callable:
        def wrapper(*args, **kwargs):
            # 缺陷 A 收口：这里是全部后台任务的唯一咽喉 —— 谁真的跑过 job，谁
            # 才证明"驻留运行时活着"。四 worker 部署里只有 master 会走到这里，
            # 于是别的过程第一次能跨进程读出「调度主在跑 / 多久没跳 / 宿主是谁」。
            self._beat_resident_runtime()
            started = time.monotonic()
            logger.debug("[scheduler][step=job_start] job=%s", job_name)
            try:
                return job_fn(*args, **kwargs)
            except Exception as e:
                logger.error("Scheduled job '%s' failed: %s", job_name, e, exc_info=True)
            finally:
                elapsed = time.monotonic() - started
                # 2026-11-21：短 job 的起止降为 DEBUG；慢 job 才 WARNING。
                if elapsed >= _SLOW_JOB_WARN_SECONDS:
                    logger.warning(
                        "[scheduler][step=job_slow] job=%s elapsed=%.1fs",
                        job_name,
                        elapsed,
                    )
                else:
                    logger.debug(
                        "[scheduler][step=job_end] job=%s elapsed=%.1fs",
                        job_name,
                        elapsed,
                    )
        return wrapper

    def _beat_resident_runtime(self) -> None:
        """向控制面续驻留心跳；控制面缺席（单进程开发）时静默跳过。"""
        rp = self._plane()
        if rp is None:
            return
        try:
            rp.runtime_beat("scheduler")
        except Exception as e:  # noqa: BLE001
            logger.debug("驻留运行时心跳失败: %s", e)

    def start(self) -> bool:
        """
        启动所有定时任务

        Returns:
            是否成功启动
        """
        if not HAS_APSCHEDULER:
            logger.warning("APScheduler not available, cannot start scheduler")
            return False

        if self._scheduler and self._scheduler.running:
            logger.info("Scheduler already running")
            return True

        try:
            # 2026-11-21 时间口径统一批：cron 必须显式北京时区。APScheduler 默认
            # 跟随宿主本地时区——部署到 UTC 容器时 00:05 会跑成本地 08:05，
            # 每日维护/早安/情绪衰减的「本地日」边界整体错 8 小时。
            from utils.local_time import _BEIJING

            self._scheduler = BackgroundScheduler(daemon=True, timezone=_BEIJING)

            # 1. ASE 检查（每5分钟）
            self._scheduler.add_job(
                self._safe_job_wrapper(self._check_ase, "ase_check"),
                IntervalTrigger(minutes=5),
                id="ase_check",
                name="ASE主动消息检查",
                replace_existing=True,
                misfire_grace_time=60,
                coalesce=True,
            )

            # 2. 每日维护（00:05）
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_daily_maintenance, "daily_maintenance"),
                CronTrigger(hour=0, minute=5),
                id="daily_maintenance",
                name="每日维护",
                replace_existing=True,
                misfire_grace_time=60,
                coalesce=True,
            )
            # AX P2：夜间记忆 curator（默认 03:40，env 可覆盖；2026-11-21
            # 免费限流优化批——原 02:17 的批量 LLM 调用曾连续触发供应商
            # 429+120s 熔断，挪到流量更低的时段并降低与其他任务的叠加概率）
            # L10（2026-11-22）：注册前做同分钟撞车检测——env 把执行时刻配到
            # 与 daily_maintenance(00:05) 等夜间 cron 同分钟时自动错峰 + WARNING，
            # 防「夜间 LLM 叠加 → 429」复发。
            _curator_hour, _curator_minute = _resolve_memory_curator_cron()
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_memory_curator, "memory_curator"),
                CronTrigger(hour=_curator_hour, minute=_curator_minute),
                id="memory_curator",
                name="夜间记忆整理",
                replace_existing=True,
                misfire_grace_time=600,
                coalesce=True,
            )

            # 3. 每日 ASE 重置（00:00）
            self._scheduler.add_job(
                self._safe_job_wrapper(self._reset_daily, "daily_reset"),
                CronTrigger(hour=0, minute=0),
                id="daily_reset",
                name="每日重置",
                replace_existing=True,
            )

            # 4. 状态持久化（每10分钟）
            self._scheduler.add_job(
                self._safe_job_wrapper(self._save_state, "save_state"),
                IntervalTrigger(minutes=10),
                id="save_state",
                name="状态持久化",
                replace_existing=True,
                misfire_grace_time=120,
                coalesce=True,
            )

            # 5. 通道健康检查（每60秒）
            self._scheduler.add_job(
                self._safe_job_wrapper(self._health_check_channels, "health_check_channels"),
                IntervalTrigger(seconds=self._health_check_interval),
                id="health_check_channels",
                name="通道健康检查",
                replace_existing=True,
                misfire_grace_time=30,
                coalesce=True,
            )

            # 6. 重要日期补发检查（每小时）
            #    00:05 的每日维护恒落在免打扰时段(23-7)内 → 生日/纪念日祝福
            #    会被 _send_to_all() 静默丢弃。改为每小时重试一次，由
            #    _check_important_dates() 内的静默判定 + 当日幂等键保证
            #    「静默结束后第一时间送达，且当日只发一次」。
            self._scheduler.add_job(
                self._safe_job_wrapper(self._check_important_dates, "important_dates"),
                IntervalTrigger(hours=1),
                id="important_dates",
                name="重要日期补发检查",
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
            )

            # 7. 提醒到期投递检查（每分钟；豁免静默时段）
            #    叫醒类提醒（如 06:00）恰落在静默窗内，绝不能套用主动消息的
            #    静默闸门 —— 用户明确要求「六点叫我起床」却收不到，即此缺陷。
            #    task 由 api 装配层注入（register_reminder_task）；未注入则不挂。
            if self._reminder_task is not None:
                self._scheduler.add_job(
                    self._safe_job_wrapper(self._run_reminder_check, "reminder_check"),
                    IntervalTrigger(minutes=1),
                    id="reminder_check",
                    name="提醒到期投递检查",
                    replace_existing=True,
                    misfire_grace_time=30,
                    coalesce=True,
                )

            # 8. 热点知识采集（每60分钟）
            #    开关与真实间隔由 config/hot_topics.yaml 单一真源判——
            #    collect_if_due 内部自限速，注册频率高于配置间隔只是空转 skip。
            self._scheduler.add_job(
                self._safe_job_wrapper(self._run_hot_topics_collect, "hot_topics_collect"),
                IntervalTrigger(minutes=60),
                id="hot_topics_collect",
                name="热点知识采集",
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
            )

            # 9. 跨 worker 控制命令消费（每5秒；W3 缺陷 E）
            #    API worker 里 3/4 没有调度器（run_api 选主把非 master 的
            #    components['scheduler'] 置 None），手动发送只能落持久命令；
            #    本进程是 master，执行后回写**真实回执**（受理才算数）。
            self._scheduler.add_job(
                self._safe_job_wrapper(self._drain_control_commands, "control_commands"),
                IntervalTrigger(seconds=5),
                id="control_commands",
                name="控制命令消费",
                replace_existing=True,
                misfire_grace_time=10,
                coalesce=True,
                max_instances=1,
            )

            self._scheduler.start()
            # 装配完成当场打一拍：最快的心跳 job 也要等 5 分钟才首跑，新 master
            # 若等首拍才有心跳，这段窗口会被读成「驻留运行时死了」。
            self._beat_resident_runtime()
            # 知识库定期采集任务按持久化配置恢复
            self._sync_vault_job()
            logger.info("Scheduler started with %d jobs", len(self._scheduler.get_jobs()))
            return True

        except Exception as e:  # noqa: BLE001
            logger.error("Failed to start scheduler: %s", e)
            return False

    def stop(self) -> None:
        """停止调度器"""
        if self._scheduler and self._scheduler.running:
            self._save_state()
            self._scheduler.shutdown(wait=False)
            logger.info("Scheduler stopped")

    # ── 定时任务 ─────────────────────────────────────────

    def set_quiet_hours(self, start: int, end: int) -> None:
        """设置免打扰时段（web 控制端可调；0-23 整点）。

        同步注入 ASE 引擎：引擎需在**生成前**就知道静默时段，否则会生成
        消息→扣配额→投递被丢弃（2026-09-19 生产事故根因）。
        """
        if not (0 <= int(start) <= 23 and 0 <= int(end) <= 23):
            raise ValueError(f"免打扰小时必须在 0-23：got {start}-{end}")
        self._quiet_hours = (int(start), int(end))
        if self.ase is not None and hasattr(self.ase, "set_quiet_hours"):
            self.ase.set_quiet_hours(self._quiet_hours[0], self._quiet_hours[1])
        self._save_config_file()
        logger.info("免打扰时段已更新: %02d:00-%02d:00", start, end)

    def get_quiet_hours(self) -> tuple[int, int]:
        return self._quiet_hours

    # ── 知识库定期采集（web 开关 + 持久化）──────────────

    # 跨 worker 配置真源路径 —— 必须锚定项目根（绝对路径）。
    # 旧实现为 Path("data")/"scheduler_config.json"（相对路径）：按进程 CWD 解析，
    # 从非仓库根启动/测试时读写到另一个文件，导致
    # ① 开关"保存成功但不生效"；② 测试读到宿主机脏值而失败。
    _CONFIG_PATH = project_path("data", "scheduler_config.json")

    def get_vault_config(self) -> dict[str, Any]:
        return {
            "enabled": self._vault_enabled,
            "interval_minutes": self._vault_interval_min,
        }

    def set_vault_collect(self, enabled: bool, interval_minutes: int | None = None) -> dict[str, Any]:
        """web 控制端开关：启用/停用知识库定期采集，立即生效并持久化。"""
        self._vault_enabled = bool(enabled)
        if interval_minutes is not None:
            self._vault_interval_min = max(10, int(interval_minutes))
        self._save_config_file()
        self._sync_vault_job()
        logger.info("知识库定期采集: enabled=%s interval=%dmin", self._vault_enabled, self._vault_interval_min)
        return self.get_vault_config()

    # ── 跨 worker 配置文件（data/scheduler_config.json 为真源）──

    @classmethod
    def _read_config_file(cls) -> dict[str, Any]:
        data = json_state.read_json(cls._CONFIG_PATH, default={})
        return data if isinstance(data, dict) else {}

    @classmethod
    def write_config_file(
        cls,
        quiet_hours: tuple[int, int] | None = None,
        vault_enabled: bool | None = None,
        vault_interval: int | None = None,
        follow_up: dict[str, Any] | None = None,
        llm_proactive: dict[str, Any] | None = None,
        proactive_paused: bool | None = None,
    ) -> dict[str, Any]:
        # P1-53 续（2026-09-21）：读-改-写必须**跨进程**互斥。旧实现只持
        # `cls._CONFIG_LOCK`（进程内 threading.Lock），而本文件是 4 个 uvicorn
        # worker 共读的跨 worker 真源 —— 多 worker 同时保存仍是陈旧快照互相覆盖，
        # 注释宣称的「加锁」在生产拓扑下不成立。现委托 `utils.json_state`
        # （flock + os.replace），全项目状态文件统一走这一个 owner。
        def _mutate(data: dict[str, Any]) -> None:
            if quiet_hours is not None:
                data["quiet_hours"] = {"start": int(quiet_hours[0]), "end": int(quiet_hours[1])}
            if follow_up is not None:
                data["follow_up"] = dict(follow_up)
            if llm_proactive is not None:
                cur = data.get("llm_proactive") or {}
                if not isinstance(cur, dict):
                    cur = {}
                cur.update({k: v for k, v in llm_proactive.items() if v is not None})
                data["llm_proactive"] = cur
            vault = data.get("vault") or {}
            if not isinstance(vault, dict):
                vault = {}
            if vault_enabled is not None:
                vault["enabled"] = bool(vault_enabled)
            if vault_interval is not None:
                vault["interval_minutes"] = max(10, int(vault_interval))
            data["vault"] = vault
            if proactive_paused is not None:
                blk = data.get("proactive")
                if not isinstance(blk, dict):
                    blk = {}
                blk["paused"] = bool(proactive_paused)
                data["proactive"] = blk

        try:
            return json_state.update_json(cls._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("调度器配置保存失败: %s", e)
            return cls._read_config_file()

    def get_proactive_jitter_seconds(self) -> float:
        """主动等待窗抖动上限（T-4，2026-10-27）：默认 120s，0 = 关闭。

        真源：``data/scheduler_config.json`` → ``llm_proactive.jitter_seconds``
        （热读；坏值/缺失回落默认；上限 900s 防手改放大成「永远不回」）。
        """
        try:
            from utils import json_state

            data = json_state.read_json(self._CONFIG_PATH, default={})
            block = data.get("llm_proactive") if isinstance(data, dict) else None
            value = block.get("jitter_seconds", 120) if isinstance(block, dict) else 120
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return 120.0
            return max(0.0, min(900.0, float(value)))
        except Exception:  # noqa: BLE001
            return 120.0
        from proactive.llm_proactive import DEFAULT_WEB_CONFIG, read_web_proactive_config

        cfg = read_web_proactive_config()
        qs, qe = self.get_quiet_hours() if hasattr(self, "get_quiet_hours") else (23, 7)
        return {
            **DEFAULT_WEB_CONFIG,
            **cfg,
            "quiet_hours_start": qs,
            "quiet_hours_end": qe,
        }

    # ── 迟到容忍窗（爱语 ILinkService.j():710-740 [目标, 目标+窗] 语义对齐）──

    #: ``humanize.proactive_window_minutes`` 缺省 10 分钟（爱语键位）。
    _PROACTIVE_WINDOW_DEFAULT_MINUTES = 10
    #: 窗口时长的读侧闭区间；越界/类型不符 → 回落默认
    #: （与 ``utils/humanize_config`` 逐字段容错同口径，不让一个手改坏的
    #: 真源文件把决策链炸掉）。
    _PROACTIVE_WINDOW_MIN_MINUTES = 1
    _PROACTIVE_WINDOW_MAX_MINUTES = 24 * 60

    def _proactive_window_config(self) -> tuple[bool, int]:
        """热读 ``data/scheduler_config.json`` 的 ``humanize.proactive_window_*``。

        返回 ``(是否启用, 窗口分钟数)``；默认 ``(False, 10)`` = **窗口关闭**，
        保持「到点即触发」现状（零行为变更，见 :meth:`_llm_proactive_one_user`
        的窗判定注释）。读侧**每次热读、无进程缓存**（照
        ``utils/humanize_config.read_humanize`` 的 4-worker 口径：任一进程
        原子写改键后，其他进程下一次决策立即看到）。
        """
        try:
            data = self._read_config_file() or {}
        except Exception:  # noqa: BLE001
            return False, self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        block = data.get("humanize")
        if not isinstance(block, dict):
            return False, self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        enable = block.get("proactive_window_enable")
        enabled = enable if isinstance(enable, bool) else False
        minutes = block.get("proactive_window_minutes")
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not (self._PROACTIVE_WINDOW_MIN_MINUTES <= minutes <= self._PROACTIVE_WINDOW_MAX_MINUTES)
        ):
            minutes = self._PROACTIVE_WINDOW_DEFAULT_MINUTES
        return enabled, minutes

    def _load_config_file(self) -> None:
        data = self._read_config_file()
        qh = data.get("quiet_hours") or {}
        if "start" in qh and "end" in qh:
            with contextlib.suppress(TypeError, ValueError):
                self._quiet_hours = (int(qh["start"]), int(qh["end"]))
        # 免打扰时段必须同步注入 ASE 引擎：引擎在生成前就要知道静默时段，
        # 否则会「生成→扣配额→投递被丢弃」（2026-09-19 生产事故根因）。
        if self.ase is not None and hasattr(self.ase, "set_quiet_hours"):
            self.ase.set_quiet_hours(self._quiet_hours[0], self._quiet_hours[1])
        # 块4（缺陷 D）：暂停同样以文件为准回填，并按当前值同步引擎侧闸门
        # （引擎内那份 `_paused` 只是 tick 级闸，LLM 决策链要的是调度器这份）。
        proactive_blk = data.get("proactive")
        if isinstance(proactive_blk, dict) and "paused" in proactive_blk:
            self._paused = bool(proactive_blk["paused"])
            self._sync_paused_to_engines()
        vault = data.get("vault") or {}
        if "enabled" in vault:
            self._vault_enabled = bool(vault["enabled"])
        if "interval_minutes" in vault:
            self._vault_interval_min = max(10, int(vault["interval_minutes"]))

    # ── 暂停（web 开关；跨 worker / 重启一致的主动消息总闸）──

    def set_paused(self, paused: bool) -> bool:
        """暂停/恢复主动消息。**只**改暂停开关，绝不借道改写频率参数
        （DECISION_LEDGER:118 明令禁止用「暂停」恢复硬频率闸）。"""
        self._paused = bool(paused)
        self.write_config_file(proactive_paused=self._paused)
        self._sync_paused_to_engines()
        logger.info("主动消息暂停开关: paused=%s", self._paused)
        return self._paused

    def is_paused(self) -> bool:
        return bool(self._paused)

    def _sync_paused_to_engines(self) -> None:
        """把暂停态扇出到 ASE 引擎（tick 级闸与调度级闸同一口径）。"""
        if self.ase is None or not hasattr(self.ase, "apply_runtime_config"):
            return
        with contextlib.suppress(Exception):
            self.ase.apply_runtime_config(paused=self._paused)

    @staticmethod
    def _plane():
        """控制面 ``proactive.runtime_plane`` —— fail-soft，不可用时返回 None。

        与 ``api.run_api._plane`` / ``wechat_direct.wechat_connector._plane`` 同口径：
        缺控制面只意味着「没有跨 worker 命令面」，本机手动发送仍可直投。
        """
        try:
            from proactive import runtime_plane

            return runtime_plane
        except Exception as e:  # noqa: BLE001
            logger.debug("控制面不可用，手动发送退回本机直投: %s", e)
            return None

    def manual_send_now(
        self, session_key: str, message_type: str | None = None,
    ) -> dict[str, Any]:
        """控制台自测：在**指定会话**上生成一条主动消息并走真实 `_deliver` 定向投递。

        🔴 2026-09-27（W3 缺陷 E）三条纪律，旧实现三条都反着做：

        1. **目标显式**：只投 ``session_key`` 这一路会话。旧实现取 hub「最近一个」
           引擎（``resolve_engine_for_manual_send``）再 ``_send_to_all`` 广播 ——
           A 的自测消息打给所有绑定用户。
        2. **复用真实投递**：``_deliver`` 的返回值就是 ``delivered``；静默时段在
           生成**之前**拒绝（旧实现照样烧一次 LLM，再 ``create_task`` 即报
           delivered=True，通道拒收/无归属连接也一起算成功）。
        3. **不预记账**：``sent_history`` 只在受理后写。

        2026-11-12 B3：生成改 ``commit=False``（不预扣配额/冷却/连击），投递
        受理后由 ``commit_sent(result)`` 一次性记账；失败/未受理的 result 直接
        丢弃（不再用 finally 归还日配额——生成本就没扣）。
        """
        key = str(session_key or "").strip()
        if not key:
            return {"status": "rejected", "delivered": False, "reason": "no_target"}
        hub = self.ase
        getter = getattr(hub, "get", None)
        if not callable(getter):
            logger.error("手动发送跳过：ASE 注入非 hub（%s）", type(hub).__name__)
            return {"status": "rejected", "delivered": False, "reason": "no_engine"}
        # 2026-11-12 B2：生成前先按「用户 × 角色」生效窗口判静默；旧实现只看
        # 全局 _is_quiet_hours()，用户把窗口调窄后自测仍会被全局挡回。
        _quiet_window = self._quiet_hours_for_session(
            key, self._resolve_character_id(key),
        )
        if self._quiet_hours_contains(_quiet_window):
            logger.warning(
                "免打扰时段(%s-%s)：手动发送未生成未投递 session=%s",
                _quiet_window[0], _quiet_window[1], key,
            )
            return {
                "status": "rejected", "delivered": False, "reason": "quiet_hours",
                "session_key": key,
            }

        eng = getter(key)
        # 2026-11-12 B3：生成 commit=False 不扣配额；这里记下基线，
        # 投递成功后 commit_sent +1，再按手动自测的既有语义只回滚配额。
        quota_before = int(getattr(eng, "_daily_message_count", 0) or 0)
        if message_type:
            from proactive.ase_engine import ProactiveType

            try:
                chosen = ProactiveType(str(message_type))
            except ValueError:
                return {
                    "status": "rejected", "delivered": False,
                    "reason": f"unknown_message_type:{message_type}",
                    "session_key": key,
                }
            result = eng._generate_and_return(chosen, commit=False)
        else:
            eng._update_urgency(eng._hours_since_last_chat())
            # 2026-11-12 B3 终审修复：场景触发器必须 commit=False——否则在
            # 决定是否投递之前就置位当日场景标记，失败/静默时当天问候永久缺失。
            scene = eng._check_scene_triggers(commit=False)
            if scene and float(getattr(eng.urgency, "total", 0.0)) >= 2.0:
                result = eng._record_and_return(scene, commit=False)
            else:
                result = eng._generate_and_return(
                    eng._select_type_by_urgency(), commit=False,
                )
        if not result:
            logger.warning("手动发送生成失败 session=%s", key)
            return {"status": "failed", "delivered": False, "reason": "generation_failed",
                    "session_key": key}

        message = str(result.get("message") or "")
        _manual_char_id = self._resolve_character_id(key)
        # 2026-11-12 B2：生成期间角色可能切换，发送前按当前角色重算窗口，
        # 与 _deliver 的角色一致性校验同源。
        _quiet_window = self._quiet_hours_for_session(key, _manual_char_id)
        delivered = bool(
            self._deliver(
                message, session_key=key, character_id=_manual_char_id,
                channel="manual", quiet_hours=_quiet_window,
            )
        )
        public = {k: v for k, v in result.items() if not str(k).startswith("_")}
        if not delivered:
            logger.warning("手动发送未获投递受理 session=%s", key)
            return {"status": "not_delivered", "delivered": False,
                    "reason": "deliver_rejected", "session_key": key, **public}
        # 影子账本（B-1，2026-11-11）：投递受理之后才记，主动线无入站 id
        # → turn_id 恒空，回放只能按 session_key。零行为：异常只 debug。
        try:
            import hashlib as _ac_hashlib

            from agent_core import events as _ac_events

            # 确定性去重键（B-2，2026-11-11）：本函数没有 command_id 形参
            # （跨 worker 命令 id 在 `_drain_control_commands` 帧里，不传进来），
            # 按契约回落「正文 sha256 前 16 位」——同一正文重复自测不产生第二行。
            _ac_manual_dedup = (
                f"proactive_manual:{key}:"
                f"{_ac_hashlib.sha256(str(message or '').encode('utf-8')).hexdigest()[:16]}"
            )
            _ac_events.record_event(
                "agent_msg",
                session_key=key,
                character_id=str(_manual_char_id or ""),
                source="scheduler/manual",
                dedupe_key=_ac_manual_dedup,
                payload={
                    "phase": "proactive_delivered",
                    "channel": "manual",
                    "voice": False,
                    "text_len": len(message),
                    "character_id": str(_manual_char_id or ""),
                    "turn_id": "",
                },
            )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子写绝不改真实行为
            logger.debug("[agent_core][step=hook_manual_send_skipped] %s", _agent_exc)
        # 2026-11-12 B3：生成不再记账；受理后提交一次（commit_sent 自带
        # `_committed` 幂等，同一 result 重复提交只生效一次）。
        eng.commit_sent(result)
        # 2026-11-12 B3 复核修复：commit_sent 现在会 +1 配额，但手动自测
        # 仍保持「归还日配额」的既有产品语义（冷却/连击保留，只回滚配额）。
        if int(getattr(eng, "_daily_message_count", quota_before)) != quota_before:
            logger.info(
                "手动发送归还当日配额：%d -> %d",
                getattr(eng, "_daily_message_count", 0), quota_before,
            )
            eng._daily_message_count = quota_before
        # 受理之后才记账（旧实现发送前就写 sent_history）
        recorder = getattr(eng, "record_sent_entry", None)
        if callable(recorder):
            recorder(result)
        logger.info("手动发送已定向投递 session=%s [%s]", key, public.get("type"))
        return {"status": "sent", "delivered": True, "session_key": key, **public}

    def _drain_control_commands(self) -> None:
        """消费跨 worker 转投的控制命令（APScheduler 任务，只在 master 跑）。

        API worker 里没有调度器（``run_api._ensure_scheduler_singleton`` 把非
        master 的 components['scheduler'] 置 None），手动发送只能落持久命令，
        由 master 执行并回写**真实回执**；``CLAIM_TTL`` 过期自动重投。

        ⚠️ B-4 盘点（2026-11-12）：手动命令线**存在 LLM 生成**——本方法调
        :meth:`manual_send_now`（见上），后者经 ``ase_engine._generate_and_return``
        在 ``_generation_mode=='llm'`` 时走 ``_message_generator.generate(use_llm=True)``。
        因此它**不是**「无发声语义可收编」；本批只做提醒/日期两线的人设统一，
        手动线留待 Speaker 统一出口批次收编（避免在没有 Speaker 的情况下再造
        一个半套 prompt 入口）。
        """
        rp = self._plane()
        if rp is None:
            return
        try:
            while True:
                row = rp.claim_next_control("proactive_manual")
                if not row:
                    break
                cid = int(row.get("id") or 0)
                sk = str(row.get("session_key") or "")
                # 2026-11-21：只在真的领到命令时记一条 DEBUG；空轮询不落日志
                # （APScheduler 自身的 Running job INFO 已由 logging_setup 压掉）。
                logger.debug(
                    "[scheduler][step=control_command] claimed id=%s session=%s",
                    cid,
                    sk,
                )
                try:
                    payload = json.loads(str(row.get("payload") or "{}"))
                except Exception:  # noqa: BLE001
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                result = self.manual_send_now(sk, message_type=payload.get("message_type"))
                rp.complete_control(
                    cid,
                    ok=bool(result.get("delivered")),
                    result=json.dumps(result, ensure_ascii=False),
                    reason=str(result.get("reason") or ""),
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("控制命令消费异常（下轮重试）: %s", e)

    def _refresh_binding_truth(self) -> None:
        """把角色绑定缓存回灌到 SQLite 真源（块4，缺陷 D）。

        本进程是调度器 master，而「切角色 / 新绑定」的写路径落在
        处理该 HTTP 请求的那个 worker（只热更本进程缓存 + DB）。不回灌则
        master 永远按启动快照解析角色：主动消息、祝福、提醒文案都按旧角色口吻
        开口。UserManager 内部按 30s 节流，非 SQLite 部署自行跳过。
        """
        try:
            from api.deps import deps as _deps

            gf = getattr(_deps, "gf", None)
            fn = getattr(gf, "refresh_bindings_from_db", None)
            if callable(fn):
                fn()
        except Exception as e:  # noqa: BLE001
            logger.debug("绑定真源回灌跳过: %s", e)

    def _run_reminder_check(self) -> None:
        """提醒到期任务的外壳：先回灌跨 worker 真源，再执行注入的 task。

        提醒文案里的角色名按会话解析（`utils/character_resolver`），缓存陈旧
        就会用旧角色名提醒。task 本身仍由 api 装配层注入，此处只加前置步。
        """
        self._refresh_binding_truth()
        task = self._reminder_task
        if task is not None:
            task()

    def _save_config_file(self) -> None:
        self.write_config_file(
            quiet_hours=self._quiet_hours,
            vault_enabled=self._vault_enabled,
            vault_interval=self._vault_interval_min,
        )

    def reload_config(self) -> None:
        """master worker 周期性从文件重载（其他 worker 的写 ≤5 分钟内生效）。"""
        before = (self._quiet_hours, self._vault_enabled, self._vault_interval_min,
                  self._paused)
        self._load_config_file()
        after = (self._quiet_hours, self._vault_enabled, self._vault_interval_min,
                 self._paused)
        if before != after:
            self._sync_vault_job()
            logger.info(
                "调度器配置已重载: quiet=%s vault=%s paused=%s",
                self._quiet_hours, self.get_vault_config(), self._paused,
            )

    def _sync_vault_job(self) -> None:
        """按当前开关状态增删 APScheduler 任务（幂等）。"""
        if not (self._scheduler and self._scheduler.running):
            return
        job_id = "vault_collect"
        if not self._vault_enabled:
            if self._scheduler.get_job(job_id):
                self._scheduler.remove_job(job_id)
            return
        self._scheduler.add_job(
            self._safe_job_wrapper(self._run_vault_collect, "vault_collect"),
            IntervalTrigger(minutes=self._vault_interval_min),
            id=job_id,
            name="知识库定期采集",
            replace_existing=True,
            misfire_grace_time=300,
            coalesce=True,
        )

    def _run_vault_collect(self) -> None:
        """对 shisi 角色库全部角色做知识提取+索引（VaultCollector.collect_card）。"""
        if not self._vault_enabled:
            return
        try:
            from api.deps import deps as _deps
            from shisi.vault import VaultCollector

            cm = getattr(getattr(_deps, "shisi_reg", None), "character_manager", None)
            if cm is None:
                return
            collector = VaultCollector()
            count = 0
            for state in cm.list_characters():
                try:
                    card = cm.load_character(state.character_id)
                except Exception:  # noqa: BLE001
                    card = None
                if card is None:
                    continue
                collector.collect_card(state.character_id, card)
                count += 1
            if count:
                logger.info("知识库定期采集完成: %d 个角色已重建索引", count)
        except Exception as e:  # noqa: BLE001
            logger.warning("知识库定期采集失败: %s", e)

    def _run_hot_topics_collect(self) -> None:
        """热点知识采集（同步、自限速、吞异常返回 dict，永不抛出）。

        开关/间隔真源在 config/hot_topics.yaml，本方法只负责按拍触发
        （原接线契约文档已随 2026-09-29 文档清理批删除，契约已落地为本注册）。
        """
        from shisi.knowledge.hot_topics import collect_if_due

        stats = collect_if_due()
        if stats.get("skipped"):
            logger.debug("热点采集跳过: %s", stats["skipped"])
        elif stats.get("ok"):
            logger.info(
                "热点采集完成: 新增 %s 条，池 %s 条",
                stats.get("added"), stats.get("pool_size"),
            )
        else:
            logger.warning("热点采集未成功: %s", str(stats)[:200])

    def _is_quiet_hours(self) -> bool:
        """检查是否在免打扰时段。

        必须与 ASEEngine._in_quiet_hours 使用同一时钟源 _local_now()。
        系统时区非北京时间时（CI/容器 UTC），datetime.now().hour 会与引擎
        相差 8 小时，导致调度器静默短路失效、引擎却在算静默——配额记账
        与投递判定分裂（v1.13 生产事故的 CI 侧再现）。
        """
        return self._quiet_hours_contains(self._quiet_hours)

    def _quiet_hours_for(self, user_cfg: Any) -> tuple[int, int]:
        """该会话生效的静默时段：per-user 覆盖了哪一端就用哪一端，其余用全局。

        2026-10-30 D20：全局时段仍在 ``self._quiet_hours``（由
        ``scheduler_config.json`` 的 ``quiet_hours`` 块热载，admin 端点写它）——
        这里只叠该用户真正覆盖的那一端，**不做整对覆盖**：用户只改「开始」
        或只改「结束」时，另一端的既有全局值按直觉保留，而不是回落到 23/7。
        未覆盖任何一端 → 原样返回全局（零行为变更）。
        """
        # getattr 兜底：既有测试有以 `__new__` 构造的 scheduler 替身（不跑
        # `__init__`），没有 `_quiet_hours`；未覆盖时本函数不参与判据，
        # 兜底值只为不炸调用方。
        start, end = getattr(self, "_quiet_hours", None) or (23, 7)
        if not getattr(user_cfg, "overridden_keys", frozenset()):
            return start, end
        overridden = user_cfg.overridden_keys
        if "quiet_hours_start" in overridden:
            start = int(user_cfg.get("quiet_hours_start", start))
        if "quiet_hours_end" in overridden:
            end = int(user_cfg.get("quiet_hours_end", end))
        return start, end

    @staticmethod
    def _quiet_hours_contains(window: tuple[int, int]) -> bool:
        """``window`` 是否覆盖当前本地小时（跨零点用 start>end 区分）。

        2026-11-12 复核修复：``start == end`` 视为「关闭静默」而非全天静默
        —— 与 ``ASEEngine._in_quiet_hours`` 同语义；旧实现走 else 分支
        ``hour >= start or hour < end`` 恒 True，会把手动/日期线永久拒发。
        """
        local_hour = _local_now().hour
        start, end = window
        if start == end:
            return False
        if start < end:
            return start <= local_hour < end
        return local_hour >= start or local_hour < end

    def _is_quiet_hours_for(self, user_cfg: Any) -> bool:
        """静默判据（per-user 覆盖优先，未覆盖的一端用全局时段）。

        未覆盖任何静默键时**原样调用** ``self._is_quiet_hours()``：既有调用点/
        测试替身对它的 stub 必须继续生效（零行为变更）；只有真的覆盖了静默
        时段才走 per-user 计算。
        """
        if not (getattr(user_cfg, "overridden_keys", frozenset())
                & set(proactive_config_mod.QUIET_KEYS)):
            return self._is_quiet_hours()
        return self._quiet_hours_contains(self._quiet_hours_for(user_cfg))

    def _quiet_hours_for_session(
        self, session_key: str, character_id: str = "",
    ) -> tuple[int, int]:
        """该会话生效的静默窗口（「用户 × 角色」快照 → 全局默认）。

        2026-11-12 B2：日期/手动线此前只看全局 ``_is_quiet_hours()``，与决策线
        的 per-user 窗口分裂。这里复用唯一真源 ``proactive_config.effective``；
        配置读取失败回落全局窗口，绝不因设置脏读炸掉投递链。
        """
        try:
            cfg = proactive_config_mod.effective(
                str(session_key or ""), character_id=str(character_id or ""),
            )
            return self._quiet_hours_for(cfg)
        except Exception as e:  # noqa: BLE001
            logger.debug(
                "会话静默窗口读取失败，回落全局 session=%s: %s", session_key, e,
            )
            return getattr(self, "_quiet_hours", None) or (23, 7)

    # 仅写日志、不构成真实送达的通道（开发期观察用）。
    # 它们【不得】计入送达：否则真实通道（微信）失败时会被兜底掩盖成「成功」，
    # 上层据此提交配额。生产实证 2026-09-19：微信接口连续多日返回
    # {"ret": -2, "errmsg": "prepare failed"}（会话窗口失效），日志却始终显示
    # 「主动消息已投递: wechat」—— 因为 console 与旧 send_message_func 都是
    # `logger.info` 包装，必然「成功」。
    _LOG_ONLY_CHANNELS = frozenset({"console"})
    # 真实投递通道（按优先级）
    _REAL_CHANNELS = ("wechat", "websocket")

    async def _send_to_all(
        self, message: str, quiet_hours: tuple[int, int] | None = None,
    ) -> bool:
        """
        向所有已注册通道发送消息
        优先级: wechat > websocket（console 仅留痕）

        ``quiet_hours`` 非空 → 用该窗口判免打扰（per-user 会话），否则用全局
        ``self._quiet_hours``（广播/手动线，零行为变更）。

        Returns:
            **是否真实送达** —— 任一真实通道成功即为 True。
            仅写日志的兜底通道（console / 旧 `send_message_func`）照常留痕，
            但**不影响返回值**，因此不会导致「没送达却扣配额」。

        2026-09-19：免打扰分支改为**明确说明未投递**。旧日志写「跳过非紧急消息」
        但代码里并不存在紧急消息旁路，措辞掩盖了「消息被丢弃」的事实 ——
        配合「生成时即扣配额」，静默时段静默烧光全天配额而无人察觉。
        """
        if quiet_hours is None:
            # 无 per-user 窗口 → 完全走既有全局闸：既有替身只实现
            # `_is_quiet_hours`（没有 `_quiet_hours` 字段），且 monkeypatch
            # `_is_quiet_hours=False` 的用例必须继续生效（零行为变更）。
            blocked = self._is_quiet_hours()
            window = getattr(self, "_quiet_hours", None) or (23, 7)
        else:
            blocked = self._quiet_hours_contains(quiet_hours)
            window = quiet_hours
        if blocked:
            logger.warning(
                "免打扰时段(%s-%s)：消息未投递（无紧急旁路），内容不计数不扣配额",
                window[0], window[1],
            )
            return False

        sent = False
        for name in self._REAL_CHANNELS:
            sender = self._channel_instances.get(name)
            if sender is None:
                # 「通道未就绪」必须可见：旧实现静默 continue，导致
                # 「为什么微信一条都没发」在生产日志里完全无线索
                # （2026-09-19 实测：master 的 wechat 通道为 None，静默跳过后
                #   websocket 零客户端也"成功"，消息从未到达用户）。
                logger.warning("主动消息通道 %s 未就绪（instance=None），跳过", name)
                continue
            try:
                if asyncio.iscoroutinefunction(sender):
                    await sender(message)
                else:
                    sender(message)
                logger.info("主动消息已送达: %s", name)
                sent = True
                break  # 高优先级成功就不再尝试低优先级
            except Exception as e:
                logger.warning("通道投递失败: %s - %s", name, e)
                # 标记失效；通道健康检查（每 60s）会从 factory 重建
                self._channel_instances[name] = None

        # 仅日志通道：留痕，但**不计入送达**
        for name in sorted(self._LOG_ONLY_CHANNELS):
            sender = self._channel_instances.get(name)
            if sender is None:
                continue
            with contextlib.suppress(Exception):
                if asyncio.iscoroutinefunction(sender):
                    await sender(message)
                else:
                    sender(message)

        # 旧 send_message_func 兜底：生产装配里它是 logger.info 包装，同属「仅留痕」
        if not sent and self._send:
            with contextlib.suppress(Exception):
                self._send(message)

        if not sent:
            logger.warning(
                "主动消息未送达任何真实通道（仅留痕），不消耗配额: %.40s", message
            )
        return sent

    def _collect_ase_user_keys(self) -> list[str]:
        """收集需要 tick 的 user_key（完整会话键 / 用户实例键）。"""
        keys: list[str] = []
        seen: set[str] = set()

        def _add(k: str) -> None:
            k = str(k or "").strip()
            if k and k not in seen:
                seen.add(k)
                keys.append(k)

        def _add_index_key(k: str) -> None:
            """历史索引键先过资格门（2026-11-21 主动线治理批）。

            只对 `known_user_keys` / `load_user_key_index` 这两类**可能含
            死会话**的来源设闸；活绑定与连接器注册表来源不设闸（它们本来
            就要求账号可登录/通道在线）。异常一律 fail-open，资格门故障
            不能把主动线整体打哑。
            """
            raw = str(k or "").strip()
            if not raw:
                return
            if not _target_eligibility_enabled():
                _add(raw)
                return
            reason = ""
            try:
                from proactive import target_eligibility

                reason = target_eligibility.skip_reason(raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("资格门异常（fail-open）key=%s: %s", raw, exc)
                reason = ""
            if not reason:
                _add(raw)
                return
            try:
                emit = getattr(self, "_emit_skip_event_daily", None)
                if callable(emit):
                    emit(raw, reason)
            except Exception as exc:  # noqa: BLE001
                logger.debug("资格门 skip 落账失败（忽略）key=%s: %s", raw, exc)

        try:
            from proactive.ase_hub import ASEHub, load_user_key_index

            if isinstance(self.ase, ASEHub):
                for k in self.ase.known_user_keys():
                    _add_index_key(k)
                for k in load_user_key_index():
                    _add_index_key(k)
        except Exception:  # noqa: BLE001
            pass

        try:
            from api.deps import deps as _deps

            gf = getattr(_deps, "gf", None)
            if gf is not None and hasattr(gf, "get_all_users"):
                # P0-4-3：禁止裸 user_id 当会话键——裸键引擎无对话数据、紧迫度恒顶格，
                # 投递解析不出目标会演变成跨用户广播。只为有绑定 peer 的用户生成完整键。
                bound: list[str] = []
                if hasattr(gf, "get_bound_wxids"):
                    try:
                        bound = list(gf.get_bound_wxids() or [])
                    except Exception:  # noqa: BLE001
                        bound = []
                for u in gf.get_all_users() or []:
                    uid = str(u.get("user_id") or "")
                    if not uid:
                        continue
                    for key in bound:
                        # 2026-09-22 收口：拆 owner 走唯一 owner（禁手写 split）
                        left, right = session_key_mod.split_owner(key)
                        if left and left == uid and right:
                            _add(f"{uid}:{right}")
        except Exception:  # noqa: BLE001
            pass

        try:
            from wechat_direct.connector_registry import get_registry

            registry = get_registry()
            from api.deps import deps as _deps

            user_mgr = getattr(_deps, "gf", None)
            bound = list(user_mgr.get_bound_wxids()) if user_mgr and hasattr(user_mgr, "get_bound_wxids") else []
            for owner_id, _slot, conn in registry.all():
                if not getattr(conn, "token", ""):
                    continue
                peers: list[str] = []
                for key in bound:
                    # 2026-09-22 收口：拆 owner 走唯一 owner（禁手写 split）
                    left, right = session_key_mod.split_owner(key)
                    if left and left == str(owner_id) and right:
                        peers.append(right)
                    # 裸 wxid 不归属具体 owner，不注入任何通道（隔离）
                for peer in peers:
                    _add(f"{owner_id}:{peer}")
        except Exception:  # noqa: BLE001
            pass

        return keys

    def _proactive_tick_window(self) -> tuple[int, int] | None:
        """解析主动 tick 收敛窗口；未配置或非法 → None（零行为变更）。

        生产建议值 `PROACTIVE_TICK_WINDOW=09:00-22:00`。支持 `9-22` /
        `09:00-22:00` 两种写法；允许跨午夜（start > end）。
        """
        raw = str(os.environ.get("PROACTIVE_TICK_WINDOW", "") or "").strip()
        if not raw:
            return None
        try:
            start_s, end_s = raw.split("-", 1)
            start = int(start_s.strip().split(":", 1)[0])
            end = int(end_s.strip().split(":", 1)[0])
        except (ValueError, AttributeError):
            logger.warning("PROACTIVE_TICK_WINDOW 非法（%r），按未配置处理", raw)
            return None
        if not (0 <= start <= 23 and 0 <= end <= 24):
            logger.warning("PROACTIVE_TICK_WINDOW 越界（%r），按未配置处理", raw)
            return None
        return start, end

    @staticmethod
    def _in_proactive_tick_window(window: tuple[int, int], hour: int | None = None) -> bool:
        start, end = int(window[0]), int(window[1])
        h = _local_now().hour if hour is None else int(hour)
        if start == end:
            return False
        if start < end:
            return start <= h < end
        # 跨午夜：22-6 表示 22,23,0..5
        return h >= start or h < end

    def _check_ase(self) -> None:
        """ASE 主动消息检查（APScheduler同步任务）

        2026-09-21 P1：ASEHub 按 user_key 分引擎 tick，消息**定向投递**到
        该会话，不再一条内容广播给所有人。
        """
        # 块4（缺陷 D）：本进程是 master，绑定/换卡写在别的 worker —— 先回灌真源
        self._refresh_binding_truth()
        if not self.ase:
            logger.warning("ASE 引擎未注入（components['ase'] 为空），主动消息检查跳过")
            return

        self.reload_config()

        # 2026-12-11：夜间 tick 收敛。默认关闭（空 env = 零行为变更，既有
        # 测试/部署不受影响）；生产显式设 `PROACTIVE_TICK_WINDOW=09:00-22:00`。
        # 静默时段只挡「发」，本闸连「每 5 分钟一次决策调用」一起挡掉。
        window = self._proactive_tick_window()
        if window is not None and not self._in_proactive_tick_window(window):
            logger.debug(
                "proactive tick 在收敛窗口外，跳过 hour=%s window=%s",
                _local_now().hour, window,
            )
            return

        try:
            from proactive.ase_hub import ASEHub

            if not isinstance(self.ase, ASEHub):
                # 6b 项7：旧 `_check_ase_global` 兼容路径已删——生产唯一装配是
                # ASEHub（_init_mixin 注入）；非 hub 注入只可能是错误装配。
                logger.error(
                    "ASE 注入非 ASEHub（%s），主动消息跳过——装配缺陷，不静默走旧路径",
                    type(self.ase).__name__,
                )
                return
            self._check_ase_per_user()
        except Exception as e:  # noqa: BLE001
            logger.error("ASE check failed: %s", e)

    def _ledger_scope(self):
        """A2：返回账本锁的 with 作用域（`__new__` stub 缺锁属性时退化 nullcontext）。

        用法：``with self._ledger_scope(): self._xxx[k] = v``；写完在**锁外**
        再 `_persist_throttle_ledger()`（锁内禁 update_json，锁序纪律见
        `__init__` 的 `_ledger_lock` 注）。nullcontext 回退与
        `_record_model_degraded` 的 getattr 防御同理：既有测试以 `__new__`
        构造 stub 只补部分属性，真实实例 `__init__` 必有锁。
        """
        lock = getattr(self, "_ledger_lock", None)
        return lock if lock is not None else contextlib.nullcontext()

    def _tick_concurrency(self) -> int:
        """A1：每拍 LLM 决策的有界并发宽度。

        env ``PROACTIVE_TICK_CONCURRENCY``（默认 4，≤1 钳到 1，非法值回落
        默认）。=1 时 `_check_ase_per_user` 走原串行内联路径（行为逐字等于
        旧实现），是事故一行回滚开关。
        """
        raw = str(os.environ.get("PROACTIVE_TICK_CONCURRENCY", "") or "").strip()
        try:
            width = int(raw)
        except ValueError:
            width = _TICK_CONCURRENCY_DEFAULT
        return max(1, width)

    def _trim_judge_stash(self) -> None:
        """A4 ④：judge stash 超 `_JUDGE_STASH_CAP` 弹最旧键（dict 保插入序）。

        正常消费路径是 `_deliver` 投递时 pop（pop-at-deliver，在飞 ≤ tick
        workers）；投递被闸拦住的 stash 会残留——无界增长治理。调用方须已
        持 `_ledger_scope()`（本方法自身不取锁，供锁内复用）。
        """
        for name in ("_judge_recent", "_judge_topic"):
            stash = getattr(self, name, None)
            if isinstance(stash, dict):
                while len(stash) > _JUDGE_STASH_CAP:
                    stash.pop(next(iter(stash)))

    def _evict_stale_ledger_entries(self) -> None:
        """A4：每拍 tick 前清理「闸位比较必忽略」的账本条目（单线程、fan-out 前）。

        只删语义等价条目，行为零变化：day dict 删 value≠今天（闸位只判
        ``== today``）；next_ok 删超 7 天 TTL（thread_plan 本身 7 天 TTL 自愈）；
        fail_counts 仅按 sidecar 盖章成对驱逐（本体不驱逐，P1-22 契约）。
        🔴 审阅 Q1：本方法异常必须自降级为 debug——驱逐是优化，绝不许经
        `_check_ase` 的 "ASE check failed" 把整拍**所有用户**炸掉（今天不
        存在的故障模式）。开关 ``SCHEDULER_LEDGER_EVICT=0`` 一行回滚。
        """
        try:
            if str(os.environ.get("SCHEDULER_LEDGER_EVICT", "1") or "").strip().lower() in (
                _LEDGER_EVICT_DISABLED
            ):
                return
            import time as _time

            today = _local_now().date().isoformat()
            removed = 0
            with self._ledger_scope():
                # ① 五个 day dict：删 value≠今天（键含 "user|reason" 复合键）
                for name in (
                    "_disabled_event_day",
                    "_quiet_event_day",
                    "_wait_window_event_day",
                    "_model_degraded_event_day",
                    "_gate_skip_event_day",
                ):
                    day_map = getattr(self, name, None)
                    if isinstance(day_map, dict):
                        stale = [k for k, v in day_map.items() if str(v or "") != today]
                        for k in stale:
                            day_map.pop(k, None)
                            removed += 1
                # ② next_ok：7 天 TTL（ts 非有限数一并清——load 侧已钳，
                # 此处对运行期脏值兜底）
                cutoff = _time.time() - _LEDGER_TTL_SECONDS
                next_ok = getattr(self, "_llm_proactive_next_ok", None)
                if isinstance(next_ok, dict):
                    stale = [
                        k for k, ts in next_ok.items()
                        if not isinstance(ts, (int, float)) or float(ts) <= cutoff
                    ]
                    for k in stale:
                        next_ok.pop(k, None)
                        removed += 1
                # ③ fail_counts + 盖章 sidecar 成对驱逐（缺章永不驱逐）
                counts = getattr(self, "_deliver_fail_counts", None)
                seen = getattr(self, "_deliver_fail_seen", None)
                if isinstance(counts, dict) and isinstance(seen, dict):
                    stale_seen = [
                        k for k, ts in seen.items()
                        if isinstance(ts, (int, float)) and float(ts) <= cutoff
                    ]
                    for k in stale_seen:
                        seen.pop(k, None)
                        if counts.pop(k, None) is not None:
                            removed += 1
                # ④ judge stash 裁剪到上限（弹最旧）
                self._trim_judge_stash()
                # ⑤ 投递熔断条目：半开时刻早已过期的历史键（>7 天）驱逐；
                # 未过期条目必须保留（跨重启熔断语义），到期条目由
                # `_deliver_circuit_active` 在下一拍原子领取探测权。
                circuit = getattr(self, "_deliver_circuit_open", None)
                if isinstance(circuit, dict):
                    stale_circuit = [
                        k for k, ts in circuit.items()
                        if not isinstance(ts, (int, float)) or float(ts) <= cutoff
                    ]
                    for k in stale_circuit:
                        circuit.pop(k, None)
                        removed += 1
            if removed:
                # 锁外落盘（persist 自身再取锁做快照——锁序纪律）
                self._persist_throttle_ledger()
        except Exception as e:  # noqa: BLE001
            logger.debug("账本驱逐失败（跳过本拍，不影响 tick）: %s", e)

    def _check_ase_per_user(self) -> None:
        """P1：主动消息由 **LLM 判断**是否开口、说什么（用户裁决：无策略闸）。

        系统仅保证投递正确性：LLM=false 不发；**投递成功才记账**。
        urgency 仅作上下文信号，不作为发送硬闸。

        A1（2026-11-10 N 规模批）：多用户时按 `_tick_concurrency()` 有界并发
        fan-out（tick 总时长 N×最慢 → ceil(N/w)×最慢）；单用户或 workers=1
        走原串行内联路径（代码字面不变，N=1 零变化）。
        """
        from proactive.ase_hub import ASEHub

        hub: ASEHub = self.ase  # type: ignore[assignment]
        user_keys = self._collect_ase_user_keys()
        if not user_keys:
            logger.info("ASE tick: 无用户目标，跳过（hub_known=%s）", hub.known_user_keys())
            return
        logger.info("proactive LLM tick per-user: targets=%d %s", len(user_keys), user_keys[:8])
        # A4：账本驱逐在 fan-out 前、单线程执行（自身已 try/except 降级 debug）
        self._evict_stale_ledger_entries()
        # 承诺账本维护（B-2，2026-11-11）：过期 open 承诺**每 tick 全库收敛一次**。
        # 🔴 必须放在 per-user 循环/fan-out **之前**：放进循环会退化成 O(N) 全库扫
        # （N 规模治理纪律）。账本关着时 `expire_commitments` 首行短路 = 零 IO；
        # 任何异常 fail-open + WARNING，绝不穿出 tick。
        try:
            from agent_core import commitments as _ac_commitments

            _ac_expired = _ac_commitments.expire_commitments(limit=500)
            if _ac_expired:
                logger.info("[agent_core][step=commitments_expired] rows=%d", _ac_expired)
        except Exception as _ac_expire_exc:  # noqa: BLE001 —— 维护失败不阻塞主动线
            logger.warning("[agent_core][step=commitment_expire_skipped] %s", _ac_expire_exc)
        # 引擎级全局值每拍只算一次（读 yaml + scheduler_config.json）：4 worker 下
        # admin 保存只落到一个 worker 的引擎/`_replay`，其余 worker 靠本函数把
        # **持久化全局值**对齐到自己的引擎（2026-10-30 二轮复核 medium）。
        engine_globals = self._global_engine_values(hub)
        workers = self._tick_concurrency()
        if workers <= 1 or len(user_keys) == 1:
            # N=1 / 单 worker 回滚路径：原串行内联代码（字面不变，同线程执行；
            # R4/R5 钉线程同一性与峰值=1）
            for user_key in user_keys:
                try:
                    self._llm_proactive_one_user(hub, user_key, engine_globals=engine_globals)
                except Exception as e:  # noqa: BLE001
                    logger.warning("proactive LLM tick failed user=%s: %s", user_key, e)
            return
        # A1 有界并发 fan-out：with 包裹 = try/finally shutdown(wait=True)
        # （审阅 A1 生命周期要求：禁裸建不关，防 idle worker 随 tick 数累积；
        # 收 result 循环结束时任务已全完成，shutdown 立即返回，无线程泄漏）。
        # 每次 submit 各自 copy_context() 传播上下文（对齐 memory_pipeline.py:679
        # 先例；共享同一 Context 并发 run 会抛 "already entered"，故逐 submit
        # 拷贝）。按提交顺序收结果，单用户异常隔离 + 日志与串行逐字同型。
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="ase-tick",
        ) as pool:
            futures = [
                pool.submit(
                    contextvars.copy_context().run,
                    self._llm_proactive_one_user, hub, key,
                    engine_globals=engine_globals,
                )
                for key in user_keys
            ]
            for key, fut in zip(user_keys, futures, strict=True):
                try:
                    fut.result()
                except Exception as e:  # noqa: BLE001
                    logger.warning("proactive LLM tick failed user=%s: %s", key, e)

    def _vital_tick_for_user(self, user_key: str, character_id: str = "") -> None:
        """D12-L：把生理读数接进既有 per-user 拍（不新建第二条调度器）。

        有事件才有状态：`VitalSignsEngine.tick` 在无状态时返回基准且**不落库**，
        于是读侧继续按「示意值，非真实生理信号」自证，而不是把没演算过的
        基准当事实写进表。异常一律吞成 debug —— 生理读数断了不能拖垮主动消息链。
        """
        try:
            from shisi.vital_signs.vital_engine import get_vital_engine, vital_state_key

            key = vital_state_key(str(user_key or ""), str(character_id or ""))
            if not key:
                return
            get_vital_engine().tick(key)
        except Exception as e:  # noqa: BLE001
            logger.debug("生理读数同拍 tick 失败 user=%s: %s", user_key, e)

    def _proactive_sent_today(self, eng: Any, now: Any) -> bool:
        """该用户引擎状态里，今天（本地日）是否已成功主动发过消息。

        读 ``eng._last_delivery_time``（UTC aware，仅 ``commit_sent`` 投递成功
        才推进；``_last_proactive_time`` 会被 on_chat 拨到用户说话时刻，不能
        兼任「今天是否已投递」判据）；无引擎/无记录 → False（宁可不触发下限，
        也不误判已发）。
        """
        if eng is None:
            return False
        try:
            last_sent = getattr(eng, "_last_delivery_time", None)
            if last_sent is None:
                return False
            from datetime import timedelta as _td
            from datetime import timezone

            beijing = timezone(_td(hours=8))
            sent_local = last_sent.astimezone(beijing).date()
            now_local = now.astimezone(beijing).date() if now.tzinfo else now.date()
            return sent_local == now_local
        except Exception:  # noqa: BLE001
            return False

    def _global_engine_values(self, hub: Any) -> dict[str, Any]:
        """四个引擎级键的全局真值：持久文件 > 本进程 hub 记账 > 部署默认。

        ⚠️ 不用 ``hub.get_runtime_config()``：它取「第一个已加载引擎」的真值
        （``ase_hub.py:243-250``），一旦某用户有 per-user 覆盖，全局读数就被
        该用户污染。``_replay["runtime_config"]`` 是**本进程**的 admin 记账，
        但 4 worker 下只有接到那次 POST 的 worker 有它，且可能是**旧值** ——
        故 ``proactive_config.global_engine_values`` 让持久文件
        （``scheduler_config.json`` 的 ``proactive_runtime``）逐键压过 replay
        （2026-10-30 二轮复核：文件 6.25 + 旧 replay 5.5 必须读 6.25）。
        """
        replay = None
        try:
            replay = (getattr(hub, "_replay", None) or {}).get("runtime_config")
        except Exception as e:  # noqa: BLE001
            logger.debug("读取 hub 全局运行时记账失败（用部署默认）: %s", e)
        return proactive_config_mod.global_engine_values(replay)

    def _apply_user_engine_config(
        self, hub: Any, eng: Any, user_key: str, user_cfg: Any,
        engine_globals: dict[str, Any] | None = None,
    ) -> None:
        """把该用户**当前应有的**引擎级参数对齐到该用户自己的引擎上（2026-10-30 D20）。

        「应有的值」= 每个引擎键：角色快照里有就用快照值，否则用**全局值**
        （持久文件 > hub 记账 > 部署默认，见 :meth:`_global_engine_values`）。
        因此本方法同时承担三件事（2026-10-30 二轮复核补齐后两件）：

        1. **快照下发**：快照值直调 ``eng.apply_runtime_config(...)``；
        2. **跨 worker 全局对齐**：admin 保存只落到接到 POST 的那个 worker
           （``hub._replay`` + 本机引擎），其余 worker 的引擎仍是构造时的部署
           默认 —— 每拍按持久化全局值补齐，否则「API 报 6.25、实际按 2.0 调度」；
        3. **脏行自愈**：快照行被手改成非法值（或用户 DELETE 后重新物化出厂默认）
           时读侧回落全局，引擎里的旧个人值由这里的目标值比对自动还原。

        🔴 绝不经 ``ASEHub.apply_runtime_config``：那条路径会写
        ``_replay["runtime_config"]`` 并扇出到**全部**已加载引擎
        （``proactive/ase_hub.py:235-241``），既把 A 的个人设置泄漏给 B，
        又会被 ``_apply_replay`` 传染给随后新建的引擎 —— 与「用户主权」
        正好相反。此处只用 ``hub.get(user_key)`` 拿到的那一个引擎直调
        ``eng.apply_runtime_config(...)``（``ase_engine.py:1737``）。

        2026-11-08：旧的 per-user 覆盖层与**墓碑回滚**机制已退役（用户裁决
        「user_proactive_config per-user 层同样退役」）。快照语义下清除设置 =
        `DELETE /api/characters/{id}/my-settings`，下一次读取按当前出厂默认整份
        重新物化 → 本方法的目标值变回全局 → 值比较自动下发还原。无需墓碑行。

        幂等纪律：只在「目标值与引擎现值不一致」时下发。``apply_runtime_config``
        一旦收到频率三参之一就会**重建** ``FrequencyController``（``_daily_count``
        归零）——每 tick 无条件下发等于把该用户的日配额永远清零、主动消息
        无上限。值一致即跳过，因此稳态每用户零写入。

        频率三参必须**同批**下发：``apply_runtime_config`` 在只收到
        ``min_interval_minutes`` 时会把 ``max_daily`` 回落到默认 8（既有实现
        缺陷）。故此处用目标值/引擎现值补齐未覆盖的两个。

        Args:
            engine_globals: 本拍已算好的全局引擎值（``_check_ase_per_user``
                每拍算一次传下来）；``None`` → 自行读取（单用户路径快路径）。

        失败一律降级（WARNING 后返回，下一拍重试）。
        """
        if eng is None or not hasattr(eng, "apply_runtime_config"):
            return
        uk = str(user_key or "").strip()
        overridden = set(getattr(user_cfg, "overridden_keys", frozenset()))
        globals_ = engine_globals if engine_globals is not None else self._global_engine_values(hub)
        desired: dict[str, Any] = {
            key: (user_cfg.get(key) if key in overridden else globals_[key])
            for key in proactive_config_mod.ENGINE_KEYS
        }
        try:
            current = dict(eng.get_runtime_config() or {})
        except Exception as e:  # noqa: BLE001
            logger.debug("读取引擎运行时配置失败 user=%s: %s", uk, e)
            current = {}

        payload: dict[str, Any] = {}
        for key, want in desired.items():
            have = current.get(key)
            if key == "max_daily_messages" and current.get("frequency_mode") == "adaptive":
                # 2026-10-31 R1-2：adaptive 的 ``get_max_daily`` 是**今天实际值**，
                # 会随档位降到 low=3/minimal=1；拿它和 normal 上限比较永远不等
                # → 每拍重建适配器并刷 INFO。配置面比较必须用稳定的
                # ``max_daily_messages_configured``（normal/override 上限）。
                configured = current.get("max_daily_messages_configured")
                if isinstance(configured, (int, float)) and not isinstance(configured, bool):
                    have = configured
            if isinstance(have, (int, float)) and not isinstance(have, bool):
                if key == "threshold":
                    if abs(float(have) - float(want)) < 1e-9:
                        continue
                elif int(have) == int(want):
                    continue
            payload[key] = want
        if payload and set(payload) & proactive_config_mod.FREQUENCY_KEYS:
            for key in ("max_daily_messages", "min_interval_minutes", "cooldown_after_reply_minutes"):
                if key in payload:
                    continue
                want = desired.get(key, current.get(key))
                if isinstance(want, (int, float)) and not isinstance(want, bool):
                    payload[key] = int(want)
            missing = proactive_config_mod.FREQUENCY_KEYS - set(payload)
            if missing:
                logger.warning(
                    "proactive 角色级频率设置缺目标值，按引擎默认下发 user=%s missing=%s",
                    uk, sorted(missing),
                )
        try:
            if payload:
                eng.apply_runtime_config(**payload)
                logger.info("proactive 角色级 engine config applied user=%s %s", uk, payload)
        except Exception as e:  # noqa: BLE001
            logger.warning("proactive 角色级 engine config 下发失败 user=%s: %s", uk, e)

    def _llm_proactive_one_user(
        self, hub: Any, user_key: str,
        engine_globals: dict[str, Any] | None = None,
    ) -> None:
        from proactive.ase_engine import _local_now, sanitize_message
        from proactive.llm_proactive import (
            PROACTIVE_DEDUP_WINDOW,
            account_pacing_state,
            account_unanswered_streak,
            build_proactive_context,
            clamp_wait_minutes,
            decide_proactive,
            is_duplicate_proactive,
            load_proactive_knowledge,
            proactive_floor_extra,
            read_web_proactive_config,
            recent_messages_for_dedup,
            should_skip_proactive_decision,
        )
        from proactive.proactive_hooks import load_live_hooks
        from proactive.topic_recall import build_topic_recall
        from shisi.agent_plane.runtime import (
            append_proactive_event,
            get_profile_prompt_block,
            project_profile_for,
        )
        from speaker import ThreadState

        # 2026-11-21 主动线治理批：连续投递失败熔断必须在**任何业务写入**
        # （vital_signs / 决策上下文 / provider 调用）之前短路。到期自动
        # 半开：放行一次探测，成功由 `_clear_deliver_failure` 解除。
        if _deliver_circuit_enabled() and self._deliver_circuit_active(str(user_key)):
            self._emit_skip_event_daily(str(user_key), "deliver_circuit_open")
            logger.debug(
                "proactive 投递熔断中，跳过决策 user=%s", user_key,
            )
            return

        # 原子 C1（2026-11-12）：话题计划读写的唯一入口是 speaker.ThreadState，
        # 本函数不再直接触碰 utils.topic_state 的计划 API（归属键由 facade 显式带）。
        # 2026-11-07 用户裁决：设置按「我 × 这个角色」全量快照（唯一真源
        # `utils.character_settings`）。角色先解析一次，本函数后续所有闸位与
        # 引擎下发都用同一对 (user_key, character_id)，避免同拍内换角色。
        character_id = self._resolve_character_id(str(user_key))
        character_snapshot: dict[str, Any] | None = None
        web_cfg = read_web_proactive_config()
        # 角色级 LLM 决策参数（③组）覆盖全局：旧调用方/测试对
        # `read_web_proactive_config` 的替身仍然生效，这里只做逐键覆盖。
        try:
            from utils import character_settings as _cs

            _snap = _cs.read(str(user_key), str(character_id))
            character_snapshot = _snap
            web_cfg = {
                **web_cfg,
                # 运维覆盖：全局关（出厂总开关）优先于角色快照——事故时能一键停
                "enabled": bool(web_cfg.get("enabled", True)) and bool(_snap.get("llm_enabled", True)),
                "respect_quiet_hours": bool(_snap.get("respect_quiet_hours", True)),
                "intensity": str(_snap.get("intensity", "normal")),
                "style_hint": str(_snap.get("style_hint", "")),
                "character_hint": str(_snap.get("character_hint", "")),
                "jitter_seconds": int(_snap.get("jitter_seconds", 120)),
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("角色级 LLM 决策参数读取失败（用全局）user=%s: %s", user_key, exc)
        # 2026-10-30 D20 → 2026-11-07：per-(用户×角色) 主动调度。
        # 一次热读拿到该角色下的生效值与覆盖键；读库失败/脏值已在
        # `utils.character_settings` / `utils.proactive_config` 内逐字段回落，
        # **绝不抛异常炸主链**。
        user_cfg = proactive_config_mod.effective(str(user_key), character_id=character_id)
        # 该会话生效的静默时段——决策闸、上下文、judge 与投递必须**同一份**窗口。
        # 2026-11-07：全量快照下每个用户都有自己的一份窗口（首次物化自出厂默认），
        # 因此不能再按「覆盖键是否存在」判断要不要下发；改为**值比较**——与调度器
        # 内存里的全局窗口一致时不下发（走既有全局路径，老替身/调用方零改动），
        # 只有真的不同才下发 `quiet_hours=`。
        _user_window = self._quiet_hours_for(user_cfg)
        _global_window = tuple(getattr(self, "_quiet_hours", (23, 7)))
        _quiet_window = None if tuple(_user_window) == _global_window else _user_window

        def _gate(key: str, global_value: Any) -> Any:
            """闸位取值：角色快照优先，但**全局急停/总开关是运维覆盖层**。

            2026-11-07：设置改为「用户 × 角色」全量快照后，每个快照都带
            ``paused=False`` / ``enabled=True`` —— 若直接按覆盖键取值，管理员
            的全局暂停/总开关会被逐对快照架空（事故时按不下去）。因此：
            - ``paused``：全局或用户任一为真 ⇒ 暂停（安全优先）；
            - ``enabled``：全局与用户都为真才启用（全局关闭可强制停）。
            其余键仍按快照值（快照内即完整设置）。
            """
            user_value = user_cfg.get(key, global_value)
            if key == "paused":
                return bool(global_value) or bool(user_value)
            if key == "enabled":
                return bool(global_value) and bool(user_value)
            if key in user_cfg.overridden_keys:
                return user_value
            return global_value
        # 2026-11-08：墓碑回滚机制随 per-user 覆盖层退役（见
        # `_apply_user_engine_config` 的注释）。清除角色设置 =
        # `DELETE /api/characters/{id}/my-settings`，快照重新物化后**下一次能走到
        # 决策点的拍**（未被 paused/enabled/静默 拦住）会按值比较把引擎还原成
        # 全局；被闸拦住期间本来就不发消息，引擎里的旧值无害。
        # D12-L：同拍演算生理读数。放在所有决策闸**之前** —— 暂停/等待窗只是
        # 「此刻不开口」，不是心跳停了；放在闸后会让她在 LLM 自判的长等待窗里
        # 读数整段冻结（tick 是唯一的回稳与噪声来源）。
        self._vital_tick_for_user(str(user_key))
        if bool(_gate("paused", self._paused)):
            # 块4（缺陷 D）：暂停必须在**生成之前**短路。旧实现只把 paused 存在
            # ASE 引擎里（tick 级），而生产主动消息走的是这条 LLM 决策链 ——
            # 引擎里的闸从未被本链读到，表现为「控制台按了暂停，她照发」。
            # 2026-10-30 D20：判据改读该会话的生效值（用户覆盖 > 全局），
            # 于是「我只暂停我自己」不再需要 admin 把全站一起停掉。
            append_proactive_event(
                session_key=user_key, sent=False, reason="paused",
                character_id=self._resolve_character_id(str(user_key)),
            )
            return
        if not bool(_gate("enabled", web_cfg.get("enabled", True))):
            # P1-51：关闭态账本事件每用户每日至多一条（旧实现每 tick 写一行，
            # enabled=false 反而让 agent_plane.db 涨得最快）
            today = _local_now().date().isoformat()
            # A2：判定与写入在锁内；append/persist 在锁外
            _first_today = False
            with self._ledger_scope():
                if self._disabled_event_day.get(str(user_key)) != today:
                    self._disabled_event_day[str(user_key)] = today
                    _first_today = True
            if _first_today:
                append_proactive_event(session_key=user_key, sent=False, reason="web_disabled")
                # 块E：账本变更即落盘（否则重启当日再写一行）
                self._persist_throttle_ledger()
            return
        # P1-49：静默时段在 LLM 决策**之前**前置闸。旧实现静默只挡投递层，
        # 23:00-07:00 每 5 分钟照调一次远端 LLM（消息不发、token 恒流失）。
        # 2026-10-30 D20：per-user 静默 = 「被覆盖的那一端用用户值、另一端仍用
        # 调度器内存里的全局时段」（半对时段按直觉合并，不做整对覆盖）。
        if self._is_quiet_hours_for(user_cfg):
            # skip 账本治理（2026-10-12）：静默闸此前只 debug 不落账，决策
            # 链整夜不可观测；补每用户每日一条（与 llm_wait_window 同口径）。
            today_q = _local_now().date().isoformat()
            # A2：判定与写入在锁内；append/persist 在锁外
            _first_today = False
            with self._ledger_scope():
                if self._quiet_event_day.get(str(user_key)) != today_q:
                    self._quiet_event_day[str(user_key)] = today_q
                    _first_today = True
            if _first_today:
                append_proactive_event(session_key=user_key, sent=False, reason="quiet_hours")
                self._persist_throttle_ledger()
            logger.debug("proactive LLM 前置静默闸命中 user=%s，跳过决策", user_key)
            return
        # 模型闸（2026-10-15 质量回调批）：首选供应商熔断开闸期间跳过主动消息
        # 决策——降级模型（免费档）写出来的主动消息是客服腔（生产实证），宁缺毋滥。
        if not self._primary_model_ok():
            self._record_model_degraded(str(user_key))
            return
        # token 窗口烧前闸（2026-10-17 批，生产实证驱动）：微信平台会话窗口
        # 24h TTL——窗口已死的会话，「决策→生成→投递」注定被平台 prepare failed
        # 拒收（10-16 08:11 起主通道连续 11 次白烧决策调用的实证）。决策前确定
        # 性跳过：省 LLM 调用，并把「静默死」变成每日一条可见账本事件
        # （token_window_dead）；dying（临期 4h 内）放行但落 token_window_dying
        # 告警事件 + WARNING 日志——窗口死不死不该再靠用户发现。
        # 口径纪律：**只拦确证 dead**（凭证文件在、条目在、年龄超 TTL——三者
        # 俱全才是铁证）；missing/empty/error 一律放行（文件缺席可能是新用户
        # 从未说话，也可能是探针视野外——宁宽勿误，其投递失败会经
        # deliver_failed 的 |window_rejected 分类入账，可观测性不丢）。
        if session_key_mod.is_wechat_key(str(user_key)):
            _tw: dict | None = None
            try:
                from wechat_direct.wechat_connector import token_window_state

                _owner_prefix = session_key_mod.split_owner(str(user_key))[0]
                _tw = token_window_state(_owner_prefix)
            except Exception:  # noqa: BLE001
                _tw = None
            if _tw is not None:
                _tw_state = str(_tw.get("state") or "error")
                if _tw_state == "dead":
                    # 日志跟随账本首次（每日一条）：生产 3 死窗用户 × 288 tick
                    # 曾日产 864 行同款 INFO，把真信号淹掉。降噪后同日后续
                    # tick 只剩 _emit_skip_event_daily 内部的 debug。
                    if self._emit_skip_event_daily(str(user_key), "token_window_dead"):
                        logger.info(
                            "proactive 会话窗口已死，烧前跳过 user=%s age=%sh（TTL %sh）",
                            user_key, _tw.get("age_hours"), _tw.get("ttl_hours"),
                        )
                    return
                if _tw_state == "dying" and self._emit_skip_event_daily(
                    str(user_key), "token_window_dying"
                ):
                    logger.warning(
                        "proactive 会话窗口临期 user=%s token 年龄 %sh（TTL %sh）"
                        "——用户再不发消息，主动消息将被平台拒收",
                        user_key, _tw.get("age_hours"), _tw.get("ttl_hours"),
                    )
        # 执行 LLM 上次决策的 wait_minutes（模型自判时机，非策略闸）
        import time as _time

        _now = _time.time()
        _next_ok = self._llm_proactive_next_ok.get(str(user_key))
        if _next_ok and _now < _next_ok:
            # P1-51 同款每用户每日至多一条（2026-10-12 账本治理）：等待窗内
            # 每 5 分钟 tick 写一行曾是 96% 的账本噪声（生产 4165/4348 行）。
            today_w = _local_now().date().isoformat()
            # A2：判定与写入在锁内；append/persist 在锁外
            _first_today = False
            with self._ledger_scope():
                if self._wait_window_event_day.get(str(user_key)) != today_w:
                    self._wait_window_event_day[str(user_key)] = today_w
                    _first_today = True
            if _first_today:
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason="llm_wait_window",
                    wait_minutes=int(max(0, (_next_ok - _now) // 60)),
                )
                # 块E：账本变更即落盘（否则重启当日再写一行）
                self._persist_throttle_ledger()
            return
        # 迟到容忍窗（2026-10-16，对齐爱语 ILinkService.j():710-740）：
        # LLM 自判的目标时刻 `_next_ok` 只在 [目标, 目标+窗口] 内有效——
        # 窗口内到点即触发；迟到 >窗口（机器休眠/重启错过 tick）→ 放弃本条
        # （过期不补）：记 window_expired 账本事件、出账，不投递、不烧决策调用。
        # 默认 humanize.proactive_window_enable=false = 零行为变更（保持
        # 「到点即触发」现状，仅当 pending 目标存在时才热读一次窗口配置）。
        if _next_ok:
            _win_on, _win_min = self._proactive_window_config()
            if _win_on and (_now - _next_ok) > _win_min * 60.0:
                _late_min = int((_now - _next_ok) // 60)
                # 出账使本条 pending 不再复活：下一拍走全新 LLM 决策（过期不补 ≠
                # 永久静音）。账本变更即落盘（块E 纪律：重启不重置出账状态）。
                # A2：pop 在锁内（GIL 原子但与 sweep 快照同纪律）；后续
                # topic_state/append/persist 在锁外。
                with self._ledger_scope():
                    self._llm_proactive_next_ok.pop(str(user_key), None)
                # 2026-10-27 话题状态机 Q4：window_expired 消费旧计划（过期不补），
                # 防止陈旧计划在下一拍被重新注入（next_at 早于 now 仍视为到期）。
                try:
                    ThreadState(
                        str(user_key),
                        self._resolve_character_id(str(user_key)),
                    ).take_plan(consume=True)
                except Exception as _plan_err:  # noqa: BLE001
                    logger.debug("消费过期计划失败（忽略）user=%s: %s", user_key, _plan_err)
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason="window_expired",
                    # 事件 schema 的 wait_minutes 字段此处记录**迟到分钟数**
                    # （已过目标时刻的时长），账本自描述「放弃时晚了多久」。
                    wait_minutes=_late_min,
                    character_id=self._resolve_character_id(str(user_key)),
                )
                self._persist_throttle_ledger()
                logger.info(
                    "proactive 窗口过期放弃 user=%s 迟到 %d 分钟（窗口 %d 分钟）",
                    user_key, _late_min, _win_min,
                )
                return

        eng = hub.get(user_key) if hasattr(hub, "get") else None
        # 2026-10-30 D20：引擎级 per-user 覆盖（阈值 / 日上限 / 最小间隔 / 冷却）
        # 必须在掷骰与 `eng.tick` **之前**落到该用户的引擎上——否则 tick 读的是
        # 全局频率参数，用户的个人设置要等下一次全局 admin 保存才生效。
        # 纯 `paused`/`enabled` 覆盖的用户不触发任何引擎写（targets 为空即返回）。
        self._apply_user_engine_config(
            hub, eng, str(user_key), user_cfg, engine_globals=engine_globals,
        )
        # 2026-11-07：角色级骰子闸（④组）注入该用户的引擎——放在掷骰之前，
        # 否则 `evaluate_dice_gate` 读的仍是全局块（用户改了不生效）。
        if eng is not None and character_snapshot is not None and hasattr(eng, "set_character_settings"):
            try:
                eng.set_character_settings(character_snapshot)
            except Exception as exc:  # noqa: BLE001
                logger.debug("角色级骰子闸注入失败（下一拍重试）user=%s: %s", user_key, exc)
        # D16（2026-10-12「谁扫码谁聊」）：节奏按**账号**聚合（`account_pacing_state`
        # 单一真源）——同 owner 前缀的多条通道取「最近一次投递」与「最近一次
        # 聊天」，消除同账号双通道各记各账、几分钟内连发（生产实证残留根因）。
        # 2026-12-11 跨 worker 修复：决策前强制回灌一次磁盘闸位。聊天 worker
        # 已在 on_chat 时立刻落盘 `unanswered_streak=0`；scheduler 若只看自己
        # 30s 节流后的旧快照，会按 4 连击连续跳过（生产 13 次实证）。
        if eng is not None:
            refresher = getattr(eng, "refresh_interaction_from_disk", None)
            if callable(refresher):
                with contextlib.suppress(Exception):
                    refresher(force=True)
        hours, last_proactive_at = account_pacing_state(hub, str(user_key), eng)
        # 节奏双闸（2026-10-12 因果连贯批，生产实证驱动）：①距上次主动投递不足
        # 60min（08:05→08:10 连发实证，模型自述「仅5分钟…还是发」）②用户最后
        # 一条消息后不足 15min（用户刚表达不满 2min 即"缓和气氛"式主动）。
        # 确定性跳过——不烧 LLM 调用；eng 缺席时不拦（闸依赖引擎状态）。
        # ③unanswered_limit（2026-10-12 未回复连击批）：连 MAX_UNANSWERED_PROACTIVE
        # 条零回应 → 停发（组内取最小，任一通道被回复即解除）。
        if eng is not None:
            skip, gate_reason = should_skip_proactive_decision(
                hours_since_last_chat=hours,
                last_proactive_at=last_proactive_at,
                unanswered_streak=account_unanswered_streak(hub, str(user_key), eng),
            )
            if skip:
                # 账本降噪（2026-10-17 批）：确定性闸的命中事件从「每 tick 一条」
                # 收敛为「每 user|reason 每日一条」——生产实证 unanswered_limit
                # 曾每 5 分钟写一行刷屏（信号被噪声淹没）。闸本身行为不变。
                self._emit_skip_event_daily(
                    str(user_key),
                    gate_reason,
                    character_id=self._resolve_character_id(str(user_key)),
                )
                return
        # 零 token 骰子闸（2026-10-28 dsh-speak-up 批）。
        # ⚠️ **一次性例外（已成立）**：`proactive/scheduler.py` 原在本批用户禁改
        # 清单内，实施时按复核第一分支特批插入；**2026-10-28 用户裁决「接受例外」**
        # （实证为 +30 行闸块而非自述「7 行」，内容经专项复核成立）。回退开关保留：
        # 删本块 + `frequency.DICE_GATE_PRODUCTION_WIRED=False`（引擎侧实现原样保留）。
        # 位置理由：在所有确定性闸（暂停/静默/模型/token 窗口/等待窗/节奏）之后、
        # 生产 LLM 决策之前——骰子只在「本来真要调 LLM」的那一次才掷，不浪费
        # 判定机会，也绝不因为骰子而未中就去监听后续闸。
        # 未中 → 按最小间隔进入等待窗（不新增第 11 个可写键；与既有语义一致），
        # 下一拍在 :1497 的 `_next_ok` 前置检查处被抑制，**不烧决策调用**。
        # 同一轮随后是 `eng.tick(hours, dry_run=True)`——那条路径不掷骰，
        # 故生产每轮最多掷一次（无双掷、无跨 tick 共享缓存）。
        # 账本由引擎写（actor=proactive_dice，含 roll/line/streak），此处不写：
        # 复用它会冒充 `proactive_llm` 且丢掉指标（见引擎 `_record_dice_event`）。
        if eng is not None:
            try:
                _allow, _dice = eng.evaluate_dice_gate(requested_mode="live")
            except Exception:  # noqa: BLE001
                _allow, _dice = True, None
            if not _allow:
                _wait = max(1, int(getattr(eng, "_min_interval_minutes", 30) or 30))
                with self._ledger_scope():
                    self._llm_proactive_next_ok[str(user_key)] = _time.time() + _wait * 60.0
                self._persist_throttle_ledger()
                logger.info(
                    "proactive dice gate skip user=%s wait=%dmin line=%.1f roll=%.1f streak=%d",
                    user_key, _wait,
                    float(getattr(_dice, "line", 0.0) or 0.0),
                    float(getattr(_dice, "roll", 0.0) or 0.0),
                    int(getattr(_dice, "next_streak", 0) or 0),
                )
                return
        urgency = None
        if eng is not None:
            try:
                eng.tick(hours, dry_run=True)
                urgency = float(getattr(getattr(eng, "urgency", None), "total", 0.0) or 0.0)
            except Exception:  # noqa: BLE001
                urgency = None
        # 块D：决策层的接地事实（用户最后一句 / 注意力热度）。
        # 取不到即留空/None，提示词相应段落整段不出现（宁缺毋串，不注入假值）。
        last_user_message = ""
        response_rate: float | None = None
        if eng is not None:
            with contextlib.suppress(Exception):
                last_user_message = str(getattr(eng, "_last_user_message", "") or "")
            with contextlib.suppress(Exception):
                _rr = getattr(eng, "response_rate", None)
                response_rate = float(_rr) if _rr is not None else None
        try:
            profile = project_profile_for(user_key)
        except Exception:  # noqa: BLE001
            profile = {}
        rel = ""
        try:
            block = get_profile_prompt_block(user_key)
            if block:
                rel = block.split("\n", 1)[0][:80]
        except Exception:  # noqa: BLE001
            rel = ""
        # 身份来自当前会话绑定，不把缓存引擎首次创建时的人设当成当前角色。
        # 2026-10-15 统一真源：完整版人设（含【回复示例】【通用禁令】），
        # 与生成线/祝福润色同走 proactive_context 单一 owner。
        char_id = self._resolve_character_id(str(user_key))
        from proactive.proactive_context import load_full_persona_hint
        # 2026-10-21 R7：人设注入侧的括号剥离开关也跟随该会话模式
        persona = load_full_persona_hint(char_id, str(user_key or "") or None) if char_id else ""
        # 缺陷 H：真实可分享内容（角色知识库 + 热点池）经统一读接口进**决策链**。
        # 角色 id 用当轮解析值，不用引擎创建时缓存的 `_knowledge_character_id`
        # （切角色后那是旧角色 → 把别人的角色内容当谈资）。
        knowledge = load_proactive_knowledge(char_id) if char_id else ""
        recent = []
        memory = self._resolve_memory()
        getter = getattr(memory, "get_chat_context", None)
        if getter is not None:
            try:
                recent, _ = getter(session_id=user_key, keep_recent=10, character_id=char_id, summarize=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("主动上下文读取失败 user=%s: %s", user_key, exc)
        if recent:
            last_user_message = next(
                (str(row.get("content") or "") for row in reversed(recent) if row.get("role") == "user"), "",
            )
        elif str(getattr(eng, "_knowledge_character_id", "") or "") != char_id:
            last_user_message = ""
        # 2026-10-21 FIX-5：决策 prompt 的【当前角色最近对话原文】此前直接吃**原始库行**
        # ——既没过 sanitize_llm_history（连续同角色合并 / 系统占位过滤），也没过回灌
        # 净化（沉浸式括号动作 / 元记忆解释 / 归属翻转）。于是上一轮写坏、已落库的
        # assistant 行被当「我自己说过的话」few-shot 进决策，再由决策器写出主动消息
        # ——与主链 R4 要切断的自我强化回路同构，只是发生在主动线。
        # 与主链（orchestrator._prepare_context）共用同一真源函数，防规则分叉。
        # ⚠️ 只净化**副本**：last_user_message 与 build_proactive_context 内的否决
        # 检测/window 语义仍按原文 recent 计算（见上方取值处），不改 recent 本体。
        scrubbed_recent: list[Any] = recent
        if recent:
            try:
                # ⚠️ 用模块别名而非 `from ... import read_reply_mode`：本函数另有
                # 模块级导入的 read_reply_mode（出站守卫 reply_mode 实参，见 :1722），
                # 局部 `from X import read_reply_mode` 会让它在整个函数作用域变成
                # 局部名 → recent 为空时 :1722 抛 UnboundLocalError（回归实证）。
                import utils.reply_mode as _reply_mode
                from utils.prompt_sanitize import (
                    sanitize_llm_history,
                    scrub_history_rows,
                )

                # 2026-10-21 R7 / D-C 2026-11-08：按**该会话 × 角色**的模式净化
                # （快照优先，未设置回落全局）。char_id 已在本函数内解析。
                scrubbed_recent = scrub_history_rows(
                    sanitize_llm_history(recent),
                    _reply_mode.read_reply_mode(
                        str(user_key or "") or None, str(char_id or "") or None,
                    )
                    == _reply_mode.REPLY_MODE_IMMERSIVE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("主动决策历史净化失败（回退原文）: %s", exc)
                scrubbed_recent = recent
        # 活材料钩子（2026-10-16 三连同义批 B）：爱语逆向对照——话题感来自活
        # 材料注入（未答澄清/将到提醒/未闭环承诺/近日热点），非模型自觉。
        hooks = load_live_hooks(str(user_key), memory)
        now = _local_now()
        # 2026-11-21 时间口径统一批：`now` 是北京墙钟（决策 prompt/静默判定用）；
        # 话题状态机内部已统一 UTC，写计划/复提记账必须用同一时刻的 UTC naive，
        # 否则 UTC+8 下 next_at / last_recalled_at 会整体偏 8 小时。
        from utils.local_time import local_naive_to_utc, to_utc_naive

        now_utc = (
            to_utc_naive(now)
            if getattr(now, "tzinfo", None) is not None
            else local_naive_to_utc(now)
        )
        # 2026-10-30 D20：上下文里的免打扰说明也用该会话的窗口（与决策闸同源）。
        # 未覆盖静默键 → 保持旧取值（调度器内存里的全局时段）。
        if _quiet_window is not None:
            quiet = _quiet_window
        else:
            quiet = None
            try:
                quiet = self.get_quiet_hours() if hasattr(self, "get_quiet_hours") else None
            except Exception:  # noqa: BLE001
                quiet = None
        # 2026-10-27 话题状态机 Q3/Q4：parked 复提候选（三重闸的候选侧）与
        # 上次决定的下一步（只取 next_at<=now 的到期计划）。两者都失败降级为空，
        # 不阻塞决策；闸的 owner 在 topic_state / topic_recall，这里只组装。
        _recall = build_topic_recall(
            str(user_key),
            char_id,
            quiet_hours=quiet,
            now=now_utc,
            judge_available=bool(
                getattr(self, "_llm_provider", None)
                or getattr(self, "_session_llm_resolver", None)
            ),
        )
        _next_plan = None
        # 同一归属视图一次构造、多处委托：预读与追问限判定复用同一实例，
        # 避免同一拍为同一 (session_key, character_id) 重复构造 ThreadState。
        _thread_plan = ThreadState(str(user_key), char_id)
        try:
            _next_plan = _thread_plan.take_plan(now=now_utc)
        except Exception as _plan_err:  # noqa: BLE001
            logger.debug("取下次计划失败（忽略）user=%s: %s", user_key, _plan_err)
            _next_plan = None
        # 2026-11-21 主动线治理批：topic 级追问限。到期计划若是**同一话题的
        # 第二次未回复追问**（followup_count 已达 1），在决策 LLM 之前短路：
        # 消费计划（防下一拍复活）+ 每日一条 skip 账本，不烧 provider。
        # 用户任何一轮发言会在 update_after_turn 里清零计数（自动解除）。
        _plan_topic = str((_next_plan or {}).get("topic") or "").strip()
        if _plan_topic:
            _followup_blocked = False
            try:
                _followup_blocked = not _thread_plan.followup_allowed(
                    _plan_topic, now=now_utc
                )
                if _followup_blocked:
                    _thread_plan.take_plan(now=now_utc, consume=True)
            except Exception as _followup_err:  # noqa: BLE001
                # fail-open：话题状态读/消费失败不能拦主动线
                logger.debug(
                    "话题追问限判定失败（放行）user=%s: %s", user_key, _followup_err,
                )
                _followup_blocked = False
            if _followup_blocked:
                try:
                    self._emit_skip_event_daily(
                        str(user_key), "topic_followup_limit", character_id=char_id,
                    )
                except Exception as _emit_err:  # noqa: BLE001
                    logger.debug(
                        "话题追问限 skip 落账失败（忽略）user=%s: %s",
                        user_key, _emit_err,
                    )
                logger.info(
                    "proactive 同话题未回复追问已达上限，跳过 user=%s", user_key,
                )
                return
        # 关怀下限（2026-10-11 批，arXiv 2510.23853 依据）：失联超 48h 且今日
        # 零主动 → 给决策器一句显式提示，破"低热度→永远别打扰"死循环
        # （2026-10-08 起账本实证：连续 4 天 15-25 次决策全部 should=False）。
        sent_today = self._proactive_sent_today(eng, now)
        floor_extra = proactive_floor_extra(
            hours_since_last_chat=float(hours or 0.0), sent_today=sent_today,
        )
        # ── 承诺账本读侧消费（B-2，2026-11-11）──────────────────────────────
        # 执行顺序 = **(B) 回执闭环 → (A) 上下文注入 / hooks 剔除**（2026-11-11
        # 复核修复：闭环必须先于消费，否则回执当拍仍会把已兑现的承诺当未兑现）。
        # (B) 回执闭环：本轮已解析到的用户最后一句命中 should_close → 就地
        #     置 fulfilled（幂等，已 fulfilled 不再重复 close），并从本轮快照剔除。
        #     ⚠️ 契约 9.5 指定锚点是 wechat_connector 的 user_msg 影子写之后，
        #     该文件不在本域文件清单；这里用主动链已可见的入站文本做等价闭环点。
        # (A) 未兑现承诺进决策上下文（最多 5 条、每条 80 字），并把命中承诺核心词
        #     的 hooks 条目从候选里剔除——承诺没兑现就反复复提 = 空头支票。
        #     **只剔由头，不拦正文**；候选全被剔除时 hooks 段整段消失。
        # 账本或主动线上收开关关着 → 整段跳过（零 IO）；任何异常 fail-open + WARNING。
        try:
            from agent_core import events as _ac_events
            from utils.speaker_switches import speaker_proactive_enabled

            # 承诺闸的**生效性**（B-2 复核修复）：账本开关 **且** 主动线上收开关
            # 都要开。此前只判 `_ac_events.enabled()`，而 SPEAKER_PROACTIVE 除了
            # 启动期被打印外无人消费 —— 运维按 .env.example / 方案文档单独置 0
            # 会得到「以为回滚了、实际没回滚」。现在两侧共用 utils.speaker_switches
            # 的消费侧入口（与启动期校验同一 owner，含「speaker on + ledger off →
            # 自动降级」口径）。tick 内只求值一次，登记（下方投递成功分支）与消费
            # （本段）都读它 ⇒ 同一 tick 不会一侧开一侧关。
            _ac_gate_on = _ac_events.enabled() and speaker_proactive_enabled()
        except Exception as _ac_ev_exc:  # noqa: BLE001
            _ac_gate_on = False
            logger.warning("[agent_core][step=commitment_gate_unavailable] %s", _ac_ev_exc)
        if _ac_gate_on:
            _open_commitments: list[dict[str, Any]] = []
            _ac_gate: Any = None
            try:
                from agent_core import commitment_gate as _ac_gate_mod
                from agent_core import commitments as _ac_commitments

                _ac_gate = _ac_gate_mod
                _open_commitments = _ac_commitments.list_open_commitments(
                    str(user_key), character_id=str(char_id or ""),
                ) or []
            except Exception as _commit_exc:  # noqa: BLE001
                logger.warning("[agent_core][step=commitments_list_skipped] %s", _commit_exc)
                _open_commitments = []
            if _open_commitments and _ac_gate is not None:
                # ── (B) 先闭环，再消费（B-2 复核修复）────────────────────────
                # 旧序是「读快照 → 用快照建注入段 / 剔 hooks → 才 close」：用户回执
                # 的那个 tick 里承诺已置 fulfilled，本轮 prompt 却仍说「这条还没
                # 兑现」、且该承诺的 hooks 由头仍被剔 ⇒ 模型可能在用户已经收到东西
                # 之后再次承诺 / 重复交付（正是账本要消灭的空头支票复提），要等下一
                # 个 tick 才恢复正常。契约 9.5「入站即闭环」要求闭环先于消费，故把
                # close 提到注入之前，并把本轮真闭环的行从快照剔除。
                _closed_ids: set[str] = set()
                try:
                    _receipt_text = str(last_user_message or "").strip()
                    _close_fn = getattr(_ac_commitments, "close_commitment", None)
                    if _receipt_text and callable(_close_fn):
                        for _c in _open_commitments:
                            _detail = str(_c.get("detail") or "")
                            _cid = str(_c.get("commitment_id") or "")
                            # 只在**真发生状态转换**时剔除（close 返回 False 说明这行
                            # 已不是 open，交给读取侧过滤即可，不在此谎报已闭环）
                            if (
                                _detail and _cid
                                and _ac_gate.should_close(_detail, _receipt_text)
                                and _close_fn(
                                    _cid, reason="user_receipt", user_key=str(user_key),
                                )
                            ):
                                _closed_ids.add(_cid)
                except Exception as _close_exc:  # noqa: BLE001
                    logger.warning(
                        "[agent_core][step=commitment_close_skipped] %s", _close_exc,
                    )
                if _closed_ids:
                    # 本轮快照剔除刚闭环的行：注入段与 hooks 剔除都只看**仍 open** 的
                    _open_commitments = [
                        _c for _c in _open_commitments
                        if str(_c.get("commitment_id") or "") not in _closed_ids
                    ]
                if _open_commitments:
                    # ── (A) 未兑现承诺进上下文 + 剔除对应 hooks 由头 ────────────
                    try:
                        _hook_body = str(getattr(hooks, "section", "") or "")
                        if _hook_body:
                            _kept: list[str] = []
                            _dropped = 0
                            for _line in _hook_body.splitlines():
                                if _line.startswith("- ") and any(
                                    _ac_gate.references_commitment(
                                        str(_c.get("detail") or ""), _line[2:],
                                    )
                                    for _c in _open_commitments
                                ):
                                    _dropped += 1
                                    continue
                                _kept.append(_line)
                            if _dropped:
                                # 只剩标题（无 bullet）= 无候选 → 整段空（不让标题裸奔）
                                hooks.section = "\n".join(_kept) if any(
                                    _ln.startswith("- ") for _ln in _kept
                                ) else ""
                                if not hooks.section:
                                    # 候选清零 = 择优关键词也清零（不留已剔条目的关键词）
                                    hooks.keywords = []
                                if getattr(hooks, "keywords", None):
                                    hooks.keywords = [
                                        _kw for _kw in hooks.keywords
                                        if not any(
                                            _ac_gate.references_commitment(
                                                str(_c.get("detail") or ""), str(_kw),
                                            )
                                            for _c in _open_commitments
                                        )
                                    ]
                                logger.info(
                                    "[agent_core][step=commitment_hooks_trimmed] user=%s dropped=%d",
                                    user_key, _dropped,
                                )
                        _commit_lines = [
                            "- " + str(_c.get("detail") or "").strip()[:80]
                            for _c in _open_commitments[:5]
                            if str(_c.get("detail") or "").strip()
                        ]
                        if _commit_lines:
                            _commit_block = (
                                "【你还没兑现的承诺（本轮若不能真的交付就别提；"
                                "提了就必须交付）】\n" + "\n".join(_commit_lines)
                            )
                            floor_extra = (
                                (str(floor_extra).strip() + "\n\n" if str(floor_extra).strip() else "")
                                + _commit_block
                            )
                    except Exception as _commit_exc:  # noqa: BLE001
                        logger.warning(
                            "[agent_core][step=commitments_context_skipped] %s", _commit_exc,
                        )
        ctx = build_proactive_context(
            session_key=str(user_key),
            hours_since_last_chat=float(hours or 0.0),
            local_time=now.strftime("%Y-%m-%d %H:%M %A"),
            profile=profile,
            relationship_hint=rel,
            urgency_signal=urgency,
            persona_hint=persona,
            knowledge_hint=knowledge,
            recent_messages=scrubbed_recent,
            web_config=web_cfg,
            quiet_hours=quiet,
            # 🔴 2026-09-22 二次根治（块D 接地贯通）：补用户最后一句 + 注意力热度。
            # 生成层早已接上这两项，**决策层被漏掉** —— 决策层更早决定"是否开口"，
            # 缺了它模型只能按时间泛泛开口，接不住用户上一轮提到的具体事。
            last_user_message=last_user_message,
            response_rate=response_rate,
            extra=floor_extra,
            # 2026-10-15 称呼根治批：角色 id 传入（称呼白名单段按角色名派生
            # 自动禁用——「夏夏」= 林挽夏叠字，无需用户发现即兜住）。
            character_id=char_id,
            # 2026-10-16 三连同义批 B：活材料钩子节（有活材料才有话题意识）。
            hooks_text=hooks.section,
            # 2026-10-27 话题状态机 Q3/Q4：parked 复提候选（已过 6h/静默/最多 2 条）
            # 与到点的上次计划；渲染由 build_proactive_context 单 owner 负责。
            parked_topics=list(_recall.items) if _recall.items else None,
            next_plan=_next_plan,
        )
        llm = self._session_llm_resolver(user_key) if self._session_llm_resolver else self._resolve_proactive_llm(eng)
        if llm is None:
            logger.info("proactive LLM unavailable user=%s skip", user_key)
            append_proactive_event(session_key=user_key, sent=False, reason="llm_unavailable", character_id=char_id)
            return
        # A（同批）：禁 in-call 降级——allow_fallback=False，首选失败抛
        # ProviderError → 记 model_degraded 跳过本轮（宁可不发也不让降级模型
        # 代写）。D（同批）：timeout=25s 放宽决策线超时，让强模型写完慢尾。
        # hook_keywords：多候选竞争择优（B）。三参均按 decide_proactive 签名
        # 过滤后传入——被 monkeypatch 的 2 参替身不受影响。
        from llm_provider.llm_gateway import ProviderError
        from proactive.llm_proactive import PROACTIVE_DECISION_TIMEOUT

        _decide_kwargs: dict[str, Any] = {
            "strict": True,
            "allow_fallback": False,
            "timeout": PROACTIVE_DECISION_TIMEOUT,
            "hook_keywords": hooks.keywords,
        }
        try:
            import inspect as _inspect

            _sig = _inspect.signature(decide_proactive)
            _decide_kwargs = {k: v for k, v in _decide_kwargs.items() if k in _sig.parameters}
        except (TypeError, ValueError):
            _decide_kwargs = {}
        try:
            decision = decide_proactive(llm, ctx, **_decide_kwargs)
        except ProviderError as e:
            logger.info("proactive 首选模型失败（禁降级跳过）user=%s err=%s", user_key, e)
            self._record_model_degraded(str(user_key), char_id)
            return
        if char_id != self._resolve_character_id(str(user_key)):
            append_proactive_event(session_key=user_key, sent=False, reason="character_changed", character_id=char_id)
            return
        logger.info(
            "proactive LLM decision user=%s should=%s wait=%s reason=%s",
            user_key,
            decision.get("should_contact"),
            decision.get("wait_minutes"),
            (decision.get("reason") or "")[:80],
        )
        wait_m = clamp_wait_minutes(decision.get("wait_minutes"))
        if isinstance(wait_m, int) and wait_m > 0:
            # T-4（2026-10-27 仿真人机制）：模型给出的等待窗加随机抖动，
            # 避免「精确到分钟」的机器节奏；jitter_seconds=0 时行为不变。
            _jitter = self.get_proactive_jitter_seconds()
            with self._ledger_scope():
                self._llm_proactive_next_ok[str(user_key)] = apply_wait_jitter(
                    _now, wait_m, _jitter,
                )
            if _jitter > 0:
                logger.debug(
                    "proactive wait jitter user=%s max=%.0fs", user_key, _jitter,
                )
            # 块4（缺陷 J）：模型自判的等待窗必须落盘 —— 旧实现只有投递失败的
            # 退避侧落盘（块E），成功/skip 侧留内存，重启即归零 → 她会在模型
            # 明确说「X 分钟后再说」的窗口里提前开口。
            self._persist_throttle_ledger()
        if not decision.get("should_contact"):
            _false_reason = str(decision.get("reason") or "")
            # 2026-10-27 话题状态机 Q3/Q4：skip 也要落「下次准备聊什么」——
            # 等待窗到点后的下一次决策靠它接续（跨进程重启仍在，见 thread_plan）。
            # 2026-10-28 复核修复：两字段都空时，若本轮确实注入了旧计划
            # （_next_plan 非 None），必须消费它——否则旧计划下一 tick 会再次
            # 注入，形成「模型写空也无法放弃」的死循环。
            _next_topic = str(decision.get("next_topic") or "")
            _next_intent = str(decision.get("next_intent") or "")
            try:
                if _next_topic or _next_intent:
                    ThreadState(str(user_key), char_id).save_plan(
                        _next_topic,
                        _next_intent,
                        wait_minutes=wait_m if isinstance(wait_m, int) else 0,
                        planned_at=now_utc,
                    )
                elif _next_plan is not None:
                    ThreadState(str(user_key), char_id).take_plan(
                        now=now_utc, consume=True,
                    )
            except Exception as _plan_err:  # noqa: BLE001
                logger.debug("保存/放弃下次计划失败（忽略）user=%s: %s", user_key, _plan_err)
            # 契约拒收退避（2026-10-17 对抗验收发现→当场修复）：空 message /
            # 零信息问候被输出契约翻转后，若模型未自填有效 wait，此处不设窗
            # 会导致下一 tick 零约束重试、同上下文必然重犯 → 每 5 分钟白烧
            # 一次决策 LLM。与 duplicate_suppressed 同款退避语义（真源=
            # llm_proactive.is_contract_rejection / CONTRACT_REJECT_BACKOFF_MINUTES）。
            from proactive.llm_proactive import (
                CONTRACT_REJECT_BACKOFF_MINUTES,
                is_contract_rejection,
            )

            if is_contract_rejection(_false_reason) and not (
                isinstance(wait_m, int) and wait_m > 0
            ):
                with self._ledger_scope():
                    self._llm_proactive_next_ok[str(user_key)] = (
                        _now + float(CONTRACT_REJECT_BACKOFF_MINUTES) * 60.0
                    )
                self._persist_throttle_ledger()
            # 2026-11-21 治理批：本轮若是半开探测放行、且模型既不发送也不给
            # 等待窗（wait<=0 / None），本轮没有任何真实投递与退避窗——60s
            # 探测租约到期后下一拍又会放行一次决策，死会话从此每分钟白烧
            # 一次决策 LLM。把该会话重置回完整熔断冷却（不递增失败计数）。
            if not (isinstance(wait_m, int) and wait_m > 0):
                self._rearm_deliver_circuit_after_probe(str(user_key))
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason=_false_reason or "llm_false",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        message = sanitize_message(str(decision.get("message") or ""))
        if not message:
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="empty_message_after_sanitize",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        # 终审守卫（2026-10-14 对抗验收执行位矩阵抓到的缺口）：主动链投递前
        # 此前只有 sanitize_message（剥时间前缀），错误哨兵/表情复读/退化回复
        # 会绕过终审直达用户。与主链共用同一真源 terminal_reply_guard。
        # 主动链无当轮用户消息（独白场景），user_msg 传空串——表情复读剥除
        # 在无用户消息时不触发（is_pure_emoji_message 空串=False），只拦哨兵/退化。
        # 2026-10-21 FIX-1：补 reply_mode —— 缺省空串使沉浸式括号动作不剥。
        from utils.prompt_sanitize import terminal_reply_guard

        # 2026-10-21 R7 / D-C 2026-11-08：守卫的 reply_mode 跟随「会话 × 角色」
        # 快照（未设置回落全局）。
        message = terminal_reply_guard(
            message, user_msg="", character_name="",
            reply_mode=read_reply_mode(
                str(user_key or "") or None, str(char_id or "") or None,
            ),
        )
        if not message:
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="terminal_guard_rejected",
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            return
        # 出站去重硬闸（scallopbot 同族：投递前确定性判重）。生产实证同一用户
        # 连收三条「哼，你终于想起我了？」变体 —— ase_engine 生成线的
        # avoid_block 管不到决策线。比对集取**同 owner 组**合并（2026-10-12：
        # 单引擎取样面下，兄弟通道刚发过的同义换皮对内容闸不可见）；两线投递
        # 成功都经 commit_sent 汇合于 eng._recent_messages，跨重启亦恢复。
        # 🔴 window 必须覆盖整个合并集：固定 window 会把前半段（本引擎消息）
        # 整段挤出，恰在目标场景退化为单引擎现状（TestSqueezeTrap 锁死）。
        eng_recent: list[str] = []
        if eng is not None:
            with contextlib.suppress(Exception):
                eng_recent = recent_messages_for_dedup(hub, str(user_key), eng)
        if is_duplicate_proactive(
            message, eng_recent,
            window=max(PROACTIVE_DEDUP_WINDOW, len(eng_recent)),
        ):
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason="duplicate_suppressed",
                message=message[:80],
                character_id=char_id,
            )
            # 拦截即退避 5 分钟：同义变体不会因为立刻重试而变得不同
            with self._ledger_scope():
                self._llm_proactive_next_ok[str(user_key)] = _time.time() + 5 * 60.0
            # 等待窗随写随落盘（与块4/块E 纪律一致，重启不重置）
            self._persist_throttle_ledger()
            logger.info("proactive LLM duplicate_suppressed user=%s msg=%s", user_key, message[:40])
            return
        # 2026-11-22 主动线治理批 M11：topic 级追问限补齐**无计划路径**。
        # 计划驱动路径已在取计划处前置拦截（_plan_topic 非空时，决策 LLM 之前）；
        # 决策不写 next_topic 计划时 _plan_topic 为空，旧实现既不判定也不记账，
        # 同话题 3 连问要等账号级 4 连闸才停。这里用本轮**实际说出**的正文锚点
        # 做键补同一道闸（topic_state 按标题精确归一/文本重叠匹配，模型换说法
        # 复提同一话题也命中同一行）；不用 decision.next_topic 做键——那是
        # 下一拍的计划，拿它记账会把下一拍尚未发出的计划消息误杀。判定在
        # 投递之前（第 2 次同话题追问不再直达用户），记账在投递成功之后
        # （用户没看到不消耗额度，与计划路径同口径）。
        _effective_topic = _plan_topic or message.strip()
        if not _plan_topic and _effective_topic:
            _followup_ok = True
            try:
                _followup_ok = _thread_plan.followup_allowed(
                    _effective_topic, now=now_utc
                )
            except Exception as _followup_err:  # noqa: BLE001
                # fail-open：话题状态读失败不能拦主动线
                logger.debug(
                    "话题追问限判定失败（放行）user=%s: %s", user_key, _followup_err,
                )
                _followup_ok = True
            if not _followup_ok:
                try:
                    self._emit_skip_event_daily(
                        str(user_key), "topic_followup_limit", character_id=char_id,
                    )
                except Exception as _emit_err:  # noqa: BLE001
                    logger.debug(
                        "话题追问限 skip 落账失败（忽略）user=%s: %s",
                        user_key, _emit_err,
                    )
                logger.info(
                    "proactive 同话题未回复追问已达上限（无计划路径），跳过 user=%s",
                    user_key,
                )
                return
        # 2026-10-27 Q3：把本轮决策用的最近对话摘要留给 post-draft judge
        # （投递时弹出；无摘要时 judge 只凭正文 + 时间判定）。
        try:
            _recent_texts = [
                str(row.get("content") or "") for row in (scrubbed_recent or [])
                if isinstance(row, dict) and row.get("content")
            ][-5:]
            # A2：stash 与裁剪都在锁内（消费侧 `_deliver` 的 pop 跨线程）
            with self._ledger_scope():
                if not isinstance(getattr(self, "_judge_recent", None), dict):
                    self._judge_recent = {}
                self._judge_recent[str(user_key)] = _recent_texts
                # parked 复提的「更早聊过的话题」也 stash：judge 规则 3 需要例外，
                # 否则候选天然不在最近 5 条 → 第三闸永远过不了。
                if not isinstance(getattr(self, "_judge_topic", None), dict):
                    self._judge_topic = {}
                self._judge_topic[str(user_key)] = _recall.judge_context
                # A4 ④：stash 上限裁剪（弹最旧），防投递被闸拦住的残留无界
                self._trim_judge_stash()
        except Exception:  # noqa: BLE001
            pass
        # 2026-10-30 D20：投递层也按该会话的静默窗口判（否则用户把窗口改窄后
        # 决策放行、投递仍被全局静默拦回 = 设置永远不生效）。只在**真的覆盖了**
        # 静默时段时才传该 kwarg：未覆盖时投递本就用全局窗口（`_quiet_window`
        # 即全局），少传一次也保持 `_deliver(message, session_key, character_id)`
        # 的既有调用形态（大量测试替身按三参定义）。
        _deliver_kwargs: dict[str, Any] = {}
        if _quiet_window is not None:
            _deliver_kwargs["quiet_hours"] = _quiet_window
        # 2026-11-08：决策器自定语音/文字（voice 字段严格 True 才发语音条）。
        # 只在 True 时才传该 kwarg —— 与 quiet_hours 同惯例：大量测试替身按
        # 三参定义 `_deliver`，无脑多传一个 kw 会把整片主动线测试打断。
        if bool(decision.get("voice")):
            _deliver_kwargs["voice"] = True
        _delivered = self._deliver(
            message, session_key=user_key, character_id=char_id, **_deliver_kwargs,
        )
        # L11（2026-11-22）：取走本次投递的结果标注——守卫剥空/judge 拒绝
        # 属内容质量拦截，与通道故障分流（见下方失败分支）。
        _deliver_outcome = self._pop_deliver_outcome(str(user_key))
        if _delivered:
            # 影子账本（B-1，2026-11-11）：决策线投递成功即记；主动线无入站 id
            # → turn_id 恒空。**不挂 `_record_outbound`**：它在 memory 缺位时早退、
            # 且只在写历史成功分支被调，挂那里会静默丢事件。零行为：异常只 debug。
            _ac_event_id = ""
            try:
                from agent_core import events as _ac_events

                _ac_voice = bool(_deliver_kwargs.get("voice"))
                # 确定性去重键（B-2，2026-11-11）：同一 tick（分钟粒度）内
                # 重入（重试/并发 worker）不产生第二行；种子含 user_key。
                _ac_decision_dedup = (
                    f"proactive_decision:{user_key}:{now.strftime('%Y-%m-%d %H:%M')}"
                )
                _ac_event_id = _ac_events.record_event(
                    "agent_msg",
                    session_key=str(user_key),
                    character_id=str(char_id or ""),
                    source="scheduler/decision",
                    dedupe_key=_ac_decision_dedup,
                    payload={
                        "phase": "proactive_delivered",
                        "channel": "proactive_voice" if _ac_voice else "proactive",
                        "voice": _ac_voice,
                        "text_len": len(message),
                        "character_id": str(char_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as _agent_exc:  # noqa: BLE001
                logger.debug("[agent_core][step=hook_proactive_skipped] %s", _agent_exc)
            # 承诺账本写入（B-2，2026-11-11）：主动正文里若是「我答应要交付的事」
            # （整理/查/发…且未完成、非问句），登记为一条 open 承诺，后续 tick 的
            # hooks 候选会被剔除、上下文会提醒交付，直到用户回执或 TTL 过期。
            # **只写一条账、不拦任何出站正文**；异常 fail-open + WARNING。
            # ⚠️ due_at 必须写成 B-1 `_normalize_ts` 认得的**精确格式**
            # "%Y-%m-%d %H:%M:%S"（它只认 "%Y-%m-%d %H:%M[:%S]"）：带 "T" / 微秒 /
            # "+08:00" 尾巴一律判不可解析 → 落空串 ⇒ 这条承诺**永不过期**（两个
            # expire 谓词都依赖非空时间）。`expires_at()` 自 2026-11-21 时间口径
            # 统一批起恒返回 UTC naive（与迁移后的 agent_commitments 列同口径），
            # 这里再用 strftime 收口格式，两道都不靠调用方自觉。
            # 闸门（B-2 复核修复）：`_ac_gate_on` = 账本 on **且** SPEAKER_PROACTIVE
            # on —— 置 0 时既不登记也不消费，才真的是可回滚开关。
            try:
                from agent_core import commitment_gate as _ac_gate
                from agent_core import commitments as _ac_commitments

                if _ac_gate_on and _ac_gate.should_extract(message):
                    _ac_commitments.add_commitment(
                        message[:500],
                        kind="deliver",
                        session_key=str(user_key),
                        character_id=str(char_id or ""),
                        due_at=_ac_gate.expires_at().strftime("%Y-%m-%d %H:%M:%S"),
                        # 契约的 `source_event_id` 在 B-1 列名里叫 `source_turn_id`。
                        # 2026-11-11 复核修复 L4：取本 tick 刚写入的 proactive
                        # `agent_msg` 事件 id（record_event 的返回值）回填，回放可据此
                        # 定位到产生这条承诺的原始主动消息行；事件写失败时为空串。
                        source_turn_id=_ac_event_id,
                    )
            except Exception as _commit_exc:  # noqa: BLE001 —— fail-open
                logger.warning("[agent_core][step=commitment_extract_skipped] %s", _commit_exc)
            # 2026-10-27 话题状态机 Q3/Q4：发送成功才消费旧计划，并保存本次
            # 决定的下一步（wait=0 → 下一次决策即可见）。投递失败分支不消费、
            # 不覆盖旧计划（保留到 TTL，见下方 else）。
            try:
                _thread = ThreadState(str(user_key), char_id)
                _thread.take_plan(now=now_utc, consume=True)
                _thread.save_plan(
                    str(decision.get("next_topic") or ""),
                    str(decision.get("next_intent") or ""),
                    wait_minutes=0,
                    planned_at=now_utc,
                )
                # 2026-11-21：本轮若消费的是一个同话题计划，说明这条主动消息
                # 是「追问」；投递成功才记账（失败用户没看到，不能消耗额度）。
                # 2026-11-22 M11：无计划路径同样记账——键取本轮正文锚点
                # （_effective_topic，见上方判定处），同话题换说法复提也命中
                # 同一行；用户任何一轮发言会在 update_after_turn 里清零。
                if _effective_topic:
                    _thread.note_followup(_effective_topic, now=now_utc)
            except Exception as _plan_err:  # noqa: BLE001
                logger.debug("消费/保存计划失败（忽略）user=%s: %s", user_key, _plan_err)
            # 复提记账（2026-11-07 对抗验收残余缺口②）：本轮决策注入了 parked
            # 候选且投递成功 → 逐条 count+1 并记 last_recalled_at；用户不回应时
            # 冷却升级闸（2 次翻倍 / 4 次四倍）才能逐轮拉长复提间隔，堵住
            # 「无回应话题每 ≥6h 周期性合法复提、机制上无次数上限」。投递失败
            # 不记账（用户没看到，话题应保持可复提）。
            if _recall.items:
                try:
                    _thread = ThreadState(str(user_key), char_id)
                    for _item in _recall.items:
                        _thread.mark_recalled(
                            str(_item.get("topic_id") or ""),
                            now=now_utc,
                        )
                except Exception as _recall_err:  # noqa: BLE001
                    logger.debug("复提记账失败（忽略）user=%s: %s", user_key, _recall_err)
            if eng is not None and hasattr(eng, "commit_sent"):
                # 注意：模块顶部已导入 contextlib。此处**禁止**再写函数内局部导入
                # —— 局部导入会让该名在整个函数作用域被视为局部，任何在它
                # 之前的引用都会 UnboundLocalError（2026-09-22 块D 引入上方
                # contextlib.suppress 到接地解析时即刻踩中）。
                with contextlib.suppress(Exception):
                    eng.commit_sent(
                        {
                            "message": message,
                            "type": "llm_proactive",
                            "reason": decision.get("reason") or "",
                        }
                    )
            append_proactive_event(
                session_key=user_key,
                sent=True,
                message=message,
                reason=str(decision.get("reason") or ""),
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )
            logger.info("proactive LLM delivered user=%s %s", user_key, message[:40])
            _cleared = self._clear_deliver_failure(str(user_key))
            if _cleared:
                # 块E：成功送达清零退避/熔断（仅当确实有存量时落盘）
                self._persist_throttle_ledger()
        else:
            # L11（2026-11-22）：内容质量拦截（守卫剥空/judge 内容拒绝）不是
            # 通道故障——不计入熔断阶梯（否则连续 5 次守卫拦截即开 30 分钟起
            # 翻倍的投递熔断，把好线路误判成死线路），单独记账让运维能分辨
            # 「线路死」与「内容被拦」。计划不消费（与投递失败同口径，
            # 保留到 TTL），也不动退避/熔断账本。
            # 复核新发现（2026-11-22）：judge_unavailable（judge 供应商故障）
            # 刻意**不**进本豁免面——它属通道侧不可用，落入下方 P1-22 退避
            # 阶梯（否则 judge 挂掉期间零投递且无熔断兜底，白烧决策 LLM）。
            if _deliver_outcome in _CONTENT_REJECT_OUTCOMES:
                append_proactive_event(
                    session_key=user_key,
                    sent=False,
                    reason=_deliver_outcome,
                    message=message[:80],
                    character_id=char_id,
                )
                logger.info(
                    "proactive 内容拦截（不计熔断）user=%s outcome=%s",
                    user_key, _deliver_outcome,
                )
                return
            # P1-22：投递失败指数退避（5m→15m→45m→2h 封顶），成功送达即清零。
            # 旧实现失败侧无任何 backoff：不可达用户每 5 分钟「生成→失败→再生成」，
            # 一天 288 次 LLM 零投递（v1.13 把记账移到投递后是对的，但没补退避）。
            # 2026-11-21：计数/退避/熔断时刻在同一临界区内一次算好（A2 纪律），
            # 连续失败达阈值后由 `_deliver_circuit_active` 在决策前拦截。
            fails, backoff_min = self._register_deliver_failure(str(user_key))
            # 块E：退避阶梯与下一次可试时刻一并落盘 —— 重启不重置阶梯，
            # 否则 5m 永远重新开始、永远升不到 120m 封顶。
            self._persist_throttle_ledger()
            logger.info(
                "proactive 投递失败 user=%s 连续第%d次 → 退避 %d 分钟",
                user_key, fails, backoff_min,
            )
            # 失败分类入账（2026-10-17 批）：窗口拒收/通道掉线/其他异常是三
            # 种病——生产实证连续 11 次失败全是「平台窗口拒收」，账本此前
            # 只写 backoff 看不出病型（_last_deliver_error 由 _send_targeted
            # 失败分支写入；分类真源=_classify_deliver_error）。
            # A3（2026-11-10）：优先读 per-session 镜像（pop 即消费）——并发下
            # 标量刚被别的线程（祝福线/别的用户）覆写会把他人错误类串进本
            # 账本事件；镜像 miss（旧替身只写标量，test_proactive_user_scope
            # 契约）回落旧标量，行为兼容。
            _err_raw = str(
                getattr(self, "_last_deliver_errors", {}).pop(str(user_key), "") or ""
            )
            if not _err_raw:
                _err_raw = str(getattr(self, "_last_deliver_error", "") or "")
            _err_class = _classify_deliver_error(_err_raw)
            append_proactive_event(
                session_key=user_key,
                sent=False,
                reason=f"deliver_failed_backoff_{backoff_min}m{_err_class}",
                message=message[:80],
                wait_minutes=decision.get("wait_minutes"),
                character_id=char_id,
            )

    def set_delivery_loop(self, getter: Callable[[], Any]) -> None:
        """P1-23：装配层注入「通道资产所属事件循环」的 getter（如 ws 线程 loop）。

        调度任务跑在 APScheduler worker 线程；WebSocketServer 的连接与
        asyncio.Lock 属另一条循环。旧实现直接 asyncio.run 在新循环里 await
        这些资产 = 跨循环未定义行为：轻则误判未送达，重则 future 永不
        resolve、占死 executor worker（ase_check 无 max_instances）。
        """
        self._delivery_loop_getter = getter

    def _run_blocking(self, coro_factory: Callable[[], Any]) -> Any:
        """桥到通道所属循环；无注入时用共享循环。等待确认完成后才允许记账。"""
        loop = None
        if self._delivery_loop_getter is not None:
            with contextlib.suppress(Exception):
                loop = self._delivery_loop_getter()
        if loop is not None and not loop.is_closed():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                fut = asyncio.run_coroutine_threadsafe(coro_factory(), loop)
                return fut.result()
            raise RuntimeError("投递循环与当前运行循环相同，阻塞等待必死锁")
        from utils.async_utils import run_on_shared_loop

        return run_on_shared_loop(coro_factory())

    def _spawn_voice_reconcile(
        self, cid: int, message: str, session_key: str, character_id: str,
    ) -> None:
        """语音回执未确认时的后台对账：晚到 accepted 补写历史与影子账本。

        2026-11-13：``unconfirmed_claimed`` 意味着连接器已认领、可能仍在发送；
        生产者不能回落文字（防双发），但也不能在语音真正送达后不留账。这里
        起 daemon 线程等最终回执（最长 120s），只对 accepted 补写一次。
        """
        if not cid or not session_key:
            return

        def _worker() -> None:
            try:
                from proactive import runtime_plane

                row = runtime_plane.wait_for_receipt(int(cid), timeout=120.0)
            except Exception as e:  # noqa: BLE001
                logger.debug("[主动消息] 语音对账等待失败 cid=%s: %s", cid, e)
                return
            if str((row or {}).get("status") or "") != "accepted":
                return
            try:
                self._record_outbound(
                    message, session_key, character_id=character_id,
                    channel="proactive_voice",
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("[主动消息] 语音对账回写历史失败 cid=%s: %s", cid, e)
            try:
                import hashlib

                from agent_core import events

                dedup = (
                    f"proactive_voice_reconcile:{session_key}:"
                    f"{hashlib.sha256(str(message or '').encode('utf-8')).hexdigest()[:16]}"
                )
                events.record_event(
                    "agent_msg",
                    session_key=session_key,
                    character_id=str(character_id or ""),
                    source="scheduler/voice_reconcile",
                    dedupe_key=dedup,
                    payload={
                        "phase": "proactive_delivered",
                        "channel": "proactive_voice",
                        "text_len": len(str(message or "")),
                        "character_id": str(character_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("[主动消息] 语音对账影子账本失败 cid=%s: %s", cid, e)

        threading.Thread(target=_worker, daemon=True, name="voice-reconcile").start()

    def _recent_assistant_texts_for_guard(
        self, session_key: str | None, character_id: str | None = None,
    ) -> list[str] | None:
        """取该会话最近 assistant 正文，供出站终审守卫的历史重复闸使用。

        2026-11-21 出站质量批扩面：此前 ``recent_assistant_messages`` 只覆盖
        聊天主链（orchestrator），主动线（决策/手动/祝福三线共用的 ``_deliver``
        入口）不传 → 模板句去重/历史重复闸在主动线失效。这里复用决策线同款
        历史读取路径（``memory.get_chat_context``）+ 主链同款提取器
        （``extract_recent_assistant_messages``）。**fail-open**：memory 缺位 /
        读库失败 / 无会话键 / 无 assistant 行一律返回 None，守卫按缺省行为放行
        ——历史读不到不能把主动线打哑。
        """
        key = str(session_key or "").strip()
        if not key:
            return None
        try:
            memory = self._resolve_memory()
            getter = getattr(memory, "get_chat_context", None)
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
                "主动线终审守卫历史读取失败（fail-open）session=%s: %s", key, exc,
            )
            return None

    def _pop_deliver_outcome(self, session_key: str | None) -> str:
        """取走该会话最近一次 ``_deliver`` 的结果标注（L11，2026-11-22）。

        A3 镜像纪律：pop 即消费；缺省/未标注返回空串（调用方按真实投递
        失败处理）。``_CONTENT_REJECT_OUTCOMES`` 内的值走内容拦截豁免面，
        ``judge_unavailable`` 按投递失败计入退避阶梯。
        """
        outcomes = getattr(self, "_last_deliver_outcomes", None)
        if not isinstance(outcomes, dict):
            return ""
        return str(outcomes.pop(str(session_key or ""), "") or "")

    def _deliver(
        self, message: str, session_key: str | None = None, character_id: str | None = None,
        quiet_hours: tuple[int, int] | None = None, *, voice: bool = False,
        channel: str = "",
    ) -> bool:
        """投递主动消息。session_key 非空时**定向**到该会话，否则广播（旧路径）。

        D13 同意门禁：定向会话的归属账号未同意/已撤回/旧版本时停发
        （返回 False，调用方按 skip 处理，不扣配额、不写送达）。

        🔴 2026-09-22 二次根治：异常分支曾回落 `self._send(message)`（生产 =
        `logger.info` 包装的纯日志通道，见 `_LOG_ONLY_CHANNELS` 的告诫），
        随后 `_record_outbound` + `return True` —— **从未发出的消息被记成
        「已送达」**：扣配额、写冷却、置位场景标记、并把这句写进对话历史
        （下轮 prompt 里出现她"说过"但从没说过的话 = 自问自答）。
        现异常一律返回 False（`_send_targeted` 自身已用返回值表达失败，
        `_run_blocking` 的异常属基础设施故障，同样不能算送达），
        由调用方走失败退避；记账只由「投递成功」触发。

        2026-10-14 对抗验收执行位矩阵：三条 LLM 生成→投递路径（决策线 :1381 已
        在调用方接守卫、手动发送线、重要日期祝福线）统一由本入口兜底终审——
        决策线在上游已守卫（去重闸需要守卫后内容），手动/祝福线在此被覆盖。

        ``channel``（keyword-only）只影响送达后的历史归属（``_record_outbound``）：
        日期祝福线传 ``important_date``、控制台自测传 ``manual``，决策线缺省沿用
        ``proactive`` / ``proactive_voice``。显式渠道优先于 voice 推导。
        """
        from utils.prompt_sanitize import terminal_reply_guard

        # L11（2026-11-22）：每次投递先清该会话的结果标注——只有本次调用
        # 设置的标注才允许被调用方读到（防手动/祝福线的旧标注串进决策线）。
        _outcomes = getattr(self, "_last_deliver_outcomes", None)
        if not isinstance(_outcomes, dict):
            _outcomes = self._last_deliver_outcomes = {}
        _outcomes.pop(str(session_key or ""), None)

        # 2026-10-15 称呼根治批：守卫扩面第三类（非法称呼呼语剥除）需会话上下文
        # ——decision/手动/祝福三条主动线全经本入口，此处统一传参即全覆盖
        # （session_key/character_id 均可能为 None，按守卫契约归一为空串）。
        # 2026-10-21 FIX-1：补 reply_mode —— 本入口是手动/祝福线的唯一兜底，
        # 不传则沉浸式括号动作（含上游已剥一次的决策线之外的路径）原样出站。
        # 2026-10-21 R7 / D-C 2026-11-08：模式跟随「会话 × 角色」快照；
        # session_key 为空（广播/手动线）→ 回落全局默认，与旧行为一致。
        # 2026-11-21 出站质量批扩面：透传该会话最近 assistant 正文，历史
        # 重复闸/模板句去重在主动线生效（取不到时 None=守卫 fail-open）。
        guarded = terminal_reply_guard(
            message,
            user_msg="",
            character_name="",
            session_key=str(session_key or ""),
            character_id=str(character_id or ""),
            reply_mode=read_reply_mode(
                str(session_key or "") or None, str(character_id or "") or None,
            ),
            recent_assistant_messages=self._recent_assistant_texts_for_guard(
                session_key, character_id,
            ),
        )
        if not guarded:
            logger.warning("[主动消息] 终审守卫拦截（哨兵/退化回复），不投递")
            # L11：标注「内容质量拦截」，调用方不计投递熔断阶梯、单独记账。
            _outcomes[str(session_key or "")] = "guard_intercepted"
            return False
        message = guarded
        # 2026-10-27 Q3：post-draft judge（只判发/不发，fail-closed）。
        # 决策线在投递前已把最近 5 条对话摘要放入 `_judge_recent`；手动/祝福线
        # 没有决策上下文 → 只凭正文 + 时间判定。judge 不可用一律不投递。
        recent_for_judge = []
        try:
            _stash = getattr(self, "_judge_recent", None)
            if isinstance(_stash, dict):
                # A2：pop 与决策线 stash/裁剪跨线程（本方法有 4 个调用方跨 3 类
                # 线程：tick worker / 手动 API / 祝福 job / 提醒 job），同锁互斥
                with self._ledger_scope():
                    recent_for_judge = _stash.pop(str(session_key or ""), []) or []
        except Exception:  # noqa: BLE001
            recent_for_judge = []
        # 2026-10-27 Q3：parked 复提的「更早聊过的话题」由决策线 stash；
        # 手动/祝福线没有该键 → 空串，judge 行为与旧版完全一致。
        topic_context = ""
        try:
            _topic_stash = getattr(self, "_judge_topic", None)
            if isinstance(_topic_stash, dict):
                with self._ledger_scope():
                    topic_context = str(_topic_stash.pop(str(session_key or ""), "") or "")
        except Exception:  # noqa: BLE001
            topic_context = ""
        try:
            from proactive.post_draft_judge import judge_proactive_message

            # 2026-10-30 D20：per-user 会话用该会话的静默窗口（与决策闸同源）；
            # 广播/手动线（quiet_hours=None）仍取全局，零行为变更。
            _quiet = quiet_hours
            if _quiet is None:
                try:
                    _quiet = self.get_quiet_hours() if hasattr(self, "get_quiet_hours") else None
                except Exception:  # noqa: BLE001
                    _quiet = None
            # 2026-10-28 复核修复（Q3 第三闸绕过）：judge 的 LLM 必须与
            # `build_topic_recall(judge_available=…)` 的判定同源——provider 为空
            # 但存在按用户 resolver 时（BYOK / 替代装配），旧实现给 judge 传
            # None → `judge_not_configured` 放行，parked 复提绕过第三闸。
            # 这里按会话解析出真实 LLM；解析失败保持 None，由 post_draft_judge
            # 对 topic_context 非空的复提候选 fail-closed（见其 llm is None 分支）。
            judge_llm = getattr(self, "_llm_provider", None)
            if judge_llm is None:
                _resolver = getattr(self, "_session_llm_resolver", None)
                if _resolver is not None:
                    try:
                        judge_llm = _resolver(str(session_key or ""))
                    except Exception as _llm_err:  # noqa: BLE001
                        logger.debug("judge 会话 LLM 解析失败（fail-closed）: %s", _llm_err)
                        judge_llm = None
            verdict = judge_proactive_message(
                message,
                llm=judge_llm,
                recent=recent_for_judge,
                quiet_hours=_quiet,
                session_key=str(session_key or ""),
                topic_context=topic_context,
            )
            if not verdict.allow:
                logger.info(
                    "[主动消息] post-draft judge 拒绝投递 session=%s reason=%s",
                    session_key, verdict.reason,
                )
                if verdict.reason == "judge_unavailable":
                    # 复核新发现（2026-11-22）：judge 供应商故障/超时属通道侧
                    # 不可用，不是内容质量拦截——若并入豁免面，judge 挂掉期间
                    # 每 5 分钟照烧决策 LLM、零投递且无熔断兜底（P1-22 病型
                    # 以新形态复发）。标注为 judge_unavailable（不在
                    # _CONTENT_REJECT_OUTCOMES 内）→ 决策线按投递失败计入
                    # 退避/熔断阶梯。
                    _outcomes[str(session_key or "")] = "judge_unavailable"
                    return False
                # L11：judge 内容拒绝同属内容质量拦截（非通道故障），不计熔断。
                _outcomes[str(session_key or "")] = "judge_rejected"
                return False
        except Exception as e:  # noqa: BLE001
            logger.warning("[主动消息] judge 异常（fail-closed 不投递）: %s", e)
            # L11：judge fail-closed 同样标注为内容拦截（不计熔断阶梯）。
            _outcomes[str(session_key or "")] = "judge_rejected"
            return False
        if session_key:
            from api.consent import outbound_allowed_for_session_sync

            if not outbound_allowed_for_session_sync(str(session_key)):
                logger.info("[主动消息] 账号未同意协议，停发 session=%s", session_key)
                return False
        if session_key:
            current_character = self._resolve_character_id(str(session_key))
            if character_id is not None and character_id != current_character:
                logger.info("主动草稿角色已切换，取消投递 session=%s", session_key)
                return False
            character_id = current_character
        try:
            # voice=False 时不传该 kwarg（旧调用形态；同 quiet_hours 惯例）。
            if quiet_hours is None:
                if voice:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(message, session_key, voice=True)
                        )
                    )
                else:
                    delivered = bool(
                        self._run_blocking(lambda: self._send_targeted(message, session_key))
                    )
            else:
                if voice:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(
                                message, session_key, quiet_hours=quiet_hours, voice=True,
                            )
                        )
                    )
                else:
                    delivered = bool(
                        self._run_blocking(
                            lambda: self._send_targeted(
                                message, session_key, quiet_hours=quiet_hours,
                            )
                        )
                    )
        except Exception as e:  # noqa: BLE001
            logger.error("主动消息投递失败（不记账、不扣配额）: %s", e)
            return False
        if delivered:
            # API 受理后只记录发起发送时的身份，不把已发送文字改归新角色。
            # 2026-11-08：语音轮记 channel=proactive_voice（她是"说"过这句）。
            # 2026-11-12：显式 channel 优先——日期/手动线不再与真实主动同渠道。
            self._record_outbound(
                message, session_key, character_id=character_id,
                channel=channel or ("proactive_voice" if voice else "proactive"),
            )
        return delivered

    @staticmethod
    def _is_wechat_session_key(session_key: str) -> bool:
        """是否微信会话键（判据唯一真源：`utils.session_key`）。

        旧实现在此手写「含 `@im.wechat` **或** 二段式（左段数字）」两套规则，
        与 `reminder_delivery`（只认 `@im.wechat`）、`run_api`（只认二段）
        三处口径互不一致 —— 收敛到单一 owner。生产实测键为
        `N:wxid@im.wechat`（见 utils.session_key docstring 取样）。
        """
        return session_key_mod.is_wechat_key(session_key)

    async def _send_targeted(
        self, message: str, session_key: str | None = None,
        quiet_hours: tuple[int, int] | None = None, *, voice: bool = False,
    ) -> bool:
        # 投递失败分类（2026-10-17 批）：每次尝试先清零，失败分支各自落短因，
        # 供调用方账本分类（deliver_failed_backoff_XXm|<class>）——旧实现失败
        # 只有 warning 日志，账本看不出「窗口拒收」与「通道掉线」是两种病。
        self._last_deliver_error = ""
        # A3（2026-11-10）：per-session 错误镜像与标量同写同清。键 =
        # str(session_key or "")（广播判静默时为空串键，不与任何用户冲突）。
        # 🔴 复位必须同步 pop 镜像：web 通道失败路径（下方 websocket 分支）
        # 既不写标量也不写镜像，若不同步清，同用户上一轮的错误类会泄漏进
        # 本轮分类（R12 钉死）。
        _err_key = str(session_key or "")
        _errors = getattr(self, "_last_deliver_errors", None)
        if _errors is None:  # __new__ stub 兼容（同 _record_model_degraded 先例）
            _errors = self._last_deliver_errors = {}
        _errors.pop(_err_key, None)

        def _mark_deliver_error(reason: str) -> None:
            """A3：标量（既有契约）+ per-session 镜像同写（tick worker 并发下
            A 用户的失败类不再串进 B 用户的账本 reason 后缀，R11 钉死）。"""
            self._last_deliver_error = reason
            _errors[_err_key] = reason

        if quiet_hours is None:
            # 同 `_send_to_all`：无 per-user 窗口时保持旧判据（`_is_quiet_hours`），
            # 不新增对 `self._quiet_hours` 字段的硬依赖。
            blocked = self._is_quiet_hours()
            window = getattr(self, "_quiet_hours", None) or (23, 7)
        else:
            blocked = self._quiet_hours_contains(quiet_hours)
            window = quiet_hours
        if blocked:
            _mark_deliver_error("quiet_hours")
            logger.warning(
                "免打扰时段(%s-%s)：消息未投递（无紧急旁路），内容不计数不扣配额",
                window[0], window[1],
            )
            return False

        if session_key:
            if not self._is_wechat_session_key(session_key):
                # 非微信（web / WS）会话键：**定向**到 websocket 通道。
                # 2026-09-22：旧实现落到 `_send_to_all` 全连接广播——A 的主动
                # 消息/提醒推给所有打开控制台的人（跨用户可见），且「广播成功
                # 即送达」把无归属连接也算进去。现与微信分支同纪律：通道缺失、
                # 旧签名不收 session_key、或 0 送达 → 判失败，绝不降级广播。
                sender = self._channel_instances.get("websocket")
                if sender is not None:
                    try:
                        if asyncio.iscoroutinefunction(sender):
                            await sender(message, session_key=session_key)
                        else:
                            sender(message, session_key=session_key)
                        logger.info("主动消息已定向投递: websocket session=%s", session_key)
                        return True
                    except TypeError as e:
                        logger.warning(
                            "websocket 通道不接受 session_key，定向消息拒绝降级为广播: session=%s %s",
                            session_key, e,
                        )
                        return False
                    except Exception as e:  # noqa: BLE001
                        logger.warning("web 定向投递失败 session=%s: %s", session_key, e)
                        self._channel_instances["websocket"] = None
                logger.warning(
                    "web 会话定向投递未成功（通道不可用），不回退广播: session=%s", session_key
                )
                return False

            # 2026-11-08 用户裁决「让她拥有并且会驱动语音」：决策器判了
            # voice=true 就先试语音条；任何失败（TTS/转码/平台窗口）自动回落
            # 文字——主动消息本身不能因为"想用声音"而丢。
            if voice:
                try:
                    from utils.proactive_voice_delivery import send_proactive_voice

                    _voice_char = ""
                    try:
                        _voice_char = str(self._resolve_character_id(str(session_key or "")) or "")
                    except Exception:  # noqa: BLE001
                        _voice_char = ""
                    v_ok, v_reason, v_cid = await asyncio.to_thread(
                        send_proactive_voice,
                        str(session_key or ""),
                        message,
                        _voice_char,
                    )
                    if v_ok:
                        logger.info(
                            "[主动消息] 语音条已投递 session=%s chars=%d",
                            session_key, len(message),
                        )
                        return True
                    # 2026-11-12 复核修复（D1 超时双发）：回执未确认且行已被
                    # 宿主认领时，语音可能稍后真实发出；此处不得再发文字，
                    # 否则用户先收文字后收同内容语音。
                    if str(v_reason) == "unconfirmed_claimed":
                        logger.warning(
                            "[主动消息] 语音回执未确认且已被认领，跳过文字回落防双发 session=%s",
                            session_key,
                        )
                        # 2026-11-13：后台对账——晚到 accepted 时补写历史/影子账本，
                        # 闭合「用户已收到语音但模型不记得」的窄窗。
                        self._spawn_voice_reconcile(
                            int(v_cid or 0), message, str(session_key or ""), _voice_char,
                        )
                        return False
                    logger.info(
                        "[主动消息] 语音投递失败，回落文字 session=%s reason=%s",
                        session_key, v_reason,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("[主动消息] 语音投递异常，回落文字 session=%s: %s",
                                   session_key, e)

            sender = self._channel_instances.get("wechat")
            if sender is not None:
                try:
                    if asyncio.iscoroutinefunction(sender):
                        await sender(message, session_key=session_key)
                    else:
                        sender(message, session_key=session_key)
                    logger.info("主动消息已定向投递: wechat session=%s", session_key)
                    return True
                except TypeError as e:
                    # P1-21：通道不收 session_key（旧签名）——定向消息**绝不**
                    # 静默转广播（A 的私信发给全员 = 跨用户泄漏），直接判失败。
                    # 旧实现此处回退 sender(message) 广播并记「定向投递成功」。
                    _mark_deliver_error(f"session_key_unsupported: {e}")
                    logger.warning(
                        "wechat 通道不接受 session_key，定向消息拒绝降级为广播: session=%s %s",
                        session_key, e,
                    )
                    return False
                except Exception as e:  # noqa: BLE001
                    _mark_deliver_error(str(e)[:200])
                    logger.warning("定向投递失败 session=%s: %s", session_key, e)
                    self._channel_instances["wechat"] = None
            # P1-21：微信会话键在 wechat 通道缺失/失败时直接返回 False。
            # 旧实现落到 _send_to_all —— instance=None 时整段跳过（微信形态
            # 零送达却继续白烧 LLM），有实例时变跨用户广播 + 记「定向成功」。
            if not self._last_deliver_error:
                _mark_deliver_error("channel_unavailable")
            logger.warning("微信定向投递未成功（通道不可用），不回退广播: session=%s", session_key)
            return False

        # quiet_hours=None 时保持旧调用形态（两个位置参数）——`_send_to_all` 的
        # 既有测试替身按 `(message)` 定义，多传一个 kwarg 会整片打断。
        if quiet_hours is None:
            return await self._send_to_all(message)
        return await self._send_to_all(message, quiet_hours=quiet_hours)

    def _run_memory_curator(self) -> None:
        """AX P2：夜间记忆整理（垃圾归档 / near-dup 合并 / 账本事件）。"""
        try:
            from shisi.agent_plane.curator import run_curator_all_known

            orch = None
            try:
                from api.deps import deps

                orch = getattr(deps, "orch", None)
            except Exception:  # noqa: BLE001
                orch = None
            sm = None
            llm = self._llm_provider
            if orch is not None:
                comps = getattr(orch, "components", None) or {}
                mem = comps.get("memory")
                sm = getattr(mem, "structured_memory", None) or getattr(mem, "_sm", None)
                if llm is None:
                    llm = comps.get("llm")
            if sm is None:
                logger.info("memory curator: structured_memory 不可用，跳过")
                return
            result = run_curator_all_known(sm, llm=llm, llm_resolver=self._session_llm_resolver)
            logger.info("memory curator done: %s", result.get("sessions"))
        except Exception as e:  # noqa: BLE001
            logger.warning("memory curator failed: %s", e)
        # P1-51：账本保留（30 天）——旧实现 event_ledger 只 append 不 prune，
        # chat/tool/profile/web_disabled 全类型常驻 → agent_plane.db 无界增长。
        # 2026-09-22：画像事件（profile_update/correct）是画像唯一写权威，
        # 永久豁免——否则 30 天不活跃用户的画像事件被清，缓存丢失即画像清零。
        try:
            from shisi.agent_plane.event_ledger import (
                EVENT_PROFILE_CORRECT,
                EVENT_PROFILE_UPDATE,
                default_ledger,
            )

            removed = default_ledger().prune(
                retention_days=30,
                preserve_types=(EVENT_PROFILE_UPDATE, EVENT_PROFILE_CORRECT),
            )
            if removed:
                logger.info("event_ledger 保留清理：删除 %d 条 30 天前事件", removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("event_ledger prune failed: %s", e)

    def _run_daily_maintenance(self) -> None:
        """每日维护"""
        # 2026-10-27 话题状态机 Q4：topic_state/thread_plan 7 天 TTL 清理。
        # force=True：即使 enabled=false 也清过期行（避免「启用过再关闭」留残留）；
        # 普通 purge_expired() 在关闭态仍是零 DB 契约。
        try:
            from utils.topic_state import purge_expired

            _removed = purge_expired(force=True)
            if _removed:
                logger.info("话题状态 TTL 清理：删除 %d 条过期行", _removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("话题状态 TTL 清理失败: %s", e)
        # 2026-11-21 数据生命周期：登录会话全局 TTL（user_sessions 过期行）。
        # 同步 SQLite 清理，避免在调度线程里跨事件循环操作 async engine。
        try:
            from api.lifecycle import purge_expired_user_sessions_sync

            _removed = purge_expired_user_sessions_sync()
            if _removed:
                logger.info("过期登录会话清理：删除 %d 行", _removed)
        except Exception as e:  # noqa: BLE001
            logger.warning("过期登录会话清理失败: %s", e)
        if self._daily_maintenance:
            try:
                self._daily_maintenance()
                logger.info("Daily maintenance completed")
            except Exception as e:  # noqa: BLE001
                logger.error("Daily maintenance failed: %s", e)

        # 情感时间衰减 — 审计 item45：打向**每用户存活引擎**（UserManager 真态）
        # + orchestrator 请求级引擎缓存（web 路径主引擎，UserManager 不覆盖）。
        # 2026-09-22：衰减时长改用独立基准 `_hours_since_last_emotion_decay`
        # （旧实现误用距上次 ASE tick 的 ≈5 分钟，衰减实际从未发生）；
        # 同日二次修复：基准落盘 + 缺失回填，见 `_load_last_emotion_decay`。
        try:
            hours = self._hours_since_last_emotion_decay()
            if hours > 0:
                from api.deps import deps as _deps
                user_mgr = getattr(_deps, "gf", None)
                decayed = 0
                if user_mgr is not None and hasattr(user_mgr, "apply_time_decay_all"):
                    decayed += user_mgr.apply_time_decay_all(hours)
                # 🔴 请求级引擎（web 对话路径）此前完全不衰减 —— 只打
                # UserManager 引擎时，web 用户情绪永不冷却（审计 item45 半修）。
                try:
                    orch = getattr(_deps, "orch", None)
                    if orch is not None and hasattr(orch, "apply_request_emotion_decay"):
                        decayed += int(orch.apply_request_emotion_decay(hours) or 0)
                except Exception:  # noqa: BLE001
                    logger.debug("请求级情绪衰减失败（忽略）", exc_info=True)
                # 衰减线性于 hours，成功后推进基准；失败不推进（下次把
                # 未衰减的时长补上，总量守恒）。基准落盘，重启后不丢。
                new_base = datetime.now(tz=timezone.utc)
                self._last_emotion_decay = new_base
                self._persist_last_emotion_decay(new_base)
                logger.info(
                    "情感时间衰减已应用: %.2f 小时，覆盖 %d 个引擎", hours, decayed
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("情感时间衰减任务失败: %s", e)

        # 好感度衰减 — 对所有已记录键（含 user×character）应用每日衰减
        try:
            from api.deps import deps as _deps
            shisi_reg = getattr(_deps, "shisi_reg", None)
            if shisi_reg is not None:
                enhancer = getattr(shisi_reg, "affinity_enhancer", None)
                if enhancer is not None:
                    if hasattr(enhancer, "decay_all"):
                        total_decay = enhancer.decay_all()
                        if total_decay > 0:
                            logger.info("好感度衰减完成 total=%.2f", total_decay)
                    else:
                        character_ids = list(getattr(enhancer, "_values", {}).keys())
                        total_decay = 0.0
                        decayed_count = 0
                        for cid in character_ids:
                            decay = enhancer.apply_decay(cid)
                            if decay > 0:
                                total_decay += decay
                                decayed_count += 1
                        if decayed_count > 0:
                            logger.info(
                                "好感度衰减完成: %d/%d 个角色衰减, 总衰减 %.2f",
                                decayed_count, len(character_ids), total_decay,
                            )
        except Exception as e:  # noqa: BLE001
            logger.warning("好感度衰减任务失败: %s", e)

        # ── 成就每日兜底重算（ADR-0014 第二阶段）──
        try:
            maintained = run_achievement_maintenance()
            if maintained:
                logger.info("成就每日兜底重算完成: %d 个角色", maintained)
        except Exception as e:  # noqa: BLE001
            logger.warning("成就兜底重算任务失败: %s", e)

        # ── 候选 D：重要日期检查（生日/纪念日命中即发祝福） ──
        self._check_important_dates()

    def _check_important_dates(self) -> None:
        """重要日期祝福（生日/纪念日）：LLM 生成、模板兜底、**按会话定向**投递。

        ⚠️ 2026-09-19 修复：原只由 00:05 每日维护调用，恒落在免打扰时段内被
        `_send_to_all()` 静默丢弃——生日/纪念日祝福从未送达过。现由独立的
        每小时任务在静默结束后第一时间补发，当日只发一次。

        ⚠️ 2026-09-22 多用户根治（此前是单用户时代遗存）：
        - 旧实现只查角色级全局日期配置，`_deliver(message)` 不带 session_key
          → 广播给**所有** owner 的全部绑定 peer；dedup 键无用户维度——
          A 的生日发过，同日生日的 B 就被吞掉。
        - 现按用户两路检查：① **用户画像生日**（EventLedger 投影，公历可解析
          形态；农历表述宁缺毋错不发）；② 角色级全局日期（保留既有配置语义），
          但投递逐会话定向、dedup 键带 user_key。
        """
        # 块4（缺陷 D）：祝福口吻的角色名同样要按当前真源解析
        self._refresh_binding_truth()
        if self._is_quiet_hours():
            logger.info(
                "[重要日期] 处于免打扰时段(%02d-%02d)，等待静默结束后补发",
                self._quiet_hours[0], self._quiet_hours[1],
            )
            return
        try:
            from utils.important_dates import check_today, parse_birthday_hint

            now_local_ts = _local_now()
            today_key = f"{now_local_ts:%Y-%m-%d}"
            mmdd = now_local_ts.strftime("%m-%d")
            user_keys = self._collect_ase_user_keys()

            # 全局角色级日期（既有配置语义，逐用户定向化）
            active_id = ""
            try:
                from api.deps import deps as _deps

                cm = getattr(getattr(_deps, "shisi_reg", None), "character_manager", None)
                active_id = (cm.get_active_id() if cm else "") or ""
            except Exception:  # noqa: BLE001
                active_id = ""
            global_hits = check_today(active_id, now_local_ts) if active_id else []

            if not user_keys:
                return
            for user_key in user_keys:
                # ① 用户画像生日（公历 + 农历双通道，2026-09-22 裁决引入农历：
                #    复用既有依赖 lunarcalendar；闰月生日只在真闰月命中）
                birthday_hit = False
                try:
                    from shisi.agent_plane.runtime import project_profile_for
                    from utils.important_dates import (
                        lunar_birthday_matches,
                        parse_birthday_hint,
                    )

                    hint = str((project_profile_for(user_key) or {}).get("birthday") or "")
                    birthday_hit = bool(
                        parse_birthday_hint(hint) == mmdd
                        or lunar_birthday_matches(hint, now_local_ts)
                    )
                except Exception as e:  # noqa: BLE001
                    logger.debug("[重要日期] 画像生日读取失败 user=%s: %s", user_key, e)
                if birthday_hit:
                    self._send_date_wish(
                        user_key, today_key, label="你的生日",
                        kind="birthday", names="你的生日",
                    )
                # ② 全局角色级日期（同人当日只发一条：生日与全局命中并列时合并）
                if global_hits and not birthday_hit:
                    names = "、".join(h.get("name", "") for h in global_hits)
                    kinds = "/".join(sorted({h.get("kind", "custom") for h in global_hits}))
                    self._send_date_wish(
                        user_key, today_key, label=names,
                        kind="birthday" if "birthday" in kinds else "anniversary",
                        names=names,
                    )
        except Exception as e:  # noqa: BLE001
            logger.warning("重要日期检查失败: %s", e)

    def _send_date_wish(self, user_key: str, today_key: str, *,
                        label: str, kind: str, names: str) -> None:
        """向单个会话定向发送一条祝福（当日幂等 + LLM 口吻润色 + 模板兜底）。"""
        dedup_key = f"{today_key}|{user_key}|{label}"
        if dedup_key in self._important_dates_sent:
            return
        char_id = self._resolve_character_id(str(user_key))
        wish = "生日快乐" if kind == "birthday" else "纪念日快乐"
        message = f"今天是个特别的日子（{names}）。{wish}呀！"
        # 生成、发送与记账共用角色快照；不另建一套角色解析规则。
        # 2026-10-15 统一真源：祝福润色与决策线同走完整版人设（旧裁剪版缺
        # 【回复示例】【通用禁令】，祝福口吻曾与角色卡脱钩）。
        try:
            # 2026-11-12 复核修复：Speaker 开时不要再先算一遍 persona_hint——
            # 那会让人设渲染跑两次（一次给旧变量、一次给 Speaker），既浪费又
            # 让「人设源只认一个 owner」在日期线重新分叉。
            system_prompt = ""
            _speaker_on = False
            try:
                from utils.speaker_switches import speaker_reminder_enabled

                _speaker_on = speaker_reminder_enabled()
            except Exception:  # noqa: BLE001
                _speaker_on = False
            if _speaker_on:
                try:
                    from speaker import Speaker, UtteranceIntent

                    # 人设由 Speaker 按 intent.character_id 渲染；base 留空，
                    # 任务指令在 chat_sync 的 query 里。补 user_key 供
                    # 回复模式/沉浸式剥离按「会话 × 角色」快照解析。
                    system_prompt = Speaker().build_system_prompt(
                        UtteranceIntent("important_date", str(user_key), char_id),
                        base="",
                    )
                except Exception as _speaker_exc:  # noqa: BLE001
                    logger.debug(
                        "[重要日期] Speaker 提示词构造失败，回退人设原文: %s",
                        _speaker_exc,
                    )
                    system_prompt = ""
            if not system_prompt:
                from proactive.proactive_context import load_full_persona_hint

                # 开关关闭路径保持 2026-11-12 之前逐字行为：不传 user_key
                # （user_key 透传只属于 Speaker 新路径，见上方 intent）。
                system_prompt = load_full_persona_hint(char_id) or ""
            llm = self._session_llm_resolver(user_key) if self._session_llm_resolver else self._resolve_proactive_llm()
            if llm is not None and hasattr(llm, "chat_sync"):
                polished = llm.chat_sync(
                    query=(
                        f"以角色口吻给对方发一条{'生日' if kind == 'birthday' else '纪念日'}祝福，"
                        f"提到「{names}」，2-3 句话，真挚不说教："
                    ),
                    system_prompt=system_prompt,
                    max_tokens=150, temperature=0.8,
                )
                cleaned = sanitize_message(str(polished or ""))
                if cleaned:
                    message = cleaned
        except Exception as e:  # noqa: BLE001
            logger.debug("[重要日期] LLM 润色失败，用模板: %s", e)

        if char_id != self._resolve_character_id(str(user_key)):
            logger.info("[重要日期] 生成期间角色切换，取消旧草稿 user=%s", user_key)
            return
        # 2026-11-12 B2：日期祝福按「用户 × 角色」生效窗口投递，不再让
        # _send_targeted 回落全局窗口（用户把窗口调窄/调宽都应立即生效）。
        _quiet_window = self._quiet_hours_for_session(str(user_key), char_id)
        logger.info("[重要日期] 命中 %s（user=%s），定向发送祝福", names, user_key)
        if self._deliver(
            message, session_key=user_key, character_id=char_id,
            channel="important_date", quiet_hours=_quiet_window,
        ):
            # 影子账本（B-1，2026-11-11）：只记长度与角色，**不写节日名/人名**
            # （避免把画像数据搬进事件库）。零行为：异常只 debug。
            try:
                from agent_core import events as _ac_events

                # 确定性去重键（B-2，2026-11-11）：目标日期（today_key=YYYY-MM-DD）
                # —— 同一会话同一日重复重试祝福 job 不产生第二行。
                _ac_blessing_dedup = f"proactive_blessing:{user_key}:{today_key}"
                _ac_events.record_event(
                    "agent_msg",
                    session_key=str(user_key),
                    character_id=str(char_id or ""),
                    source="scheduler/blessing",
                    dedupe_key=_ac_blessing_dedup,
                    payload={
                        "phase": "blessing_delivered",
                        "text_len": len(message),
                        "character_id": str(char_id or ""),
                        "turn_id": "",
                    },
                )
            except Exception as _agent_exc:  # noqa: BLE001
                logger.debug("[agent_core][step=hook_blessing_skipped] %s", _agent_exc)
            # A2：add 与 persist 快照的迭代竞态（祝福 job 线程 vs tick worker 的
            # persist）——R10 红测实证 "Set changed size during iteration"，
            # add 落锁后快照恒一致
            with self._ledger_scope():
                self._important_dates_sent.add(dedup_key)
            # 块E：当日幂等记录落盘（否则重启当日重复发同一祝福）
            self._persist_throttle_ledger()
            logger.info("[重要日期] 祝福已送达: %s user=%s", names, user_key)
        else:
            logger.warning(
                "[重要日期] 祝福未送达，将在下一个非静默小时重试: %s user=%s",
                names, user_key,
            )

    def _reset_daily(self) -> None:
        """每日重置"""
        if self.ase and hasattr(self.ase, "reset_daily_count"):
            self.ase.reset_daily_count()
            n = 1
            if hasattr(self.ase, "iter_engines"):
                n = sum(1 for _ in self.ase.iter_engines())
            logger.info("Daily ASE count reset (engines=%d)", n)
        self._save_state()

    def _save_state(self) -> None:
        """持久化ASE引擎状态"""
        if self.ase and hasattr(self.ase, "save_state"):
            try:
                self.ase.save_state()
            except Exception as e:  # noqa: BLE001
                logger.warning("State save failed: %s", e)

    # ── 工具方法 ─────────────────────────────────────────

    def _hours_since_last_emotion_decay(self) -> float:
        """距上次**成功执行**情绪时间衰减的小时数（衰减专用基准）。

        2026-09-22：取代误用作衰减时长的 `_hours_since_last_check`（后者是
        「距上次 ASE tick」，≤5 分钟，导致每日衰减形同关闭）。

        🔴 同日二次修复：首版以 `None` 作哨兵并在 None 时返回 `0.0`，使
        `if hours > 0` 永假 + 赋值语句位于该 if 内 = **永久自我锁死**。
        现基准**必定非 None**（构造时即由 `_load_last_emotion_decay()` 回填），
        故此处只需做差；异常回填零时长亦不会退化为锁死（下次仍有真实差值）。
        """
        if self._last_emotion_decay is None:  # 理论不可达，防御性兜底
            self._last_emotion_decay = self._default_last_emotion_decay()
            return 0.0
        now_utc = datetime.now(tz=timezone.utc)
        base = self._last_emotion_decay
        if base.tzinfo is None:  # 兼容历史 naive 串
            base = base.replace(tzinfo=timezone.utc)
        delta = now_utc - base
        return max(0.0, delta.total_seconds() / 3600)

    @staticmethod
    def _default_last_emotion_decay() -> datetime:
        """无历史基准时的回填值 —— 「昨日维护时刻」（UTC）。

        为什么不回填 `now`：回填 now 会让本次维护 hours=0 → 衰减不执行 →
        （若能再次回填）仍是死循环的另一种形态。回填「昨日维护时刻」使本次
        维护得到 ~24h 的真实时长，衰减立刻生效；且 00:05 每日只跑一次，
        不会重复计。
        """
        now_utc = datetime.now(tz=timezone.utc)
        yesterday = now_utc - timedelta(days=1)
        # 锚定到维护时刻（00:05 本地 = 16:05 UTC 前一日）
        return yesterday.replace(hour=now_utc.hour, minute=now_utc.minute,
                                 second=0, microsecond=0)

    def _load_last_emotion_decay(self) -> datetime:
        """从 `data/scheduler_config.json` 读取衰减基准；缺失/损坏即回填并落盘。"""
        raw = ""
        try:
            data = json_state.read_json(self._CONFIG_PATH, default={}) or {}
            raw = str(data.get("last_emotion_decay") or "")
        except Exception as e:  # noqa: BLE001
            logger.warning("读取情绪衰减基准失败，按默认回填: %s", e)
        if raw:
            try:
                parsed = datetime.fromisoformat(raw)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed
            except ValueError as e:
                logger.warning("情绪衰减基准格式非法（%s），按默认回填: %s", raw, e)
        fallback = self._default_last_emotion_decay()
        self._persist_last_emotion_decay(fallback)
        return fallback

    def _persist_last_emotion_decay(self, value: datetime) -> None:
        """把衰减基准原子落盘（跨进程/重启一致），失败仅告警不阻断。"""
        try:
            def _mutate(data: dict[str, Any]) -> None:
                data["last_emotion_decay"] = value.isoformat()

            json_state.update_json(self._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("持久化情绪衰减基准失败: %s", e)

    # ── 节流账本持久化（块E：重启不再丢失退避/节流状态）──────────

    #: `data/scheduler_config.json` 中承载节流账本的键
    _THROTTLE_KEY = "throttle"

    def _load_throttle_ledger(self) -> None:
        """从 `data/scheduler_config.json` 的 `throttle` 段回填四个账本。

        容错原则：**逐字段独立**解析，任一字段损坏只丢该字段（不整段丢弃），
        更不抛异常 —— 账本属优化型状态，构造期崩掉会让调度器整个起不来。
        数值侧统一做有界钳制（失败计数 ≥0、时间戳有限正数），避免外部改坏
        文件后把退避算成负数/NaN。
        """
        try:
            data = json_state.read_json(self._CONFIG_PATH, default={}) or {}
        except Exception as e:  # noqa: BLE001
            logger.warning("读取节流账本失败（按空账本启动）: %s", e)
            return
        raw = data.get(self._THROTTLE_KEY)
        if not isinstance(raw, dict):
            return

        next_ok = raw.get("llm_proactive_next_ok")
        if isinstance(next_ok, dict):
            loaded: dict[str, float] = {}
            for k, v in next_ok.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded[str(k)] = fv
            self._llm_proactive_next_ok = loaded

        fails = raw.get("deliver_fail_counts")
        if isinstance(fails, dict):
            loaded_f: dict[str, int] = {}
            for k, v in fails.items():
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    continue
                if iv > 0:
                    loaded_f[str(k)] = iv
            self._deliver_fail_counts = loaded_f

        # A4 ③：退避盖章 sidecar 回填（2026-11-10 N 规模批）。缺该字段
        # （旧版落盘）→ 不回填 = 永不驱逐（P1-22：不可达用户退避阶梯跨重启
        # 保留，宁可不驱逐也不错杀）。
        seen_ts = raw.get("deliver_fail_counts_ts")
        if isinstance(seen_ts, dict):
            loaded_seen: dict[str, float] = {}
            for k, v in seen_ts.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded_seen[str(k)] = fv
            self._deliver_fail_seen = loaded_seen

        disabled = raw.get("disabled_event_day")
        if isinstance(disabled, dict):
            self._disabled_event_day = {
                str(k): str(v) for k, v in disabled.items() if str(v or "")
            }

        wait_day = raw.get("wait_window_event_day")
        if isinstance(wait_day, dict):
            self._wait_window_event_day = {
                str(k): str(v) for k, v in wait_day.items() if str(v or "")
            }

        quiet_day = raw.get("quiet_event_day")
        if isinstance(quiet_day, dict):
            self._quiet_event_day = {
                str(k): str(v) for k, v in quiet_day.items() if str(v or "")
            }

        degraded_day = raw.get("model_degraded_event_day")
        if isinstance(degraded_day, dict):
            self._model_degraded_event_day = {
                str(k): str(v) for k, v in degraded_day.items() if str(v or "")
            }

        gate_skip_day = raw.get("gate_skip_event_day")
        if isinstance(gate_skip_day, dict):
            self._gate_skip_event_day = {
                str(k): str(v) for k, v in gate_skip_day.items() if str(v or "")
            }

        sent = raw.get("important_dates_sent")
        if isinstance(sent, list):
            self._important_dates_sent = {str(x) for x in sent if str(x or "")}

        # 2026-11-21 主动线治理批：投递熔断跨重启保留（否则重启即重新烧
        # 决策，死会话永远在「重启后试一次」的循环里）。
        circuit = raw.get("deliver_circuit_open")
        if isinstance(circuit, dict):
            loaded_circuit: dict[str, float] = {}
            for k, v in circuit.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 0:
                    loaded_circuit[str(k)] = fv
            self._deliver_circuit_open = loaded_circuit

    def _ledger_snapshot(self) -> dict[str, Any]:
        """A2：取全部账本的一致性快照（**调用方须已持 `_ledger_scope()`**）。

        🔴 锁序禁令：本方法必须在 `_ledger_lock` 内被调用，且内部不得触碰
        `update_json`/flock——persist 的结构是「锁内快照 → 锁外 flock 写盘」，
        交叉获取即死锁。快照完成后 flock 写盘期间另一线程的写点不再竞争迭代
        （R10 红测：现行 254/300 次 "Set/Dict changed size during iteration"
        告警 → 锁内快照后 0）。快照与写盘之间仍可能有并发写未被本盘收进
        ——内存为准、下次 persist 自愈（残余为瞬时陈旧，非崩溃、非丢失）。
        """
        return {
            "llm_proactive_next_ok": {
                k: float(v) for k, v in self._llm_proactive_next_ok.items()
            },
            "deliver_fail_counts": {
                k: int(v) for k, v in self._deliver_fail_counts.items()
            },
            # A4 ③：退避盖章 sidecar（缺 `_deliver_fail_seen` 属性的 __new__
            # stub → 空段；load 侧缺该字段=不驱逐）
            "deliver_fail_counts_ts": {
                k: float(v) for k, v in getattr(self, "_deliver_fail_seen", {}).items()
            },
            # 2026-11-21 主动线治理批：投递熔断半开时刻（跨重启）
            "deliver_circuit_open": {
                k: float(v) for k, v in getattr(self, "_deliver_circuit_open", {}).items()
            },
            "disabled_event_day": dict(self._disabled_event_day),
            # skip 账本治理（2026-10-12）：等待窗/静默闸的每日去重键
            "wait_window_event_day": dict(self._wait_window_event_day),
            "quiet_event_day": dict(self._quiet_event_day),
            # 模型闸（2026-10-15）：getattr 防御——既有测试以 __new__ 构造
            # stub 且只补部分账本属性，真实实例 __init__ 必然有该键。
            "model_degraded_event_day": dict(getattr(self, "_model_degraded_event_day", {})),
            # 确定性节奏闸每日降噪账本（2026-10-17）：键为 "user|reason"，
            # 与模型闸同 getattr 防御。
            "gate_skip_event_day": dict(getattr(self, "_gate_skip_event_day", {})),
            # 只保留最近 7 天（防无界增长；口径与 dedup_key 的日期前缀一致）
            "important_dates_sent": sorted(self._important_dates_sent)[-200:],
        }

    def _persist_throttle_ledger(self) -> None:
        """把全部账本原子落盘；失败仅告警不阻断（内存态仍然生效）。

        只在**账本真的变化**时调用（见各处调用点注释）——本函数每次都全量覆写
        该段，若挂到热路径上会造成无谓的磁盘写。

        A2（2026-11-10）：并发化后快照必须在 `_ledger_lock` 内取（迭代真实
        容器与写点/祝福线 add 竞争会炸），flock 写盘在锁外（🔴 锁序禁令：
        `_ledger_lock` 与 flock 禁止交叉获取）。`__new__` stub 缺锁属性时
        （getattr 防御，同 `_record_model_degraded` 先例）退化为无锁快照
        （stub 场景单线程，语义不变）。
        """
        try:
            lock = getattr(self, "_ledger_lock", None)
            if lock is not None:
                with lock:
                    snapshot = self._ledger_snapshot()
            else:
                snapshot = self._ledger_snapshot()

            def _mutate(data: dict[str, Any]) -> None:
                # A2：闭包只读锁内取好的快照（不迭代真实账本容器）
                data[self._THROTTLE_KEY] = snapshot

            json_state.update_json(self._CONFIG_PATH, _mutate)
        except Exception as e:  # noqa: BLE001
            logger.warning("持久化节流账本失败（内存态仍生效）: %s", e)

    def purge_throttle_for(self, owner_id: int, session_keys: list[str] | None = None) -> int:
        """账号生命周期（W9）：清除该账号在节流账本（五个字典账本+日期集）中的条目。

        键形态在本 owner 内解析：``llm_proactive_next_ok`` /
        ``deliver_fail_counts`` / ``disabled_event_day`` / ``wait_window_event_day``
        / ``quiet_event_day`` / ``model_degraded_event_day``（2026-10-15 模型闸）
        以会话键（或裸 uid 历史键）为键，按 owner 段精确
        判定；``important_dates_sent`` 的条目是 ``"{date}|{user_key}|{label}"``，
        按中段 user_key 匹配。内存账本与跨 worker 配置文件同步清理，防止下次
        _persist 把已删账号的条目复活。返回移除的条目总数。
        """
        uid = int(owner_id)
        explicit = {str(k) for k in (session_keys or []) if str(k)} | {str(uid)}

        def _owned(key: str) -> bool:
            if key in explicit:
                return True
            return session_key_mod.owner_of(key) == uid

        def _dedup_user_key(entry: str) -> str:
            # "{date}|{user_key}|{label}" 幂等条目 → 第二段 user_key（会话键），
            # 归属判定随后统一走 utils.session_key 唯一真源
            return entry.partition("|")[2].partition("|")[0]

        removed = 0
        # A2（2026-11-10）：六账本迭代 + pop 在 `_ledger_lock` 内一次完成——
        # 本方法跑在 W9 账号生命周期 API 线程，与 tick worker 的写点/persist
        # 快照跨线程；锁内无 IO（_owned 纯函数、list() 预拷贝），persist 在
        # 锁外调用（锁序纪律）。
        with self._ledger_scope():
            for ledger in (
                self._llm_proactive_next_ok,
                self._deliver_fail_counts,
                self._disabled_event_day,
                # skip 账本治理（2026-10-12）新增的每日去重账本：漏这里会让已删
                # 账号条目残留并随 _persist 复活（与上方 docstring 的自设纪律一致）
                self._wait_window_event_day,
                self._quiet_event_day,
                # 模型闸（2026-10-15）新增每日去重账本：漏这里会让已删账号条目
                # 残留并随 _persist 复活；getattr 防御见 _persist_throttle_ledger 注。
                getattr(self, "_model_degraded_event_day", {}),
            ):
                victims = [k for k in list(ledger) if _owned(str(k))]
                for k in victims:
                    ledger.pop(k, None)
                    removed += 1
            # 确定性闸每日降噪账本（2026-10-17）：键形为 "{user_key}|{reason}"，
            # 归属判定须先剥 reason 尾段再走 _owned（直接整键过 owner_of 会把
            # "|unanswered_limit" 当成键的一部分误判）。
            gate_skip_map = getattr(self, "_gate_skip_event_day", None)
            if isinstance(gate_skip_map, dict):
                victims = [
                    k for k in list(gate_skip_map)
                    if _owned(str(k).rpartition("|")[0])
                ]
                for k in victims:
                    gate_skip_map.pop(k, None)
                    removed += 1
            # A4 ③：盖章 sidecar 与 fail_counts 同键成对清（漏了会随 _persist
            # 复活一枚无计数孤儿章；孤儿章无害但留脏）
            seen = getattr(self, "_deliver_fail_seen", None)
            if isinstance(seen, dict):
                for k in [k for k in list(seen) if _owned(str(k))]:
                    seen.pop(k, None)
            # 2026-11-21：投递熔断同样按 owner 清（漏了会让已删账号的熔断
            # 条目随 _persist 复活，白占账本）。
            circuit = getattr(self, "_deliver_circuit_open", None)
            if isinstance(circuit, dict):
                for k in [k for k in list(circuit) if _owned(str(k))]:
                    circuit.pop(k, None)
                    removed += 1
            date_victims = [
                x for x in list(self._important_dates_sent)
                if _owned(_dedup_user_key(str(x)))
            ]
            for x in date_victims:
                self._important_dates_sent.discard(x)
                removed += 1
        if removed:
            self._persist_throttle_ledger()
        return removed

    def get_jobs(self) -> list[dict[str, Any]]:
        """获取所有任务状态"""
        if not self._scheduler:
            return []

        jobs = []
        for job in self._scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run": str(job.next_run_time) if job.next_run_time else None,
            })
        return jobs

    def _health_check_channels(self) -> None:
        """检查并重连失效通道

        修复：factory() 返回 None 时不算重连成功（如 wechat connector 尚未注入），
        避免每分钟刷"通道已重连"的虚假日志。
        """
        for name in list(self._channel_instances.keys()):
            if self._channel_instances.get(name) is None:
                factory = self._channels.get(name)
                if factory:
                    try:
                        instance = factory()
                        if instance is not None:
                            self._channel_instances[name] = instance
                            logger.info("通道已重连: %s", name)
                        else:
                            logger.debug("通道 %s 暂未就绪，等待依赖注入", name)
                    except Exception as e:
                        logger.debug("通道重连失败: %s - %s", name, e)

    def health_check(self) -> dict:
        """健康检查

        ⚠️ 缺陷 A：``running`` 只证明**本进程**的 APScheduler 对象还活着；
        驻留运行时的真实判据是控制面心跳（谁跑过 job 谁续拍，跨进程可读）。
        两者并报，僵尸运行时（进程在、job 不再触发）才看得见。
        """
        result = {
            "running": self._scheduler is not None and self._scheduler.running,
            "apscheduler_available": HAS_APSCHEDULER,
            "jobs": len(self.get_jobs()) if self._scheduler else 0,
        }
        rp = self._plane()
        beat: dict = {"holder": "", "age_seconds": None, "alive": False}
        if rp is not None:
            with contextlib.suppress(Exception):
                beat = rp.runtime_status("scheduler")
        result["beat_alive"] = bool(beat.get("alive"))
        result["beat_holder"] = str(beat.get("holder") or "")
        result["beat_age_seconds"] = beat.get("age_seconds")
        return result
