from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from utils.local_time import now_utc_naive

from .affinity_level import AffinityLevel
from .emotion_type import EmotionType
from .emotional_state import EmotionalState
from .persona_profile import PersonaProfile


class CharacterAggregate(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str
    description: str = ""
    avatar_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    personality_text: str = ""
    scenario: str = ""
    creator_notes: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    first_mes: str = ""
    behavior_patterns: list[dict[str, str]] = Field(default_factory=list)
    honesty_boundary: str = ""
    persona: PersonaProfile = Field(default_factory=PersonaProfile)
    emotional_state: EmotionalState = Field(default_factory=EmotionalState)
    storyline_config: dict[str, Any] | None = Field(default=None, description="剧情线配置序列化数据")
    created_at: datetime = Field(default_factory=now_utc_naive)
    updated_at: datetime = Field(default_factory=now_utc_naive)
    version: int = 1
    source_format: str = "chara_card_v2"
    source_data: dict[str, Any] = Field(default_factory=dict)
    model_config = {"arbitrary_types_allowed": True}
    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("角色名称不能为空")
        return v.strip()
    @field_validator("behavior_patterns", mode="before")
    @classmethod
    def _normalize_behavior_patterns(cls, v: Any) -> list[dict[str, str]]:
        from utils.character_helpers import normalize_behavior_patterns
        return normalize_behavior_patterns(v)
    @field_validator("honesty_boundary", mode="before")
    @classmethod
    def _sanitize_honesty_boundary(cls, v: Any) -> str:
        from utils.character_helpers import sanitize_honesty_boundary
        return sanitize_honesty_boundary(v)
    def update_emotion(self, message: str) -> EmotionalState:
        msg = message.lower()
        affection_delta = 0.2
        positive_words = ["想", "喜欢", "爱", "好", "乖", "棒", "对不起", "宝贝"]
        negative_words = ["烦", "滚", "闭嘴", "无语", "讨厌"]
        for word in positive_words:
            if word in msg:
                affection_delta += 1.0
        for word in negative_words:
            if word in msg:
                affection_delta -= 0.5
        new_points = self.emotional_state.affection_points + affection_delta
        new_level = self.emotional_state.affinity_level
        while (
            new_level < AffinityLevel.BOND
            and new_points >= AffinityLevel(new_level.value + 1).threshold
        ):
            new_level = AffinityLevel(new_level.value + 1)
        new_state = EmotionalState(
            primary_emotion=self._detect_emotion(msg),
            intensity=0.7 if any(w in msg for w in ["非常", "很", "特别"]) else 0.5,
            energy=max(0.0, self.emotional_state.energy - 0.02),
            affinity_level=new_level,
            affection_points=new_points,
        )
        self.emotional_state = new_state
        self.updated_at = now_utc_naive()
        return new_state
    def _detect_emotion(self, message: str) -> EmotionType:
        if any(w in message for w in ["想", "爱", "亲", "抱抱"]):
            return EmotionType.LOVELY
        if any(w in message for w in ["生气", "讨厌", "烦"]):
            return EmotionType.ANGRY
        if any(w in message for w in ["伤心", "难过", "哭"]):
            return EmotionType.SAD
        if any(w in message for w in ["哈哈", "嘻嘻", "开心"]):
            return EmotionType.HAPPY
        if "困" in message or "累" in message:
            return EmotionType.TIRED
        return EmotionType.NEUTRAL
    def get_storyline_config(self):
        if not self.storyline_config:
            return None
        from shisi.storyline.config import StorylineConfig
        return StorylineConfig.from_dict(self.storyline_config)
    def set_storyline_config(self, config) -> None:
        from shisi.storyline.config import StorylineConfig
        if isinstance(config, StorylineConfig):
            self.storyline_config = config.to_dict()
        else:
            self.storyline_config = config
    def build_system_prompt(
        self,
        user_message: str = "",
        chat_history: str = "",
        knowledge_context: str = "",
        storyline_context: str = "",
        tool_context: str = "",
        reply_mode: str | None = None,
    ) -> str:
        from utils.reply_mode import (
            REPLY_MODE_IMMERSIVE,
            read_reply_mode,
            strip_stage_directions,
        )
        _mode = reply_mode if reply_mode in ("immersive", "novel") else read_reply_mode()
        _immersive = _mode == REPLY_MODE_IMMERSIVE
        parts = [
            f"# 角色设定\n\n你是{self.name}。",
            self.description,
        ]
        if self.personality_text:
            parts.extend(["", "# 性格", self.personality_text])
        behavior_block = self._behavior_rules_block()
        if behavior_block:
            parts.extend(["", behavior_block])
        if self.scenario:
            parts.extend([
                "",
                "# 开场情境（仅用于开场氛围，不代表当前正在发生）",
                self.scenario,
                "⚠️ 只依据用户实际说过的内容推进对话，用户没提过的事一律不得当作事实提及；"
                "用户否认某情境时立即放弃该情境。",
            ])
        parts.extend([
            "",
            self.persona.to_prompt_segment(),
        ])
        if self.catchphrases:
            parts.extend([
                "",
                "# 口头禅",
                " / ".join(str(c) for c in self.catchphrases[:8]),
            ])
        if self.first_mes:
            _first_mes = str(self.first_mes)[:300]
            if _immersive:
                _first_mes = strip_stage_directions(_first_mes)
            if _first_mes:
                parts.extend([
                    "",
                    "# 开场白（我们第一次说话时我说的，只作语气参考，不要每轮重复）",
                    _first_mes,
                ])
        if knowledge_context:
            if _immersive:
                knowledge_context = strip_stage_directions(knowledge_context)
            if knowledge_context:
                parts.extend(["", "# 角色知识库", knowledge_context])
        if storyline_context:
            parts.extend(["", "# 剧情线", storyline_context])
        dialogue_examples = self._format_dialogue_examples()
        if dialogue_examples and _immersive:
            dialogue_examples = strip_stage_directions(dialogue_examples)
        if dialogue_examples:
            parts.extend([
                "",
                "# 对话示例（仅示范说话口吻；格式以【回复模式】为准）",
                "⚠️ 只示范说话口吻和长短。**禁止照抄示例内容**，"
                "**禁止模仿示例的「用户：/角色名：」对话结构**，"
                "禁止把示例当成真实聊过的话。你只输出你自己要说的那句。",
                dialogue_examples,
            ])
        if chat_history:
            parts.extend(["", "# 对话历史", chat_history])
        if tool_context:
            parts.extend(["", tool_context])
        if self.creator_notes:
            parts.extend(["", "# 扮演规则（必须严格遵守）", self.creator_notes])
            if _immersive:
                parts.append(
                    "⚠️ 以上规则中与【回复模式】冲突的**输出格式要求**（括号动作、"
                    "神态/心理/环境/旁白描写、星号叙述、心跳等字段标签）一律不执行；"
                    "人设、性格与关系规则照常遵守，输出格式严格以【回复模式】为准。"
                )
        from utils.address_terms import card_vocative_guard
        _address_guard = card_vocative_guard(
            self.creator_notes,
            str(self.source_data.get("mes_example", "") or ""),
            self.first_mes,
        )
        if _address_guard:
            parts.extend(["", _address_guard])
        if user_message:
            parts.extend(["", f"用户: {user_message}", f"{self.name}:"])
        return "\n".join(parts)
    def _behavior_rules_block(self) -> str:
        if not self.behavior_patterns and not self.honesty_boundary:
            return ""
        from utils.character_helpers import render_behavior_section
        return render_behavior_section(self.behavior_patterns, self.honesty_boundary)
    def _format_dialogue_examples(self) -> str:
        raw = str(self.source_data.get("mes_example", "") or "").strip()
        if not raw:
            return ""
        blocks = [b.strip() for b in raw.split("<START>") if b.strip()]
        text = "\n\n".join(blocks) if blocks else raw
        return text[:2000]
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "avatar_url": self.avatar_url,
            "tags": self.tags,
            "persona": self.persona.to_dict(),
            "emotional_state": self.emotional_state.to_dict(),
            "storyline_config": self.storyline_config,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "version": self.version,
            "source_format": self.source_format,
        }
    @classmethod
    def from_legacy_card(cls, card_data: dict) -> CharacterAggregate:
        data = card_data.get("data", card_data)
        char_id = card_data.get("character_id") or str(uuid.uuid4())[:8]
        persona = PersonaProfile()
        if "personality_traits" in card_data:
            traits = card_data["personality_traits"]
            persona = PersonaProfile(
                warmth=traits.get("warmth", 0.7),
                playfulness=traits.get("playfulness", 0.5),
                independence=traits.get("independence", 0.6),
                jealousy=traits.get("jealousy", 0.4),
                stubbornness=traits.get("stubbornness", 0.5),
            )
        if "core_anchors" in card_data:
            persona.core_anchors = card_data["core_anchors"]
        elif "personality" in data:
            persona.core_anchors = [data["personality"][:100]]
        affinity_level = AffinityLevel.STRANGER
        affection_points = 0.0
        if "affinity" in card_data:
            affinity_val = int(card_data["affinity"])
            affinity_level = AffinityLevel(min(8, max(0, affinity_val)))
        if "affection_points" in card_data:
            affection_points = max(0.0, float(card_data["affection_points"]))
        emotional_state = EmotionalState(
            affinity_level=affinity_level,
            affection_points=affection_points,
        )
        return cls(
            id=char_id,
            name=data.get("name", "未命名角色"),
            description=data.get("description", ""),
            tags=data.get("tags", []),
            persona=persona,
            emotional_state=emotional_state,
            source_format=card_data.get("spec", "chara_card_v2"),
            source_data=card_data,
        )
