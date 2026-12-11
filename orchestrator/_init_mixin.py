"""OptimizedOrchestrator 初始化阶段 — Mixin。

将原 ``initialize`` 方法（327 行）按自然注释块边界拆分为 11 个 _init_* 阶段，
便于阅读、定位与局部失败排查。所有阶段通过 ``self.components`` 共享状态，
与原实现语义完全一致；不引入新的抽象层或兼容垫片。

调用顺序由 ``initialize`` 编排，外部不应直接调用本 Mixin 的 _init_* 方法。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from context.world_info_provider import WorldInfoProvider
from llm_provider import get_llm
from my_character.emotion_engine import EmotionEngine
from observability.config_manager import ConfigManager
from observability.health import health_checker
from security.content_safety import ContentSafetyFilter
from security.encryption import EncryptionManager
from security.pii_anonymizer import PIIAnonymizer
from security.prompt_injection import PromptInjectionDetector
from shisi.application.knowledge_service import ShisiKnowledgeAdapter
from shisi.application.memory_service import ShisiMemoryService
from shisi.application.persona_service import PersonaService
from tools.base_tool import ToolDispatcher, ToolRegistry
from tools.builtin.calendar_tool import CalculatorTool, CalendarTool
from tools.builtin.character_crawler_tool import CharacterCrawlerTool
from tools.builtin.extra_tools import ImageGenTool, MemoryTool, SchedulerTool, WebSummaryTool
from tools.builtin.reminder_tool import (
    CalendarQueryTool,
    ReminderManageTool,
    ReminderTool,
)
from tools.builtin.search_tool import SearchTool
from tools.builtin.time_awareness_tool import TimeAwarenessTool
from tools.builtin.weather_tool import WeatherTool

logger = logging.getLogger("orchestrator.optimized")

# 复用主模块的 project_root，避免路径计算分叉
_project_root = Path(__file__).resolve().parent.parent


class _InitPhasesMixin:
    """``OptimizedOrchestrator.initialize`` 的阶段化拆分。

    依赖主类在 ``__init__`` 中初始化的 ``self.components`` / ``self._initialized``
    以及 ``self._run_async`` 静态方法。不持有自身状态。
    """

    # NOTE: 类型注解使用 Any 避免与主类循环依赖；运行期为 OptimizedOrchestrator 实例。
    components: dict[str, Any]
    _initialized: bool
    _run_async: Any  # 静态方法，由主类提供

    def initialize(self, config_dir: str = "config",
                   fusion_cfg: dict | None = None) -> bool:
        if self._initialized:
            return True

        # 开关一致性校验（B-2，2026-11-11）：--no-api 入口不走 create_api_app，
        # 本方法是两条入口的共同启动点，且必须早于 scheduler.start() —— 账本
        # 关着而主动线上收开着时，这里给出唯一的降级判定与 ERROR 留痕。
        # 实现唯一 owner = utils.speaker_switches（app_factory 调同一函数）；
        # 纯读环境变量、幂等，异常一律 fail-open，不得阻止启动。
        try:
            from utils.speaker_switches import validate_speaker_switches

            logger.info("启动开关校验: %s", validate_speaker_switches())
        except Exception as exc:  # noqa: BLE001 —— 配置校验不得阻塞启动
            logger.warning("启动开关校验失败（忽略）: %s", exc)

        fusion_cfg = fusion_cfg or {}
        logger.info("[初始化] 启动并行组件初始化 (fast 模式)...")
        start_time = time.perf_counter()

        try:
            self._init_core(config_dir)
            cfg = self.components["config"].config

            self._init_emotion_persona_tone(cfg, fusion_cfg, config_dir)
            self._init_memory_and_rag(cfg, fusion_cfg)
            self._init_world_info(cfg)
            # 6b 项9⑤：角色卡挂线删除——其注册的 components 键全仓零读者
            # （卡片真源是 persona_service._load_character_card 直接读
            # config/characters），详见 docs/DELETION_LOG.md
            self._init_voice(cfg, fusion_cfg)
            # memory_ext 整包删除（2026-09-28 历遍批）：W4-G 停用后全仓零消费者，
            # mem0 兼容 Chroma 第二记忆真源已整删，详见 docs/DELETION_LOG.md
            self._init_persona_extractor(fusion_cfg)
            self._init_vault(fusion_cfg)
            self._init_multimodal(cfg, fusion_cfg)

            self._initialized = True
            init_time = time.perf_counter() - start_time
            logger.info("[初始化] 完成, 耗时 %.2fs", init_time)
            return True

        except Exception as e:  # noqa: BLE001
            logger.error("[初始化] 失败: %s", e)
            return False

    # ─────────────────────────────────────────────────────────────
    #  阶段 1: Config / 可观测性 / 安全 / LLM
    # ─────────────────────────────────────────────────────────────
    def _init_core(self, config_dir: str) -> None:
        self.components["config"] = ConfigManager(config_dir=config_dir)
        self.components["health"] = health_checker

        cfg = self.components["config"].config
        self.components["safety"] = ContentSafetyFilter(
            enabled=cfg.safety.input_filter_enabled
        )
        self.components["pii"] = PIIAnonymizer(
            enabled=cfg.safety.pii_anonymizer_enabled
        )
        # EncryptionManager：full 模式历史能力，统一收纳到 _init_core 避免重复初始化
        self.components["encryption"] = EncryptionManager(
            key_env=cfg.safety.encryption_key_env,
            enabled=cfg.safety.encryption_enabled,
        )
        self.components["injection"] = PromptInjectionDetector(
            enabled=cfg.safety.prompt_injection_detection
        )

        self.components["llm"] = get_llm(
            provider=cfg.llm.provider,
            models_config=cfg.llm.models_priority,
            config=cfg.llm,
        )

        self.components["safety"].llm_gateway = self.components["llm"]
        self.components["injection"].llm_gateway = self.components["llm"]

    # ─────────────────────────────────────────────────────────────
    #  阶段 2: Emotion / Persona / Tone
    # ─────────────────────────────────────────────────────────────
    def _init_emotion_persona_tone(self, cfg: Any, fusion_cfg: dict, config_dir: str) -> None:
        emotion_fusion = fusion_cfg.get("emotion", {})
        blend_ratio = emotion_fusion.get("blend_ratio", cfg.emotion.continuity_blend_ratio)
        classifier_timeout_ms = emotion_fusion.get(
            "classifier_timeout_ms", cfg.emotion.llm_classifier_timeout_ms
        )
        classifier_mode = emotion_fusion.get("classifier_mode", "hybrid")

        from my_character.character_config import ConfigLoader
        config_loader = ConfigLoader(config_dir=config_dir)

        # 6b 项9③：emotion.yaml 过去只被 PersonaEngine 自建兜底的 EmotionEngine
        # 消费（生产注入外部引擎，该路径永不执行）→ 生产引擎的衰减/好感度
        # 参数从未读过配置文件。此处显式传入。
        self.components["emotion"] = EmotionEngine(
            config=config_loader.load_emotion(),
            llm_gateway=self.components["llm"],
            use_llm=cfg.emotion.use_llm_classifier,
            blend_ratio=blend_ratio,
            classifier_timeout_ms=classifier_timeout_ms,
            classifier_mode=classifier_mode,
        )

        persona_fusion = fusion_cfg.get("persona", {})
        anchor_verification = persona_fusion.get("anchor_verification_enabled", True)
        self.components["persona"] = PersonaService(
            config_loader=config_loader,
            llm_gateway=self.components["llm"],
            emotion_engine=self.components["emotion"],
            anchor_verification_enabled=anchor_verification,
        )
        # W9（D6/D12）：编排侧 ToneMimic 控制链删除——生产聊天链对
        # components["tone"] 零读取（检索/人设风格层均不消费），唯一在用消费者
        # training_routes 自带按需构造回退；启动期 Chroma/ONNX 装载纯属浪费。

    # ─────────────────────────────────────────────────────────────
    #  阶段 3: Memory / ASE / Scheduler / Tools / RAG
    # ─────────────────────────────────────────────────────────────
    def _init_memory_and_rag(self, cfg: Any, fusion_cfg: dict) -> None:
        memory_fusion = fusion_cfg.get("memory", {})
        # Shisi 适配层是唯一对外接口；其内部按需懒加载 VectorMemory / StructuredMemory。
        self.components["memory"] = ShisiMemoryService(
            chroma_path=str(_project_root / "data" / "chroma_db"),
            db_path=str(_project_root / "data" / "sqlite.db"),
            llm_gateway=self.components["llm"],
            working_limit=cfg.memory.working_memory_limit,
            retrieval_timeout=cfg.memory.retrieval_timeout_seconds,
            forgetting_model=memory_fusion.get("forgetting_model", "exponential"),
        )
        logger.info("使用 shisi 记忆服务适配层 (ShisiMemoryService)")
        self.components["vector_memory"] = self.components["memory"].vector_memory
        self.components["structured_memory"] = self.components["memory"].structured_memory

        self._init_ase_and_scheduler(cfg, fusion_cfg)
        self._init_tools(cfg)
        self._init_rag()

    def _init_ase_and_scheduler(self, cfg: Any, fusion_cfg: dict) -> None:
        ase_fusion = fusion_cfg.get("ase", {})

        def _affinity_level_for_user(user_key: str = "") -> int:
            try:
                from shisi.affinity import scale as affinity_scale
                from utils import affinity_state

                character_id = "default"
                try:
                    from api.deps import deps as _deps

                    gf = getattr(_deps, "gf", None)
                    if gf is not None and user_key:
                        character_id = gf.get_user_character(user_key) or "default"
                except Exception:  # noqa: BLE001
                    character_id = "default"
                if not user_key:
                    return 0
                pts = affinity_state.load_points(user_key, character_id)
                return int(affinity_scale.points_to_level(pts))
            except Exception:  # noqa: BLE001
                return 0

        def _char_id_for_user(uk_local: str = ""):
            """生成线角色化的 resolver 工厂（2026-10-15 质量回调批）。

            返回绑定本 user_key 的零参闭包（ASEEngine 在每次生成时动态调用，
            切角色即时生效）；解析失败/无绑定回退内置 default。模式参考上方
            `_affinity_level_for_user` 的 gf.get_user_character 用法。
            """

            def _resolve() -> str:
                try:
                    from api.deps import deps as _deps

                    gf = getattr(_deps, "gf", None)
                    if gf is not None and uk_local:
                        return str(gf.get_user_character(uk_local) or "default")
                except Exception:  # noqa: BLE001
                    pass
                return "default"

            return _resolve

        def _make_ase_engine(user_key: str = "", state_path: str = ""):
            uk = str(user_key or "")
            affinity_fn = (lambda: _affinity_level_for_user(uk)) if uk else None
            char_resolver = _char_id_for_user(uk)
            eng = None
            try:
                from proactive.ase_engine import ASEEngine as ASEEngineOptimized

                eng = ASEEngineOptimized(
                    llm_gateway=self.components["llm"],
                    max_daily_messages=cfg.proactive.max_daily_messages,
                    min_interval_minutes=cfg.proactive.min_interval_minutes,
                    cooldown_after_reply=cfg.proactive.cooldown_after_reply_minutes,
                    urgency_threshold=cfg.proactive.urgency_threshold,
                    frequency_mode=ase_fusion.get("frequency_mode", "adaptive"),
                    generation_mode=ase_fusion.get("generation_mode", "llm"),
                    reflection_mode=ase_fusion.get("reflection_mode", "rule"),
                    affinity_level_func=affinity_fn,
                    state_path=state_path or "",
                    character_id_resolver=char_resolver,
                )
            except ImportError:
                from proactive.ase_engine import ASEEngine as ASEEngineV2

                eng = ASEEngineV2(
                    llm_gateway=self.components["llm"],
                    max_daily_messages=cfg.proactive.max_daily_messages,
                    min_interval_minutes=cfg.proactive.min_interval_minutes,
                    cooldown_after_reply=cfg.proactive.cooldown_after_reply_minutes,
                    urgency_threshold=cfg.proactive.urgency_threshold,
                    affinity_level_func=affinity_fn,
                    state_path=state_path or "",
                    character_id_resolver=char_resolver,
                )
            # 🔴 每引擎注入知识分享 + 角色 id（hub 级 setattr 不会传到引擎实例）
            if eng is not None:
                _inject_ase_knowledge(eng, uk)
            return eng

        def _inject_ase_knowledge(eng: Any, uk: str) -> None:
            """给单个 ASE 引擎接上知识分享与会话绑定角色。

            旧实现只在 hub/非 hub 分支上 setattr —— hub 上的属性**不会**被
            引擎实例读到（`self._knowledge_*` 查的是引擎自己的 dict），导致
            `_try_knowledge_share` 恒 `func is None`、persona 源 `_knowledge_character_id`
            恒 `""`。工厂创建时按 uk 解析并写入引擎自身。

            角色 id **每次读取重新解析**并带上用户管理器：
            - 不传 `user_manager` 时 `resolve_character_id` 恒回落内置 `default`
              （生产实况：所有引擎的知识都来自"没有绑定角色"的兜底）；
            - 只在创建时快照，切角色后旧引擎继续把**旧角色**的知识当谈资；
            - 旧实现解析不到时回落「全局活跃角色」= 跨角色串内容，一并废除。
            """
            try:
                from shisi.core.services.prompt_builder import IDENTITY_KNOWLEDGE_SOURCES
                from shisi.knowledge.character_knowledge_service import get_knowledge_service
                from utils.character_resolver import resolve_character_id

                ksvc = get_knowledge_service()

                def _bound_cid() -> str:
                    if not uk:
                        return ""
                    try:
                        from api.deps import deps as _deps

                        user_mgr = getattr(_deps, "gf", None)
                    except Exception:  # noqa: BLE001
                        user_mgr = None
                    try:
                        return str(resolve_character_id(uk, user_mgr) or "")
                    except Exception:  # noqa: BLE001
                        return str(getattr(eng, "_knowledge_character_id", "") or "")

                def _share(cid: str = "") -> str:
                    use_cid = _bound_cid() or str(cid or "")
                    if not use_cid:
                        return ""
                    return str(
                        ksvc.get_knowledge_context(
                            use_cid,
                            "最近话题 兴趣 资讯",
                            top_k=2,
                            exclude_sources=IDENTITY_KNOWLEDGE_SOURCES,
                        ) or ""
                    )

                eng._knowledge_share_func = _share
                eng._knowledge_character_id = _bound_cid()
            except Exception as e:  # noqa: BLE001
                logger.debug("ASE 知识分享注入失败（忽略）: %s", e)

        # 2026-09-21 P1：ASE 按 user_key 隔离（配额/紧迫度/口吻不串用户）
        from proactive.ase_hub import ASEHub

        self.components["ase"] = ASEHub(_make_ase_engine)

        # ── 主动消息调度器（ASE / 每日维护 / 每用户情绪时间衰减） ──
        try:
            from proactive.scheduler import ProactiveScheduler

            scheduler = ProactiveScheduler(
                ase_engine=self.components["ase"],
                send_message_func=lambda msg: logger.info("[主动消息] %s", msg),
                daily_maintenance_func=self.components["memory"].daily_maintenance,
            )
            # 至少注册一个控制台通道作为兜底；后续可通过 register_channel 注入 ws/wechat
            scheduler.register_channel(
                "console", lambda: lambda msg, session_key=None: logger.info(
                    "[主动消息/console] session=%s %s", session_key or "-", msg
                )
            )
            # 数据闭环：主动消息**送达后**回写 chat_history。memory 组件在本方法
            # 之前（_init_memory_and_rag 首段）已就绪，这里是唯一注入点——
            # 同时覆盖 main.py 与 run_api.py 两条入口。
            # 不回写的后果（生产实证 2026-09-21）：已发主动消息/追问在四张记忆表
            # 全部 0 命中，她下一轮完全不记得自己说过什么 → 自问自答。
            scheduler.set_memory(self.components.get("memory"))
            from api.byok import session_llm
            from utils.async_utils import run_on_shared_loop

            def resolver(key):
                return run_on_shared_loop(session_llm(key, self))
            scheduler.set_session_llm_resolver(resolver)
            self.components["memory"]._pipeline._session_llm_resolver = resolver
            if scheduler.start():
                self.components["scheduler"] = scheduler
                logger.info("主动消息调度器已启动（ASE 按用户隔离）")
            else:
                logger.warning("主动消息调度器启动失败，时间衰减/ASE 将不可用")
                self.components["scheduler"] = None
        except Exception as e:  # noqa: BLE001
            logger.warning("主动消息调度器初始化失败 (不影响运行): %s", e)
            self.components["scheduler"] = None

    def _init_tools(self, cfg: Any) -> None:
        registry = ToolRegistry()
        if cfg.tools.enabled:
            enabled_tools = set(cfg.tools.builtin_tools)
            simple_tools = {
                "weather": WeatherTool,
                "search": SearchTool,
                "calendar": CalendarTool,
                "calculator": CalculatorTool,
                "time_awareness": TimeAwarenessTool,
                "character_card": CharacterCrawlerTool,
                "web_summary": WebSummaryTool,
                "image_gen": ImageGenTool,
            }
            for name, tool_cls in simple_tools.items():
                if name in enabled_tools:
                    registry.register(tool_cls())

            mem = self.components.get("memory")
            sm = getattr(mem, "structured_memory", None)
            if sm:
                from tools.builtin.profile_agent_tools import (
                    ForgetFactsTool,
                    QueryProfileTool,
                    RememberFactsTool,
                    UpdateUserProfileTool,
                )

                memory_tools = {
                    "set_reminder": ReminderTool,
                    "query_reminders": CalendarQueryTool,
                    "manage_reminder": ReminderManageTool,
                    "memory": MemoryTool,
                    "scheduler": SchedulerTool,
                    # 智能体画像/记忆：LLM 直接编辑，非正则（2026-09-21）
                    "update_user_profile": UpdateUserProfileTool,
                    "remember_facts": RememberFactsTool,
                    "forget_facts": ForgetFactsTool,
                    "query_profile": QueryProfileTool,
                }
                for name, tool_cls in memory_tools.items():
                    if name not in enabled_tools:
                        continue
                    try:
                        if name in (
                            "update_user_profile",
                            "remember_facts",
                            "forget_facts",
                            "query_profile",
                        ):
                            registry.register(tool_cls())
                        else:
                            registry.register(tool_cls(sm))
                    except Exception:  # noqa: BLE001
                        logger.warning("工具注册失败: %s", name)

        self.components["tool_registry"] = registry
        self.components["tools"] = (
            ToolDispatcher(
                registry,
                timeout=cfg.tools.execution_timeout_seconds,
                rate_limit_per_minute=cfg.tools.rate_limit_per_tool_per_minute,
            )
            if cfg.tools.enabled else None
        )

    def _init_rag(self) -> None:
        rag_vm = self.components.get("vector_memory") or getattr(
            self.components["memory"], "vector_memory", None)
        rag_sm = self.components.get("structured_memory") or getattr(
            self.components["memory"], "structured_memory", None)
        rag_sem = getattr(self.components["memory"], "semantic", None)

        # Shisi 适配层是唯一对外接口（旧 RAGEngineV2 双轨委托从未接线，
        # 2026-09-21 死码删除，见 docs/DELETION_LOG.md）。
        self.components["rag"] = ShisiKnowledgeAdapter(
            vector_memory=rag_vm,
            structured_memory=rag_sm,
            semantic_memory=rag_sem,
        )
        logger.info("使用 shisi knowledge 适配层 (ShisiKnowledgeAdapter)")

    # ─────────────────────────────────────────────────────────────
    #  阶段 4: 世界信息
    # ─────────────────────────────────────────────────────────────
    def _init_world_info(self, cfg: Any) -> None:
        self.components["world_info"] = WorldInfoProvider(
            timezone_offset=cfg.system.timezone_offset_hours
            if hasattr(cfg, "system") and hasattr(cfg.system, "timezone_offset_hours")
            else 8
        )

    # ─────────────────────────────────────────────────────────────
    #  阶段 6: 语音 TTS (v3.0)
    # ─────────────────────────────────────────────────────────────
    def _init_voice(self, cfg: Any, fusion_cfg: dict) -> None:
        voice_fusion = fusion_cfg.get("voice", {})
        voice_enabled = voice_fusion.get("enabled", cfg.voice.enabled)

        if not voice_enabled:
            self.components["voice"] = None
            logger.info("语音系统已禁用")
            return

        try:
            from voice import TTSManager
            # 将 VoiceConfig 对象转换为 dict 以兼容 TTSManager.initialize()
            voice_config = voice_fusion if voice_fusion else cfg.voice.model_dump(by_alias=True)
            # 2026-08-28 MiMo-only 收敛：情感映射由 MiMoTTSProvider 内部处理，不再注入 EmotionVoiceMapper
            self.components["voice"] = TTSManager()
            self._run_async(self.components["voice"].initialize(
                voice_config if isinstance(voice_config, dict) else voice_config
            ))
            if self.components["voice"].enabled:
                logger.info("语音系统初始化完成: engine=%s",
                             self.components["voice"].current_engine)
            else:
                self.components["voice"] = None
                logger.warning("语音系统初始化失败")
        except Exception as e:  # noqa: BLE001
            logger.warning("语音系统初始化失败 (不影响运行): %s", e)
            self.components["voice"] = None

        # W7：角色语音契约 owner——对话合成按角色解析不可变快照（model/voice_id/speed/pitch）
        try:
            from shisi.voice.character_voice import CharacterVoiceManager
            self.components["character_voice"] = CharacterVoiceManager()
        except Exception as e:  # noqa: BLE001
            logger.warning("角色音色契约管理器初始化失败 (不影响运行): %s", e)
            self.components["character_voice"] = None

    # ─────────────────────────────────────────────────────────────
    #  阶段 8: PersonaExtractor 人格克隆 (v3.1)
    # ─────────────────────────────────────────────────────────────
    def _init_persona_extractor(self, fusion_cfg: dict) -> None:
        persona_fusion = fusion_cfg.get("persona_extractor", {})
        persona_ext_enabled = persona_fusion.get("enabled", False)

        if not persona_ext_enabled:
            self.components["persona_extractor"] = None
            logger.info("PersonaExtractor已禁用")
            return

        try:
            from persona_extractor import PersonaExtractor

            pe_mode = persona_fusion.get("mode", "lite")
            pe_freq = persona_fusion.get("detect_frequency", 3)
            pe_inject = persona_fusion.get("inject_persona", True)
            pe_mh = persona_fusion.get("enable_mental_health", True)
            pe_non_blocking = persona_fusion.get("non_blocking", True)

            self.components["persona_extractor"] = PersonaExtractor(
                llm_gateway=self.components["llm"],
                db_path=str(_project_root / "data" / "sqlite.db"),
                pado_mode=pe_mode,
                detect_frequency=pe_freq,
                inject_persona=pe_inject,
                enable_mental_health=pe_mh,
                non_blocking=pe_non_blocking,
            )
            # 异步初始化
            self._run_async(
                self.components["persona_extractor"].initialize()
            )
            logger.info("PersonaExtractor已初始化: mode=%s, freq=%d",
                        pe_mode, pe_freq)
        except Exception as e:  # noqa: BLE001
            logger.warning("PersonaExtractor初始化失败 (不影响运行): %s", e)
            self.components["persona_extractor"] = None

    # ─────────────────────────────────────────────────────────────
    #  阶段 9: 知识宝库 (v4.0)
    # ─────────────────────────────────────────────────────────────
    def _init_vault(self, fusion_cfg: dict) -> None:
        vault_fusion = fusion_cfg.get("vault", {})
        vault_enabled = vault_fusion.get("enabled", True)
        if not vault_enabled:
            self.components["vault_collector"] = None
            logger.info("知识宝库已禁用")
            return

        try:
            from shisi.vault import VaultCollector
            self.components["vault_collector"] = VaultCollector()
            logger.info("知识宝库已初始化")
        except Exception as e:  # noqa: BLE001
            logger.warning("知识宝库初始化失败 (不影响运行): %s", e)
            self.components["vault_collector"] = None

    # ─────────────────────────────────────────────────────────────
    #  阶段 10: 多模态处理 (v3.0)
    # ─────────────────────────────────────────────────────────────
    def _init_multimodal(self, cfg: Any, fusion_cfg: dict) -> None:
        """多模态处理器：图片/语音/视频理解。

        历史上仅在 `_run_full_mode` 中手动创建，统一收纳到 _init_mixin 后，
        fast 与 full 模式均自动获得多模态能力。失败时降级为 None，不影响主流程。
        """
        mm_fusion = fusion_cfg.get("multimodal", {})
        mm_enabled = mm_fusion.get("enabled", True)
        if not mm_enabled:
            self.components["multimodal"] = None
            logger.info("多模态处理已禁用")
            return

        try:
            from multimodal.multimodal_processor import MultimodalProcessor
            # 传入 asr 配置，避免 orchestrator 侧另建一个恒关闭的 ASRHandler
            # （此前未传 asr_config → 与 wechat_connector 自建实例构成重复 owner）
            asr_cfg: dict | None = None
            try:
                asr = getattr(getattr(cfg, "voice", None), "asr", None)
                if asr is not None:
                    asr_cfg = asr.model_dump(by_alias=True) if hasattr(asr, "model_dump") else dict(asr)
            except Exception:  # noqa: BLE001
                asr_cfg = None
            self.components["multimodal"] = MultimodalProcessor(
                llm_gateway=self.components["llm"],
                asr_config=asr_cfg,
            )
            logger.info("多模态处理器已初始化")
        except Exception as e:  # noqa: BLE001
            logger.warning("多模态处理器初始化失败 (不影响运行): %s", e)
            self.components["multimodal"] = None
