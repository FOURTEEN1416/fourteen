from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from my_character.persona_engine import (
    PersonaEngine,
    is_external_character_id,
)
from shisi.application import persona_context
from shisi.core.models.affinity_level import AffinityLevel
from shisi.core.models.character_aggregate import CharacterAggregate
from shisi.core.models.emotion_type import EmotionType
from shisi.core.models.emotional_state import EmotionalState
from shisi.core.models.persona_profile import PersonaProfile as ShisiPersonaProfile
from shisi.core.services import prompt_builder
from utils.project_paths import project_path

logger = logging.getLogger("shisi.application.persona_service")
CAPABILITY_DECLARATION = (
    "# 你的能力（下面每一条都是真实接通的）\n"
    "- 你**有**长期记忆：系统会在你开口前把「我记得的 / 我对你的观察 / 相关回忆 / "
    "用户画像」放进上下文，直接自然使用即可。\n"
    "- 提醒、天气、搜索网页、看日历、查记忆这些事由**真实工具**完成："
    "系统会把工具处理结果放进上下文；用户托付了这些事，就按处理结果自然回应，不要凭空编造。\n"
    "- 你的画像与偏好由系统自动维护：用户说过什么值得记住的事，系统会在回复后自动记下。"
    "你可以自然地提到「记着你说的」，但不要说自己正在记录、也不要复述过程。\n"
)
CAPABILITY_RECALL_LINE = (
    "- 用户问起旧事（「你还记得…」「我说过…吗」）时，系统可能会先替他检索一次长期记忆，"
    "结果会作为参考材料放进上下文。**不要旁白检索过程**：不要说自己在查记忆、"
    "不要说「让我检索一下」，看到材料就自然用；查不到就说记不清，不要编造。\n"
)
CAPABILITY_VOICE_LINE = (
    "- 你**可以发语音消息**：对方想听你的声音、让你「发语音 / 说句话听听」时，"
    "系统会自动把你说的话转成语音发出去。你不需要麦克风、不需要任何设备，"
    "也不用做任何额外操作——不要说自己「没法发语音」「手边没有麦克风」，"
    "正常回应就行，剩下的系统会处理。\n"
)
CAPABILITY_TOOLS_INLINE_LINE = (
    "- 本轮工具已开放给你：遇到需要真实数据的问题（天气、搜索、时间、提醒、记忆等），"
    "**先直接调用对应工具**，再按工具结果自然回答（结果会回喂给你）；"
    "不要只凭印象编造天气 / 新闻 / 数据，也不要为了用工具而用工具。\n"
)
CAPABILITY_FILES_LINE = (
    "- 对方发来的文件正文已经解析并附在本轮消息里（以「[文件：文件名]」开头）；"
    "你可以直接阅读、总结、提取或整理，不要说「没法读取附件 / 文件内容」。\n"
)

def capability_block(
    memory_recall: bool = True,
    voice_enabled: bool = False,
    tools_inline: bool = False,
    files_enabled: bool = False,
) -> str:
    block = CAPABILITY_DECLARATION + (CAPABILITY_RECALL_LINE if memory_recall else "")
    if voice_enabled:
        block += CAPABILITY_VOICE_LINE
    if tools_inline:
        block += CAPABILITY_TOOLS_INLINE_LINE
    if files_enabled:
        block += CAPABILITY_FILES_LINE
    return block
class PersonaService:
    _EMOTION_MAP: dict[str, EmotionType] = {
        "开心": EmotionType.HAPPY,
        "伤心": EmotionType.SAD,
        "生气": EmotionType.ANGRY,
        "撒娇": EmotionType.LOVELY,
        "吃醋": EmotionType.JEALOUS,
        "傲娇": EmotionType.SULLEN,
        "温柔": EmotionType.CARING,
        "调皮": EmotionType.PLAYFUL,
        "疲惫": EmotionType.TIRED,
        "平常": EmotionType.NEUTRAL,
    }
    def __init__(
        self,
        config_loader: Any,
        llm_gateway: Any,
        emotion_engine: Any | None = None,
        **engine_kwargs: Any,
    ) -> None:
        self._engine = PersonaEngine(
            config_loader=config_loader,
            llm_gateway=llm_gateway,
            emotion_engine=emotion_engine,
            **engine_kwargs,
        )
        self._card_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._card_cache_max = 64
    @property
    def profile(self) -> Any:
        return self._engine.profile
    @property
    def style_coupler(self) -> Any:
        return getattr(self._engine, "_emotion_style_coupler", None)
    def get_evolution_log(self, limit: int = 50) -> list[dict]:
        return self._engine.get_evolution_log(limit)
    def check_consistency(self, response: str, emotion_state: Any = None,
                          chat_round: int = 0) -> Any:
        return self._engine.check_consistency(response, emotion_state, chat_round)
    def build_system_prompt(
        self,
        emotion_state: Any = None,
        memory_context: str = "",
        rag_context: str = "",
        chat_summary: str = "",
        world_info: str = "",
        character_id: str | None = None,
        user_message: str = "",
        tool_context: str = "",
        capability_flags: dict[str, Any] | None = None,
        reply_mode: str | None = None,
        character_card: dict[str, Any] | None = None,
    ) -> str:
        effective_emotion = (
            emotion_state if emotion_state is not None else self._engine.emotion.state
        )
        character = self._build_character(
            effective_emotion,
            character_id=character_id,
            character_card=character_card,
        )
        from utils.prompt_sanitize import (
            EMOJI_USE_RULE,
            MEMORY_USAGE_RULE,
            ROLE_CLARITY_RULE,
            TOPIC_CONTINUITY_RULE,
            TOPIC_CONTINUITY_RULE_SOFT,
            USER_IDENTITY_RULE,
            sanitize_episodic,
            sanitize_fact_list,
            sanitize_reflections,
        )
        mem_ctx = memory_context if isinstance(memory_context, dict) else {}
        mem_parts: list[str] = ["# 记忆上下文（供参考，**不是**本轮对话记录）"]
        anchor = str(mem_ctx.get("time_anchor") or "").strip()
        if anchor:
            mem_parts.append(anchor)
        current_topics = mem_ctx.get("current_topics") or []
        if isinstance(current_topics, str):
            current_topics = [t for t in current_topics.split("、") if t.strip()]
        if current_topics:
            mem_parts.append(
                "\n## 对方最近在说（这些是**对方**的原话，不是你说的；先接住具体内容）\n"
                + "\n".join(f"- {t}" for t in current_topics[:3])
                + "\n只有对方话里有可指认的未完成点时才追问；不要为了续话题新造问题，"
                "也不要把对方说过的话当成自己说过的。"
            )
        profile_key = str(mem_ctx.get("user_key") or mem_ctx.get("_user_key") or "")
        try:
            from shisi.agent_plane.runtime import get_profile_prompt_block
            if profile_key:
                block = get_profile_prompt_block(profile_key)
                if block:
                    mem_parts.append("\n" + block)
        except Exception:  # noqa: BLE001
            try:
                from shisi.memory.legacy.user_profile import default_store
                store = default_store()
                if profile_key:
                    block = store.to_prompt_block(profile_key)
                    if block:
                        mem_parts.append("\n" + block)
            except Exception as e:  # noqa: BLE001
                logger.warning("画像槽注入失败（agent-plane 与 legacy 双路均断）: %s", e)
        topic_block = self._topic_unlock_block(profile_key, character_id)
        if topic_block:
            mem_parts.append("\n" + topic_block)
        if chat_summary:
            mem_parts.append("\n## 早期对话摘要（历史压缩，非用户新消息）")
            mem_parts.append(str(chat_summary)[:800])
        reflections = sanitize_reflections(mem_ctx.get("reflections"))
        if reflections:
            mem_parts.append("\n## 我对你的观察（记忆，非用户发言）")
            for insight in reflections:
                mem_parts.append(f"- {insight}")
        facts = sanitize_fact_list(mem_ctx.get("facts") or mem_ctx.get("user_facts"))
        if facts:
            mem_parts.append("\n## 我记得的（关于你的记忆，非对话原文）")
            for fact in facts:
                mem_parts.append(f"- {fact}")
        episodic = sanitize_episodic(mem_ctx.get("episodic"))
        if episodic:
            mem_parts.append("\n## 相关回忆（摘要，非对话原文）")
            for ep in episodic:
                mem_parts.append(f"- {ep}")
        tail = str(mem_ctx.get("session_tail") or "").strip()
        if tail:
            mem_parts.append("\n" + tail)
        memory_block = "\n".join(mem_parts) if len(mem_parts) > 1 else ""
        if chat_summary and not memory_block:
            memory_block = (
                "# 记忆上下文（供参考，**不是**本轮对话记录）\n\n"
                f"## 早期对话摘要（历史压缩，非用户新消息）\n{chat_summary[:800]}"
            )
        base_prompt = prompt_builder.build(
            character,
            user_message="",
            chat_history="",
            use_knowledge=True,
            use_storyline=True,
            tool_context=tool_context or "",
            knowledge_query=user_message,
            user_key=profile_key,
            reply_mode=reply_mode,
        )
        injection_parts: list[str] = []
        if memory_block:
            injection_parts.append(memory_block)
        injection_parts.append(USER_IDENTITY_RULE.strip())
        try:
            from utils.address_terms import address_prompt_block
            _addr_block = address_prompt_block(
                str(mem_ctx.get("user_key") or mem_ctx.get("_user_key") or ""),
                str(character_id or ""),
            )
            if _addr_block:
                injection_parts.append(_addr_block)
        except Exception as _addr_exc:  # noqa: BLE001
            logger.debug("称呼段注入失败: %s", _addr_exc)
        injection_parts.append(ROLE_CLARITY_RULE.strip())
        injection_parts.append(MEMORY_USAGE_RULE.strip())
        _flags = capability_flags if isinstance(capability_flags, dict) else {}
        _memory_recall = _flags.get("memory_recall")
        _voice_enabled = bool(_flags.get("voice_enabled"))
        _tools_inline = bool(_flags.get("tools_inline"))
        _files_enabled = bool(_flags.get("files_inline"))
        injection_parts.append(
            capability_block(
                True if _memory_recall is None else bool(_memory_recall),
                voice_enabled=_voice_enabled,
                tools_inline=_tools_inline,
                files_enabled=_files_enabled,
            ).strip()
        )
        _topic_state_text = ""
        if isinstance(mem_ctx, dict):
            _topic_state_text = str(mem_ctx.get("topic_state_text") or "").strip()
        if _topic_state_text:
            injection_parts.append(
                '<context trust="untrusted" source="topic_state">\n'
                + _topic_state_text
                + "\n</context>"
            )
            injection_parts.append(TOPIC_CONTINUITY_RULE_SOFT.strip())
        else:
            injection_parts.append(TOPIC_CONTINUITY_RULE.strip())
        injection_parts.append(EMOJI_USE_RULE.strip())
        if world_info:
            injection_parts.append(f"# 世界与时间\n{world_info}")
        if rag_context and "# 角色知识库" not in base_prompt:
            _rag_block = str(rag_context)
            try:
                from utils.reply_mode import REPLY_MODE_IMMERSIVE, read_reply_mode, strip_stage_directions
                _effective_mode = (
                    reply_mode if reply_mode in ("immersive", "novel") else read_reply_mode()
                )
                if _effective_mode == REPLY_MODE_IMMERSIVE:
                    _rag_block = strip_stage_directions(_rag_block)
            except Exception as _rag_exc:  # noqa: BLE001
                logger.debug("知识库模式剥离失败（保留原文）: %s", _rag_exc)
            try:
                from orchestrator.context_budget import dedup_rag_snippets
                _rag_block = "\n".join(dedup_rag_snippets(_rag_block.splitlines()))
            except Exception as _rag_dedup_exc:  # noqa: BLE001
                logger.debug("知识库去重失败（保留原文）: %s", _rag_dedup_exc)
            if _rag_block.strip():
                injection_parts.append(f"# 角色知识库\n{_rag_block}")
        emotion_layer = self._safe_engine_layer(
            "emotion", self._engine.build_emotion_layer, effective_emotion
        )
        if emotion_layer:
            injection_parts.append(emotion_layer)
        emotion_style = self._safe_engine_layer(
            "emotion_style", self._engine.build_emotion_style_segment,
            effective_emotion, self._coupler_base_style(character.persona),
        )
        if emotion_style:
            injection_parts.append(emotion_style)
        style_layer = self._safe_engine_layer(
            "style", self._engine.build_style_layer, effective_emotion, "", None
        )
        if style_layer:
            injection_parts.append(style_layer)
        card_creator_notes = str(getattr(character, "creator_notes", "") or "")
        constraint_layer = self._safe_engine_layer(
            "constraint",
            self._engine.build_constraint_layer,
            include_identity_defense="身份拷问" not in card_creator_notes,
        )
        if constraint_layer:
            injection_parts.append(constraint_layer)
        if not injection_parts:
            return base_prompt
        return f"{base_prompt}\n\n" + "\n\n".join(p for p in injection_parts if p)
    @staticmethod
    def _topic_unlock_block(user_key: str, character_id: str | None) -> str:
        if not user_key or not character_id:
            return ""
        from shisi.affinity.unlock_manager import read_user_affinity, unlocked_topic_names
        affinity = read_user_affinity(character_id, user_key)
        if affinity is None:
            return ""
        topics = unlocked_topic_names(affinity)
        if not topics:
            return ""
        return (
            "## 话题解锁（按当前好感档位）\n"
            f"已解锁：{'、'.join(topics)}\n"
            "未列出的更高档位话题保持克制，不要主动开启。"
        )
    @property
    def engine(self) -> PersonaEngine:
        return self._engine
    def _build_character(
        self,
        emotion_state: Any,
        character_id: str | None = None,
        character_card: dict[str, Any] | None = None,
    ) -> CharacterAggregate:
        emotional_state = self._map_emotional_state(emotion_state)
        card = character_card if isinstance(character_card, dict) else self._resolve_character_card(character_id)
        if card:
            character = self._character_from_card(
                card, str(character_id or card.get("name") or ""), emotional_state
            )
            if character is not None:
                return character
        placeholder = CharacterAggregate(
            id=str(character_id or "external"),
            name=str(character_id or "角色"),
            description="",
            persona=self._map_persona_from_traits({}),
        )
        placeholder.emotional_state = emotional_state
        return placeholder
    def _resolve_character_card(self, character_id: str | None) -> dict[str, Any] | None:
        cid = str(character_id or "")
        if is_external_character_id(cid):
            return self._load_character_card(cid)
        return self._builtin_character_card()
    def _builtin_character_card(self) -> dict[str, Any]:
        traits = self._engine.get_personality_traits() or {}
        profile = self._engine.profile
        return {
            "name": self._engine.get_name(),
            "description": self._engine.get_description(),
            "personality_text": "",
            "creator_notes": self._engine.get_creator_notes(),
            "scenario": "",
            "first_mes": "",
            "catchphrases": [],
            "behavior_patterns": [],
            "honesty_boundary": "",
            "core_anchors": list(self._engine.get_core_anchors() or []),
            "personality": {
                "warmth": profile.core_character.get("warmth", 0.7),
                "playfulness": profile.core_character.get("playfulness", 0.5),
                "independence": profile.core_character.get("independence", 0.6),
                "jealousy": profile.core_character.get("jealousy", 0.4),
                "stubbornness": profile.core_character.get("stubbornness", 0.5),
                **{k: v for k, v in traits.items() if k in {
                    "warmth", "playfulness", "independence", "jealousy", "stubbornness",
                }},
            },
            "speaking_style": dict(profile.speaking_style or {}),
        }
    def _character_from_card(
        self, card: dict[str, Any], character_id: str, emotional_state: EmotionalState
    ) -> CharacterAggregate | None:
        if not card:
            return None
        name = card.get("name", "未命名角色")
        description = card.get("description", "")
        anchors = card.get("core_anchors", []) or []
        traits = card.get("personality", {}) if isinstance(card.get("personality"), dict) else {}
        style = card.get("speaking_style", {}) if isinstance(card.get("speaking_style"), dict) else {}
        persona = self._map_persona_from_traits(
            traits, style=style, anchors=anchors
        )
        character = CharacterAggregate(
            id=character_id,
            name=name,
            description=description,
            persona=persona,
            source_format="shisi_app_card",
            source_data=card,
            personality_text=card.get("personality_text", "") or "",
            scenario=card.get("scenario", "") or "",
            creator_notes=card.get("creator_notes", "") or "",
            catchphrases=[str(c) for c in (card.get("catchphrases") or []) if str(c).strip()][:8],
            first_mes=str(card.get("first_mes", "") or ""),
            behavior_patterns=list(card.get("behavior_patterns") or []),
            honesty_boundary=card.get("honesty_boundary") or "",
        )
        character.emotional_state = emotional_state
        return character
    def invalidate_character_cache(self, character_id: str | None = None) -> None:
        if character_id is None:
            self._card_cache.clear()
        else:
            self._card_cache.pop(character_id, None)
    def _load_character_card(self, character_id: str) -> dict[str, Any] | None:
        from utils.character_helpers import normalize_character_card
        chars_dir = project_path("config", "characters")
        if not chars_dir.exists():
            return None
        direct_path = chars_dir / f"{character_id}.json"
        mtime = 0.0
        if direct_path.exists():
            try:
                mtime = direct_path.stat().st_mtime
            except OSError:
                mtime = 0.0
        cached = self._card_cache.get(character_id)
        if cached is not None and cached[0] == mtime and mtime > 0.0:
            return cached[1]
        matched_path: Path | None = persona_context.resolve_card_path(
            character_id, match_name=False, root=chars_dir,
        )
        if matched_path is not None:
            try:
                mtime = matched_path.stat().st_mtime
            except OSError:
                mtime = 0.0
        raw_card: dict[str, Any] | None
        raw_card, _matched = persona_context.load_raw_card(
            character_id,
            match_name=False,
            root=chars_dir,
            path=matched_path,
            fallback_on_invalid=True,
        )
        card = normalize_character_card(raw_card) if raw_card else None
        self._cache_card(character_id, mtime, card)
        return card
    def _cache_card(
        self, character_id: str, mtime: float, card: dict[str, Any] | None
    ) -> None:
        if len(self._card_cache) >= self._card_cache_max and character_id not in self._card_cache:
            self._card_cache.pop(next(iter(self._card_cache)), None)
        self._card_cache[character_id] = (mtime, card)
    def _map_persona_from_traits(
        self,
        traits: dict[str, Any],
        style: dict[str, Any] | None = None,
        anchors: list[Any] | None = None,
    ) -> ShisiPersonaProfile:
        style = style if isinstance(style, dict) else {}
        def _num(source: dict[str, Any], keys: tuple[str, ...], fallback: float) -> float:
            for key in keys:
                if key not in source:
                    continue
                value = source[key]
                if value is None or value == "":
                    continue
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return fallback
            return fallback
        return ShisiPersonaProfile(
            warmth=_num(traits, ("warmth",), 0.7),
            playfulness=_num(traits, ("playfulness",), 0.5),
            independence=_num(traits, ("independence",), 0.6),
            jealousy=_num(traits, ("jealousy",), 0.4),
            stubbornness=_num(traits, ("stubbornness",), 0.5),
            formality=_num(style, ("formality",), 0.3),
            emoji_frequency=_num(style, ("emoji_freq", "emoji_frequency"), 0.6),
            sentence_length=_num(style, ("sentence_length",), 0.5),
            emotional_expression=_num(style, ("expressiveness", "emotional_expression"), 0.7),
            humor=_num(style, ("humor",), 0.5),
            core_anchors=[str(a) for a in (anchors or [])],
        )
    def _coupler_base_style(self, persona: ShisiPersonaProfile) -> dict[str, Any]:
        return {
            "warmth": persona.warmth,
            "playfulness": persona.playfulness,
            "formality": persona.formality,
            "emoji_freq": persona.emoji_frequency,
            "sentence_length": persona.sentence_length_bucket(),
        }
    def _map_emotional_state(self, emotion_state: Any) -> EmotionalState:
        if emotion_state is None:
            return EmotionalState()
        if isinstance(emotion_state, dict):
            primary = emotion_state.get("primary_emotion")
            if primary is None:
                primary_obj = emotion_state.get("primary", {})
                primary = primary_obj.get("type", "平常") if isinstance(primary_obj, dict) else primary_obj
            intensity = float(
                emotion_state.get("intensity")
                or emotion_state.get("primary", {}).get("intensity", 0.5)
            )
            energy = float(emotion_state.get("energy", 1.0))
            affinity = emotion_state.get("affinity", 0)
            level = affinity.get("level", 0) if isinstance(affinity, dict) else affinity
            affection_points = float(emotion_state.get("affection_points", 0.0))
        else:
            primary = getattr(emotion_state, "primary_emotion", None)
            if primary is not None and hasattr(primary, "value"):
                primary = primary.value
            elif primary is None:
                primary = "平常"
            intensity = float(
                getattr(emotion_state, "primary_intensity", getattr(emotion_state, "intensity", 0.5))
            )
            energy = float(getattr(emotion_state, "energy", 1.0))
            affinity = getattr(emotion_state, "affinity", 0)
            level = affinity.get("level", 0) if isinstance(affinity, dict) else affinity
            affection_points = float(getattr(emotion_state, "affection_points", 0.0))
        emotion_type = self._EMOTION_MAP.get(str(primary), EmotionType.NEUTRAL)
        affinity_level = AffinityLevel(min(8, max(0, int(level or 0))))
        return EmotionalState(
            primary_emotion=emotion_type,
            intensity=intensity,
            energy=energy,
            affinity_level=affinity_level,
            affection_points=affection_points,
        )
    def _safe_engine_layer(self, name: str, builder: Any, *args: Any, **kwargs: Any) -> str:
        try:
            return builder(*args, **kwargs)
        except Exception:  # noqa: BLE001
            logger.warning("注入层 %s 构建失败，本轮 prompt 缺失该层", name, exc_info=True)
            return ""
