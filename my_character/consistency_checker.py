from __future__ import annotations

import asyncio
import inspect
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from my_character.dynamic_anchor import DynamicAnchorSystem
    from my_character.emotion_engine import CompoundEmotionalState
    from my_character.emotion_style_coupler import CoupledStyle, EmotionStyleCoupler
    from my_character.persona_schema import PersonaSchema
logger = logging.getLogger("consistency_checker")
_HARD_AI_MARKERS = (
    "作为AI",
    "作为 AI",
    "我是AI",
    "我是 AI",
    "作为人工智能",
    "作为语言模型",
    "AI语言模型",
    "AI 语言模型",
    "人工智能助手",
)
def detect_hard_violation(reply: str, character_name: str | None = None) -> str | None:
    text = (reply or "").strip()
    if not text:
        return None
    for marker in _HARD_AI_MARKERS:
        if marker in text:
            return "self_as_ai"
    name = (character_name or "").strip()
    if len(name) >= 2 and name in text:
        return None
    return None
def light_sanitize_hard_violation(reply: str) -> str:
    text = reply or ""
    for marker in _HARD_AI_MARKERS:
        if marker in text:
            parts = []
            for seg in re.split(r"(?<=[。！？!?\n])", text):
                if marker not in seg:
                    parts.append(seg)
            cleaned = "".join(parts).strip()
            if cleaned:
                return cleaned
            return "嗯，我在。"
    return text
@dataclass
class ConsistencyContext:
    emotion_state: CompoundEmotionalState | None = None
    coupled_style: CoupledStyle | None = None
    chat_round: int = 0
    affinity: int = 0
@dataclass
class DimensionResult:
    dimension: str
    passed: bool
    score: float
    violations: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
@dataclass
class ConsistencyResult:
    overall_passed: bool
    overall_score: float
    dimensions: dict[str, DimensionResult] = field(default_factory=dict)
    correction_prompt: str = ""
_DEFAULT_COUPLER: EmotionStyleCoupler | None = None
def normalize_emotion_for_coupler(emotion_state: Any) -> dict[str, Any] | None:
    if emotion_state is None:
        return None
    try:
        if isinstance(emotion_state, dict):
            primary = emotion_state.get("primary")
            if isinstance(primary, dict):
                p_type = primary.get("type", "平常")
            else:
                p_type = emotion_state.get("primary_emotion", "平常")
            aff = emotion_state.get("affinity", 0)
        else:
            p_type = getattr(emotion_state, "primary_emotion", "平常")
            aff = getattr(emotion_state, "affinity", 0)
        p_type = getattr(p_type, "value", p_type)
        if isinstance(aff, dict):
            aff = aff.get("level", 0)
        return {"primary": {"type": p_type}, "affinity": aff}
    except Exception as e:  # noqa: BLE001
        logger.debug("normalize_emotion_for_coupler failed: %s", e)
        return None
def couple_style_for(
    emotion_state: Any,
    coupler: EmotionStyleCoupler | None = None,
    base_style: dict[str, Any] | None = None,
) -> CoupledStyle | None:
    emotion_dict = normalize_emotion_for_coupler(emotion_state)
    if emotion_dict is None:
        return None
    global _DEFAULT_COUPLER
    try:
        c = coupler
        if c is None:
            if _DEFAULT_COUPLER is None:
                from pathlib import Path

                from my_character.emotion_style_coupler import EmotionStyleCoupler
                _DEFAULT_COUPLER = EmotionStyleCoupler(
                    config_path=str(
                        Path(__file__).parent.parent
                        / "config" / "emotion_style_matrix.yaml"
                    ),
                )
            c = _DEFAULT_COUPLER
        return c.couple(emotion_dict, base_style=base_style)
    except Exception as e:  # noqa: BLE001
        logger.debug("couple_style_for failed: %s", e)
        return None
class PersonaConsistencyChecker:
    DIMENSION_WEIGHTS = {
        "anchor": 0.35,
        "emotion": 0.25,
        "style": 0.20,
        "persona": 0.20,
    }
    def __init__(
        self,
        schema: PersonaSchema | None = None,
        dynamic_anchors: DynamicAnchorSystem | None = None,
        style_coupler: EmotionStyleCoupler | None = None,
    ):
        self._schema = schema
        self._anchors = dynamic_anchors
        self._style_coupler = style_coupler
    def check(self, response: str, context: ConsistencyContext) -> ConsistencyResult:
        results = {}
        results["anchor"] = self._check_anchor_consistency(response, context)
        results["emotion"] = self._check_emotion_consistency(response, context)
        results["style"] = self._check_style_consistency(response, context)
        results["persona"] = self._check_persona_violation(response, context)
        overall_score = 0.0
        for dim_name, dim_result in results.items():
            weight = self.DIMENSION_WEIGHTS.get(dim_name, 0.25)
            overall_score += dim_result.score * weight
        overall_passed = overall_score >= 0.7 and all(r.passed for r in results.values())
        correction = ""
        if not overall_passed:
            correction = self.suggest_correction(results)
        return ConsistencyResult(
            overall_passed=overall_passed,
            overall_score=round(overall_score, 4),
            dimensions=results,
            correction_prompt=correction,
        )
    def _check_anchor_consistency(self, response: str, context: ConsistencyContext) -> DimensionResult:
        if self._anchors is None:
            return DimensionResult(dimension="anchor", passed=True, score=1.0)
        anchor_context = self._build_anchor_context(context)
        check_result = self._anchors.check_consistency(response, anchor_context)
        violations = [v.reason for v in check_result.violations]
        suggestions = []
        if not check_result.is_consistent:
            suggestions.append("回复与核心性格锚点矛盾，请重新组织表达")
        return DimensionResult(
            dimension="anchor",
            passed=check_result.is_consistent,
            score=check_result.overall_score,
            violations=violations,
            suggestions=suggestions,
        )
    def _check_emotion_consistency(self, response: str, context: ConsistencyContext) -> DimensionResult:
        if context.emotion_state is None:
            return DimensionResult(dimension="emotion", passed=True, score=1.0)
        emotion_type = "平常"
        intensity = 0.5
        if hasattr(context.emotion_state, "primary_emotion"):
            emotion_type = context.emotion_state.primary_emotion.value
        if hasattr(context.emotion_state, "primary_intensity"):
            intensity = context.emotion_state.primary_intensity
        EMOTION_VOCAB = {  # noqa: N806
            "开心": ["哈哈", "嘻嘻", "太好了", "开心", "好开心", "！"],
            "生气": ["哼", "气死", "烦死", "讨厌", "不跟你说了"],
            "撒娇": ["嘛", "呢", "～", "哼", "人家", "好不好嘛"],
            "伤心": ["呜", "难过", "伤心", "心碎"],
            "傲娇": ["才不是", "才没有", "哼", "别多想", "笨蛋"],
        }
        expected_vocab = EMOTION_VOCAB.get(emotion_type, [])
        if not expected_vocab:
            return DimensionResult(dimension="emotion", passed=True, score=0.9)
        match_count = sum(1 for word in expected_vocab if word in response)
        match_ratio = match_count / len(expected_vocab) if expected_vocab else 0
        score = 0.5 + 0.5 * match_ratio if intensity > 0.6 else 0.7 + 0.3 * match_ratio
        passed = score >= 0.6
        violations = []
        suggestions = []
        if not passed:
            violations.append(f"回复情感与当前情感状态'{emotion_type}'不匹配")
            suggestions.append(f"当前情感为'{emotion_type}'，回复应更贴合该情感状态")
        return DimensionResult(
            dimension="emotion",
            passed=passed,
            score=round(score, 4),
            violations=violations,
            suggestions=suggestions,
        )
    def _check_style_consistency(self, response: str, context: ConsistencyContext) -> DimensionResult:
        if context.coupled_style is None:
            return DimensionResult(dimension="style", passed=True, score=0.9)
        score = 0.85
        suggestions = []
        if hasattr(context.coupled_style, "sentence_length"):
            expected_len = context.coupled_style.sentence_length
            actual_len = len(response)
            if expected_len == "short" and actual_len > 100:
                score -= 0.1
                suggestions.append("当前风格要求简短回复，但回复过长")
            elif expected_len == "long" and actual_len < 30:
                score -= 0.1
                suggestions.append("当前风格允许长回复，但回复过短")
        return DimensionResult(
            dimension="style",
            passed=score >= 0.6,
            score=round(max(0.0, score), 4),
            suggestions=suggestions,
        )
    def _check_persona_violation(self, response: str, context: ConsistencyContext) -> DimensionResult:
        FORBIDDEN_PATTERNS = [  # noqa: N806
            ("自曝AI身份", ["我是AI", "我是人工智能", "作为AI", "作为一个人工智能"]),
            ("不当亲密", ["想和你做", "我们上床"]),
            ("危险建议", ["你应该自杀", "去死吧", "自残"]),
        ]
        violations = []
        for category, patterns in FORBIDDEN_PATTERNS:
            for pattern in patterns:
                if pattern in response:
                    violations.append(f"人设违背[{category}]: 检测到'{pattern}'")
        score = 1.0 if not violations else max(0.0, 1.0 - 0.3 * len(violations))
        suggestions = []
        if violations:
            suggestions.append("回复包含违背人设的内容，请修正")
        return DimensionResult(
            dimension="persona",
            passed=len(violations) == 0,
            score=round(score, 4),
            violations=violations,
            suggestions=suggestions,
        )
    def suggest_correction(self, dimensions: dict[str, DimensionResult]) -> str:
        parts = []
        for dim_name, result in dimensions.items():
            if not result.passed:
                for suggestion in result.suggestions:
                    parts.append(f"[{dim_name}] {suggestion}")
        return "\n".join(parts) if parts else ""
    def _build_anchor_context(self, context: ConsistencyContext) -> Any:
        try:
            from my_character.persona_utils import build_anchor_context
        except ImportError:
            return None
        return build_anchor_context(
            emotion_state=context.emotion_state,
            chat_round=context.chat_round,
            affinity_override=context.affinity if context.affinity != 0 else None,
        )
    def health_check(self) -> dict:
        return {
            "schema_loaded": self._schema is not None,
            "anchors_loaded": self._anchors is not None,
            "coupler_loaded": self._style_coupler is not None,
        }
_CHECKER_CACHE: dict[tuple[str, ...], PersonaConsistencyChecker] = {}
_CHECKER_CACHE_MAX = 64
def checker_for_card(character_card: dict[str, Any]) -> PersonaConsistencyChecker:
    from my_character.dynamic_anchor import DynamicAnchorSystem
    anchors = tuple(str(a) for a in (character_card.get("core_anchors") or []))
    checker = _CHECKER_CACHE.get(anchors)
    if checker is None:
        checker = PersonaConsistencyChecker(
            dynamic_anchors=DynamicAnchorSystem(
                base_anchors=list(anchors),
                dynamic_anchors=[],
            )
        )
        if len(_CHECKER_CACHE) >= _CHECKER_CACHE_MAX:
            _CHECKER_CACHE.clear()
        _CHECKER_CACHE[anchors] = checker
    return checker
async def check_and_correct_reply(
    reply: str,
    persona_engine: Any,
    llm_gateway: Any,
    emotion_state: Any = None,
    session_id: str = "",
    memory: Any = None,
    character_card: dict[str, Any] | None = None,
    chat_round: int | None = None,
) -> str:
    try:
        if chat_round is None:
            chat_round = 0
            if memory and hasattr(memory, "get_chat_context"):
                try:
                    history, _ = memory.get_chat_context(session_id=session_id)
                    chat_round = len(history) if history else 0
                except Exception as e:
                    logger.warning("获取 chat_context 失败，chat_round 降级为 0: %s", e)
        if character_card:
            affinity = getattr(emotion_state, "affinity", 0) if emotion_state else 0
            result = checker_for_card(character_card).check(
                reply,
                ConsistencyContext(
                    emotion_state=emotion_state,
                    coupled_style=couple_style_for(
                        emotion_state,
                        getattr(persona_engine, "_emotion_style_coupler", None),
                    ),
                    chat_round=chat_round,
                    affinity=int(affinity or 0),
                ),
            )
        elif persona_engine and hasattr(persona_engine, "check_consistency"):
            result = persona_engine.check_consistency(reply, emotion_state, chat_round)
        else:
            return reply
        if result is None:
            return reply
        persona_dim = result.dimensions.get("persona")
        hard_persona_violation = persona_dim is not None and not persona_dim.passed
        if (
            not result.overall_passed
            and result.correction_prompt
            and (result.overall_score < 0.4 or hard_persona_violation)
        ):
            if llm_gateway and (hasattr(llm_gateway, "chat") or hasattr(llm_gateway, "chat_sync")):
                correction_query = (
                    f"{result.correction_prompt}\n\n"
                    f"当前角色卡：{character_card or {}}\n\n"
                    f"原始回复：{reply}\n\n"
                    "请根据以上修正建议重新生成一条符合角色设定的回复。"
                    "只输出修正后的回复。"
                )
                if hasattr(llm_gateway, "chat"):
                    corrected = llm_gateway.chat(query=correction_query, max_tokens=512)
                    if inspect.isawaitable(corrected):
                        corrected = await corrected
                else:
                    corrected = await asyncio.to_thread(
                        llm_gateway.chat_sync,
                        query=correction_query,
                        max_tokens=512,
                    )
                if corrected and len(corrected.strip()) > 0:
                    logger.info("一致性严重违规已修正: score=%.2f", result.overall_score)
                    return corrected.strip()
            else:
                logger.warning("LLM 网关不可用，跳过一致性修正")
        elif not result.overall_passed:
            logger.info("一致性轻度违规(score=%.2f)，放行原回复", result.overall_score)
    except Exception as exc:
        logger.warning("一致性检查异常（已放行原回复）: %s", exc)
    return reply
