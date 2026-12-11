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
_project_root = Path(__file__).resolve().parent.parent
class _InitPhasesMixin:
    components: dict[str, Any]
    _initialized: bool
    _run_async: Any
    def initialize(self, config_dir: str = "config",
                   fusion_cfg: dict | None = None) -> bool:
        if self._initialized:
            return True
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
            self._init_voice(cfg, fusion_cfg)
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
    def _init_core(self, config_dir: str) -> None:
        self.components["config"] = ConfigManager(config_dir=config_dir)
        self.components["health"] = health_checker
        cfg = self.components["config"].config
        self.components["safety"] = ContentSafetyFilter(
            enabled=bool(
                cfg.safety.input_filter_enabled or cfg.safety.output_filter_enabled
            ),
            input_enabled=bool(cfg.safety.input_filter_enabled),
            output_enabled=bool(cfg.safety.output_filter_enabled),
        )
        self.components["pii"] = PIIAnonymizer(
            enabled=cfg.safety.pii_anonymizer_enabled
        )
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
    def _init_emotion_persona_tone(self, cfg: Any, fusion_cfg: dict, config_dir: str) -> None:
        emotion_fusion = fusion_cfg.get("emotion", {})
        blend_ratio = emotion_fusion.get("blend_ratio", cfg.emotion.continuity_blend_ratio)
        classifier_timeout_ms = emotion_fusion.get(
            "classifier_timeout_ms", cfg.emotion.llm_classifier_timeout_ms
        )
        classifier_mode = emotion_fusion.get("classifier_mode", "hybrid")
        from my_character.character_config import ConfigLoader
        config_loader = ConfigLoader(config_dir=config_dir)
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
    def _init_memory_and_rag(self, cfg: Any, fusion_cfg: dict) -> None:
        memory_fusion = fusion_cfg.get("memory", {})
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
            if eng is not None:
                _inject_ase_knowledge(eng, uk)
            return eng
        def _inject_ase_knowledge(eng: Any, uk: str) -> None:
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
        from proactive.ase_hub import ASEHub
        self.components["ase"] = ASEHub(_make_ase_engine)
        try:
            from proactive.scheduler import ProactiveScheduler
            scheduler = ProactiveScheduler(
                ase_engine=self.components["ase"],
                send_message_func=lambda msg: logger.info("[主动消息] %s", msg),
                daily_maintenance_func=self.components["memory"].daily_maintenance,
            )
            scheduler.register_channel(
                "console", lambda: lambda msg, session_key=None: logger.info(
                    "[主动消息/console] session=%s %s", session_key or "-", msg
                )
            )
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
        self.components["rag"] = ShisiKnowledgeAdapter(
            vector_memory=rag_vm,
            structured_memory=rag_sm,
            semantic_memory=rag_sem,
        )
        logger.info("使用 shisi knowledge 适配层 (ShisiKnowledgeAdapter)")
    def _init_world_info(self, cfg: Any) -> None:
        self.components["world_info"] = WorldInfoProvider(
            timezone_offset=cfg.system.timezone_offset_hours
            if hasattr(cfg, "system") and hasattr(cfg.system, "timezone_offset_hours")
            else 8
        )
    def _init_voice(self, cfg: Any, fusion_cfg: dict) -> None:
        voice_fusion = fusion_cfg.get("voice", {})
        voice_enabled = voice_fusion.get("enabled", cfg.voice.enabled)
        if not voice_enabled:
            self.components["voice"] = None
            logger.info("语音系统已禁用")
            return
        try:
            from voice import TTSManager
            voice_config = voice_fusion if voice_fusion else cfg.voice.model_dump(by_alias=True)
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
        try:
            from shisi.voice.character_voice import CharacterVoiceManager
            self.components["character_voice"] = CharacterVoiceManager()
        except Exception as e:  # noqa: BLE001
            logger.warning("角色音色契约管理器初始化失败 (不影响运行): %s", e)
            self.components["character_voice"] = None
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
            self._run_async(
                self.components["persona_extractor"].initialize()
            )
            logger.info("PersonaExtractor已初始化: mode=%s, freq=%d",
                        pe_mode, pe_freq)
        except Exception as e:  # noqa: BLE001
            logger.warning("PersonaExtractor初始化失败 (不影响运行): %s", e)
            self.components["persona_extractor"] = None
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
    def _init_multimodal(self, cfg: Any, fusion_cfg: dict) -> None:
        mm_fusion = fusion_cfg.get("multimodal", {})
        mm_enabled = mm_fusion.get("enabled", True)
        if not mm_enabled:
            self.components["multimodal"] = None
            logger.info("多模态处理已禁用")
            return
        try:
            from multimodal.multimodal_processor import MultimodalProcessor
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
