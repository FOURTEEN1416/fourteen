"""
PersonaExtractor 融合适配器 — 集成到原系统的核心桥梁

将 PADO 检测 + Agethos 数据模型 + 原有系统 (EmotionEngine/PersonaEngine/ToneMimic)
三者有机融合为统一的调用接口。

融合管线:
  user_msg → [PADODetector] → OCEAN+PAD快照
                              → [UserPersonaBank] → 存储+演化
                              → [StyleVectorizer] → 风格更新
                              → [EmotionCoupler] → PAD→EmotionEngine适配
                              → [PersonaEngine] → system_prompt增强
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from .emotion_coupler import EmotionCoupler
from .pado_detector import PADODetector
from .persona_bank import UserPersonaBank
from .style_vectorizer import StyleVectorizer

logger = logging.getLogger("persona_extractor")


def profile_scope(character_id: str, session_id: str = "") -> str:
    """心理画像 scope 键的**唯一构造器**：`{character_id}:{session_id}`。

    画像按「哪个角色眼里的哪个会话」分桶：生成侧（`orchestrator` 的
    `process_message` 准备段）用它，控制面（`/api/psych/*`）也必须用它解析，
    否则读写两侧键空间错位（历史缺陷 E：控制面恒读 `default` 空桶）。
    无会话键时退化为角色键本身。
    """
    cid = (character_id or "").strip()
    sid = (session_id or "").strip()
    if cid and sid:
        return f"{cid}:{sid}"
    return cid or sid


class PersonaExtractor:
    """人格提取器 — 融合适配器的顶层接口

    设计为 OptimizedOrchestrator 的一个组件，在 process_message 管线中
    与 EmotionEngine, PersonaEngine, ToneMimic 协作。

    用法:
        pe = PersonaExtractor(llm_gateway=llm, db_path="./data/sqlite.db")
        await pe.initialize()
        enhancement = await pe.process_message("今天好开心呀！")
        prompt_segment = enhancement  # 可直接注入 system_prompt
    """

    def __init__(
        self,
        llm_gateway=None,
        db_path: str = "./data/sqlite.db",
        pado_mode: str = "lite",
        user_id: str = "default",
        detect_frequency: int = 3,  # 每 N 条消息检测一次
        inject_persona: bool = True,  # 是否注入人格信息到prompt
        enable_mental_health: bool = True,  # 是否启用心健筛查
        non_blocking: bool = True,  # 检测不阻塞本轮回复；首轮除外
    ):
        self._llm = llm_gateway
        self.user_id = user_id
        self.detect_frequency = detect_frequency
        self.inject_persona = inject_persona
        self.non_blocking = non_blocking
        self._msg_count = 0
        self._msg_counts: dict[str, int] = {user_id: 0}
        self._msg_counts_lock = threading.Lock()
        self._pending: dict[str, asyncio.Task[None]] = {}
        self._pending_lock = threading.Lock()

        # 子组件
        self.detector = PADODetector(
            llm_gateway=llm_gateway,
            mode=pado_mode,
        )
        self.bank = UserPersonaBank(db_path=db_path)
        self.vectorizer = StyleVectorizer()
        self.coupler = EmotionCoupler()

        # 新增心理分析模块
        self.enable_mental_health = enable_mental_health
        if enable_mental_health:
            from .cognitive_distortions import CognitiveDistortionDetector
            from .dark_triad import DarkTriadDetector
            from .liwc_analyzer import LiwcAnalyzer
            from .mental_health import MentalHealthScreener
            self.mental_health = MentalHealthScreener(llm_gateway=llm_gateway)
            self.dark_triad = DarkTriadDetector(llm_gateway=llm_gateway)
            self.liwc = LiwcAnalyzer()
            self.cognitive = CognitiveDistortionDetector(llm_gateway=llm_gateway)
        else:
            self.mental_health = None  # type: ignore[assignment]
            self.dark_triad = None  # type: ignore[assignment]
            self.liwc = None  # type: ignore[assignment]
            self.cognitive = None  # type: ignore[assignment]

        self._initialized = False
        logger.info("PersonaExtractor created (mode=%s, freq=%d, inject=%s, mh=%s)",
                      pado_mode, detect_frequency, inject_persona, enable_mental_health)

    async def initialize(self) -> bool:
        """异步初始化（检测+预加载）"""
        if self._initialized:
            return True
        self._initialized = True
        logger.info("PersonaExtractor initialized")
        return True

    # ── 核心管线 ──

    async def process_message(
        self,
        message: str,
        context: str = "",
        force_detect: bool = False,
        user_id: str | None = None,
    ) -> str:
        """处理用户消息，返回可注入 system_prompt 的人格增强段

        Args:
            message: 用户消息
            context: 对话上下文
            force_detect: 是否强制进行人格检测

        Returns:
            人格增强文本（可直接拼接到 system_prompt 中），空字符串 = 无增强
        """
        effective_user_id = user_id or self.user_id
        with self._msg_counts_lock:
            message_count = self._msg_counts.get(effective_user_id, 0) + 1
            self._msg_counts[effective_user_id] = message_count
            if effective_user_id == self.user_id:
                self._msg_count = message_count

        # 1. 频率控制：不是每条消息都检测
        should_detect = (
            force_detect
            or message_count == 1  # 首条消息必检
            or message_count % self.detect_frequency == 0
            or not self.bank.is_stable(effective_user_id)  # 不稳定时多检
        )

        if not should_detect:
            return self._get_enhancement(effective_user_id)

        # 已有画像时把检测移到后台：PADO lite 是一次秒级 LLM 往返，
        # 放在主链准备段会让每轮回复多等 0.5~3s。画像更新滞后一轮，
        # 但 prompt 仍使用上一轮已学到的画像，语义不丢失。
        if self.non_blocking and self.bank.get_persona(effective_user_id) is not None:
            self._schedule_detection(
                message=message,
                context=context,
                user_id=effective_user_id,
            )
            return self._get_enhancement(effective_user_id)

        await self._detect_and_update(
            message=message,
            context=context,
            user_id=effective_user_id,
        )
        return self._get_enhancement(effective_user_id)

    def _schedule_detection(self, message: str, context: str, user_id: str) -> None:
        with self._pending_lock:
            running = self._pending.get(user_id)
            if running is not None and not running.done():
                return
            task = asyncio.create_task(
                self._detect_and_update(
                    message=message,
                    context=context,
                    user_id=user_id,
                )
            )
            self._pending[user_id] = task

        def _done(finished: asyncio.Task[None]) -> None:
            with self._pending_lock:
                if self._pending.get(user_id) is finished:
                    self._pending.pop(user_id, None)
            if finished.cancelled():
                return
            exc = finished.exception()
            if exc is not None:
                logger.warning("后台人格检测失败 user=%s: %s", user_id, exc)

        task.add_done_callback(_done)

    async def _detect_and_update(self, message: str, context: str, user_id: str) -> None:
        # 2. PADO 人格检测（异步）
        snapshot = await self.detector.detect(
            message=message,
            context=context,
            user_id=user_id,
        )

        # 3. 风格向量提取（规则，零成本）
        current_persona = self.bank.get_persona(user_id)
        if current_persona:
            new_style = self.vectorizer.update(
                message, current_persona.style, weight=0.2
            )
            snapshot.style = new_style
        else:
            new_style = self.vectorizer.analyze([message])
            snapshot.style = new_style

        # 4. Chameleon 效应隔离
        msg_len = len(message)
        emotion_intensity = abs(snapshot.pad.pleasure) + abs(snapshot.pad.arousal)
        filtered_pad = self.coupler.chameleon_filter(
            snapshot.pad, msg_len, emotion_intensity
        )
        snapshot.pad = filtered_pad

        # 5. 存储+演化
        self.bank.update_persona_with_snapshot(snapshot, user_id)

        # 6. 心理健康筛查 (v4.0 新增)
        if self.enable_mental_health and self.mental_health:
            self._run_mental_health_pipeline(message, context, user_id)

        # 7. 更新 ToneMimic 风格配置（如果可用）
        try:
            from my_character.tone_mimic import ToneMimic  # noqa: F401
            # global tone_mimic 在运行时由main注入
            # ToneMimic 仍是全局组件。仅旧式默认用户调用允许更新它；
            # 请求级用户画像不能反向污染其他用户/角色的全局风格。
            if user_id == self.user_id and hasattr(self, '_tone_mimic') and self._tone_mimic:
                profile_updates = self.vectorizer.to_tone_mimic_profile(snapshot.style)
                self._tone_mimic.update_style_profile(profile_updates)
        except ImportError:
            pass

    def set_tone_mimic(self, tone_mimic) -> None:
        """注入 ToneMimic 引用（由main在初始化后设置）"""
        self._tone_mimic = tone_mimic

    def set_user_id(self, user_id: str) -> None:
        """切换当前 user_id（修复多用户/多角色串味 bug）

        调用方应在 process_message 之前根据 (character_id, session_id) 调用此方法。
        同时重置消息计数（避免新用户继承旧用户的频率控制状态）。
        """
        if self.user_id != user_id:
            logger.debug("PersonaExtractor user_id 切换: %s → %s", self.user_id, user_id)
            self.user_id = user_id
            self._msg_count = 0  # 重置频率控制
            with self._msg_counts_lock:
                self._msg_counts.setdefault(user_id, 0)

    # ── 增强段生成 ──

    def _get_enhancement(self, user_id: str | None = None) -> str:
        """获取人格增强文本"""
        if not self.inject_persona:
            return ""

        persona = self.bank.get_persona(user_id or self.user_id)
        if persona is None or persona.snapshot_count < 1:
            return ""

        return persona.to_prompt_enhancement()

    def _run_mental_health_pipeline(
        self, message: str, context: str, user_id: str | None = None,
    ) -> None:
        """运行心理健康筛查管线 (零延时, 仅规则匹配)

        LLM 深度分析仅在检测到高风险时异步触发（不阻塞主流程）。
        """
        persona = self.bank.get_persona(user_id or self.user_id)
        if persona is None:
            return

        try:
            # 1. HEXACO 推断 (零成本)
            from .hexaco import HexacoTraits
            hex_traits = HexacoTraits.from_ocean(persona.ocean)
            persona.hexaco = hex_traits.to_dict()

            # 2. 暗黑三人格检测 (正则, 零成本)
            dt = self.dark_triad.detect(message)
            persona.dark_triad = dt.to_dict()

            # 3. LIWC 心理语言学分析 (零成本)
            liwc_profile = self.liwc.analyze(message)
            persona.liwc = liwc_profile.to_dict()

            # 4. 认知扭曲检测 (零成本)
            cog_result = self.cognitive.detect(message)
            persona.cognitive = cog_result.to_dict()

            # 5. 心理健康筛查 (零成本)
            mh_snapshot = self.mental_health.quick_screen(message)
            persona.mental_health = mh_snapshot.to_dict()

            # 6. 保存更新后的画像
            self.bank.save_persona(persona)

        except Exception as e:  # noqa: BLE001
            logger.debug("Mental health pipeline skipped: %s", e)

    # ── 适配器接口 ──

    def adapt_to_emotion_engine(self) -> dict[str, Any]:
        """生成给 EmotionEngine 的 PAD 适配参数

        在 main.py 中调用 emotion_engine.analyze() 时，
        可以将返回的 PAD 信息作为附加上下文传入。
        """
        persona = self.bank.get_persona(self.user_id)
        if persona is None:
            return {}

        return self.coupler.adapt_to_emotion_engine(
            persona.pad,
            persona.pad.closest_emotion(),
        )

    def get_ocean_adjusted_pad(self) -> dict[str, float]:
        """获取 OCEAN 调整后的 PAD（给 EmotionEngine 参考）"""
        persona = self.bank.get_persona(self.user_id)
        if persona is None:
            return {"pleasure": 0.0, "arousal": 0.0, "dominance": 0.0}

        adjusted = self.coupler.get_ocean_adjusted_pad(
            persona.ocean, persona.pad
        )
        return adjusted.to_dict()

    # ── 画像 scope 解析（控制面与生成侧同源）──

    def profile_scopes(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> list[str]:
        """列出与过滤条件匹配的**已存** scope，新→旧。

        无任何过滤条件时返回全部已存 scope（控制面的「全部」语义）。
        """
        stored = self.bank.list_persona_scopes()
        cid = (character_id or "").strip()
        sid = (session_id or "").strip()
        if cid and sid:
            exact = profile_scope(cid, sid)
            return [k for k in stored if k == exact]
        if cid:
            return [k for k in stored if k == cid or k.startswith(f"{cid}:")]
        if sid:
            return [k for k in stored if k == sid or k.endswith(f":{sid}")]
        return list(stored)

    def resolve_profile_scope(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> tuple[str, int]:
        """读侧目标 scope：命中则取最近更新的一份，否则回显请求的 scope 与 0 份。"""
        scopes = self.profile_scopes(character_id, session_id)
        if scopes:
            return scopes[0], len(scopes)
        cid = (character_id or "").strip()
        sid = (session_id or "").strip()
        if cid or sid:
            return profile_scope(cid, sid), 0
        return self.user_id, 0

    def clear_profiles(
        self, character_id: str | None = None, session_id: str | None = None,
    ) -> dict[str, Any]:
        """清除匹配 scope 的画像与快照；无过滤条件时清除**全部**已学画像。

        目标只取「盘上真有其人」的 scope，`cleared` 因此就是被清掉的画像份数，
        与页面文案「清除所有已学习的心理特征数据」同口径。
        """
        stored = self.bank.list_persona_scopes()
        targets = self.profile_scopes(character_id, session_id)
        if not (character_id or session_id) and self.user_id in stored:
            targets = [*targets, self.user_id]  # 兼容历史 default 桶
        cleared = self.bank.clear_users(targets)
        return {
            "targets": targets,
            "cleared": cleared,
            "failed": len(targets) - cleared,
        }

    def profile_summary(self, scope: str, scope_count: int = 1) -> dict:
        """指定 scope 的画像摘要（给控制面 / 前端）。"""
        persona = self.bank.get_persona(scope)
        if persona is None:
            return {
                "user_id": scope,
                "scope": scope,
                "scope_count": scope_count,
                "status": "insufficient_data",
                "snapshots": 0,
            }

        summary = {
            "user_id": scope,
            "scope": scope,
            "scope_count": scope_count,
            "status": "stable" if self.bank.is_stable(scope) else "learning",
            "stability": round(self.bank.get_stability_score(scope), 3),
            "snapshots": persona.snapshot_count,
            "ocean": persona.ocean.to_dict(),
            "pad": persona.pad.to_dict(),
            "style": persona.style.to_dict(),
            "first_seen": persona.first_seen,
            "last_updated": persona.last_updated,
        }
        if persona.hexaco:
            summary["hexaco"] = persona.hexaco
        if persona.dark_triad:
            summary["dark_triad"] = persona.dark_triad
        if persona.mental_health:
            summary["mental_health"] = persona.mental_health
        if persona.liwc:
            summary["liwc"] = persona.liwc
        if persona.cognitive:
            summary["cognitive"] = persona.cognitive
        return summary

    # ── 健康检查 ──

    def health_check(self) -> dict:
        return {
            "initialized": self._initialized,
            "detector": self.detector.health_check(),
            "bank": self.bank.health_check(),
            "user_id": self.user_id,
            "msg_count": self._msg_count,
            "inject_persona": self.inject_persona,
            "detect_frequency": self.detect_frequency,
        }
