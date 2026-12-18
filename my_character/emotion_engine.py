from __future__ import annotations

import enum
import hashlib
import json
import logging
import random
import time
import weakref
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("emotion_engine")
class Emotion(enum.Enum):
    HAPPY = "开心"
    SAD = "伤心"
    ANGRY = "生气"
    LOVELY = "撒娇"
    JEALOUS = "吃醋"
    SULLEN = "傲娇"
    CARING = "温柔"
    PLAYFUL = "调皮"
    TIRED = "疲惫"
    NEUTRAL = "平常"
EMOTION_PLEASURE_MAP = {
    Emotion.HAPPY: 1.0,
    Emotion.SAD: -0.8,
    Emotion.ANGRY: -0.6,
    Emotion.LOVELY: 0.9,
    Emotion.JEALOUS: 0.1,
    Emotion.SULLEN: -0.2,
    Emotion.CARING: 0.7,
    Emotion.PLAYFUL: 0.6,
    Emotion.TIRED: -0.3,
    Emotion.NEUTRAL: 0.0,
}
def _build_emotion_transition_matrix() -> dict[tuple[Emotion, Emotion], float]:
    explicit_rules: dict[tuple[Emotion, Emotion], float] = {
        (Emotion.NEUTRAL, Emotion.ANGRY): 0.6,
        (Emotion.NEUTRAL, Emotion.JEALOUS): 0.5,
        (Emotion.HAPPY, Emotion.ANGRY): 0.2,
        (Emotion.HAPPY, Emotion.SAD): 0.2,
        (Emotion.ANGRY, Emotion.HAPPY): 0.3,
        (Emotion.SAD, Emotion.HAPPY): 0.3,
        (Emotion.LOVELY, Emotion.JEALOUS): 0.6,
        (Emotion.LOVELY, Emotion.HAPPY): 0.8,
    }
    natural_transitions: dict[Emotion, list[tuple[Emotion, float]]] = {
        Emotion.HAPPY: [
            (Emotion.PLAYFUL, 0.5),
            (Emotion.LOVELY, 0.4),
            (Emotion.NEUTRAL, 0.3),
            (Emotion.SAD, 0.05),
        ],
        Emotion.SAD: [
            (Emotion.CARING, 0.4),
            (Emotion.NEUTRAL, 0.3),
            (Emotion.HAPPY, 0.1),
            (Emotion.TIRED, 0.2),
        ],
        Emotion.ANGRY: [
            (Emotion.CARING, 0.3),
            (Emotion.NEUTRAL, 0.4),
            (Emotion.SULLEN, 0.2),
            (Emotion.SAD, 0.15),
        ],
        Emotion.LOVELY: [
            (Emotion.SULLEN, 0.3),
            (Emotion.CARING, 0.4),
            (Emotion.PLAYFUL, 0.3),
        ],
        Emotion.JEALOUS: [
            (Emotion.SULLEN, 0.5),
            (Emotion.ANGRY, 0.3),
            (Emotion.NEUTRAL, 0.2),
            (Emotion.CARING, 0.2),
        ],
        Emotion.SULLEN: [
            (Emotion.CARING, 0.4),
            (Emotion.HAPPY, 0.3),
            (Emotion.NEUTRAL, 0.2),
            (Emotion.PLAYFUL, 0.2),
        ],
        Emotion.CARING: [
            (Emotion.HAPPY, 0.4),
            (Emotion.LOVELY, 0.3),
            (Emotion.TIRED, 0.2),
            (Emotion.NEUTRAL, 0.2),
        ],
        Emotion.PLAYFUL: [
            (Emotion.HAPPY, 0.5),
            (Emotion.SULLEN, 0.3),
            (Emotion.JEALOUS, 0.2),
            (Emotion.NEUTRAL, 0.2),
        ],
        Emotion.TIRED: [
            (Emotion.NEUTRAL, 0.5),
            (Emotion.CARING, 0.3),
            (Emotion.SAD, 0.2),
            (Emotion.SULLEN, 0.15),
        ],
        Emotion.NEUTRAL: [
            (Emotion.HAPPY, 0.3),
            (Emotion.PLAYFUL, 0.2),
            (Emotion.CARING, 0.2),
            (Emotion.TIRED, 0.15),
        ],
    }
    matrix: dict[tuple[Emotion, Emotion], float] = {}
    for source, targets in natural_transitions.items():
        for target, prob in targets:
            matrix[(source, target)] = prob
    for key, prob in explicit_rules.items():
        if key not in matrix:
            matrix[key] = prob
    for source in Emotion:
        for target in Emotion:
            if source == target or (source, target) in matrix:
                continue
            if target is Emotion.NEUTRAL:
                matrix[(source, target)] = 0.25
            elif source is Emotion.NEUTRAL:
                matrix[(source, target)] = 0.20
            else:
                pleasure_diff = abs(
                    EMOTION_PLEASURE_MAP[source] - EMOTION_PLEASURE_MAP[target]
                )
                if pleasure_diff <= 0.3:
                    matrix[(source, target)] = 0.15
                elif pleasure_diff <= 0.8:
                    matrix[(source, target)] = 0.08
                else:
                    matrix[(source, target)] = 0.03
    return matrix
EMOTION_TRANSITION_MATRIX = _build_emotion_transition_matrix()
KEYWORD_EMOTION_MAP = {
    "开心": (Emotion.HAPPY, 0.7), "高兴": (Emotion.HAPPY, 0.7),
    "哈哈": (Emotion.HAPPY, 0.6), "嘻嘻": (Emotion.HAPPY, 0.6),
    "棒": (Emotion.HAPPY, 0.5), "好": (Emotion.HAPPY, 0.4),
    "想你了": (Emotion.LOVELY, 0.9), "抱抱": (Emotion.LOVELY, 0.8),
    "亲亲": (Emotion.LOVELY, 0.8), "爱你": (Emotion.LOVELY, 0.9),
    "么么": (Emotion.LOVELY, 0.7), "宝贝": (Emotion.LOVELY, 0.6),
    "亲": (Emotion.LOVELY, 0.7), "想你": (Emotion.LOVELY, 0.8),
    "伤心": (Emotion.SAD, 0.8), "难过": (Emotion.SAD, 0.8),
    "哭": (Emotion.SAD, 0.7), "委屈": (Emotion.SAD, 0.7),
    "不开心": (Emotion.SAD, 0.7), "生气": (Emotion.ANGRY, 0.9),
    "讨厌": (Emotion.ANGRY, 0.7), "烦": (Emotion.ANGRY, 0.6),
    "滚": (Emotion.ANGRY, 0.8), "不理你": (Emotion.ANGRY, 0.7),
    "她是谁": (Emotion.JEALOUS, 0.9), "前任": (Emotion.JEALOUS, 0.9),
    "那个女生": (Emotion.JEALOUS, 0.8), "那个男生": (Emotion.JEALOUS, 0.8),
    "谁啊": (Emotion.JEALOUS, 0.7),
    "哼": (Emotion.SULLEN, 0.7), "才不": (Emotion.SULLEN, 0.6),
    "不理": (Emotion.SULLEN, 0.6), "算了": (Emotion.SULLEN, 0.5),
    "吃饭": (Emotion.CARING, 0.6), "休息": (Emotion.CARING, 0.6),
    "注意": (Emotion.CARING, 0.5), "身体": (Emotion.CARING, 0.6),
    "睡觉": (Emotion.CARING, 0.5), "关心": (Emotion.CARING, 0.5),
    "累": (Emotion.CARING, 0.5), "好累": (Emotion.CARING, 0.6),
    "加班": (Emotion.CARING, 0.4), "熬夜": (Emotion.CARING, 0.4),
    "困": (Emotion.TIRED, 0.6), "疲惫": (Emotion.TIRED, 0.7),
    "逗": (Emotion.PLAYFUL, 0.7), "猜": (Emotion.PLAYFUL, 0.6),
    "骗": (Emotion.PLAYFUL, 0.5), "调皮": (Emotion.PLAYFUL, 0.7),
    "夸": (Emotion.HAPPY, 0.6), "好看": (Emotion.HAPPY, 0.5),
    "漂亮": (Emotion.HAPPY, 0.5), "可爱": (Emotion.HAPPY, 0.5),
    "乖": (Emotion.HAPPY, 0.5),
}
class AffinityLevel:
    LEVELS = [
        "陌生人",
        "认识",
        "朋友",
        "好朋友",
        "知己",
        "暧昧",
        "恋人",
        "热恋",
        "羁绊",
    ]
    THRESHOLDS = [0, 10, 25, 50, 80, 120, 200, 350, 500]
    @classmethod
    def get_name(cls, level: int) -> str:
        if 0 <= level < len(cls.LEVELS):
            return cls.LEVELS[level]
        return f"未知({level})"
    @classmethod
    def get_threshold(cls, level: int) -> int:
        if 0 <= level < len(cls.THRESHOLDS):
            return cls.THRESHOLDS[level]
        return 9999
    @classmethod
    def is_intimate(cls, level: int) -> bool:
        return level >= 6
    @classmethod
    def is_friend(cls, level: int) -> bool:
        return level >= 2
@dataclass
class CompoundEmotionalState:
    primary_emotion: Emotion = Emotion.NEUTRAL
    primary_intensity: float = 0.5
    secondary_emotions: list[tuple[Emotion, float]] = field(default_factory=list)
    energy: float = 1.0
    affinity: int = 0
    affection_points: float = 0.0
    last_update: float = field(default_factory=time.time)
    def __post_init__(self):
        self.primary_intensity = max(0.0, min(1.0, self.primary_intensity))
        self.energy = max(0.0, min(1.0, self.energy))
        self.affinity = max(0, min(8, self.affinity))
        self.secondary_emotions = [
            (e, max(0.0, min(1.0, i)))
            for e, i in self.secondary_emotions if i >= 0.3
        ][:3]
    def to_dict(self) -> dict[str, Any]:
        return {
            "primary": {
                "type": self.primary_emotion.value,
                "intensity": round(self.primary_intensity, 2),
            },
            "secondary": [
                {"type": e.value, "intensity": round(i, 2)}
                for e, i in self.secondary_emotions
            ],
            "energy": round(self.energy, 2),
            "affinity": {
                "level": self.affinity,
                "name": AffinityLevel.get_name(self.affinity),
                "points": round(self.affection_points, 1),
            },
            "last_update": self.last_update,
        }
    def to_prompt_segment(self) -> str:
        parts = [
            f"[情感: {self.primary_emotion.value}({self.primary_intensity:.1f})]",
            f"[能量: {self.energy:.1f}]",
            f"[关系: {AffinityLevel.get_name(self.affinity)}]",
        ]
        if self.secondary_emotions:
            sec = ", ".join(f"{e.value}({i:.1f})" for e, i in self.secondary_emotions[:2])
            parts.append(f"[次要: {sec}]")
        return " ".join(parts)
    def is_low_energy(self) -> bool:
        return self.energy < 0.2
    def is_high_affinity(self) -> bool:
        return self.affinity >= 6
class ContinuityGuard:
    def __init__(self, blend_ratio: float = 0.4, min_transition_prob: float = 0.3):
        self.blend_ratio = blend_ratio
        self.min_transition_prob = min_transition_prob
    def check_transition(self, old: Emotion, new: Emotion) -> tuple[bool, Emotion | None]:
        if old == new:
            return True, None
        prob = EMOTION_TRANSITION_MATRIX.get((old, new), 0.5)
        if prob >= self.min_transition_prob:
            return True, None
        return False, Emotion.NEUTRAL
    def blend_intensity(self, old_intensity: float, new_intensity: float) -> float:
        return old_intensity * self.blend_ratio + new_intensity * (1 - self.blend_ratio)
class LLMEmotionClassifier:
    def __init__(self, llm_gateway=None, timeout_ms: int = 500, cache_size: int = 100):
        self._llm_ref: weakref.ref | None = weakref.ref(llm_gateway) if llm_gateway else None
        self.timeout_ms = timeout_ms
        from collections import OrderedDict
        self._cache: OrderedDict[str, dict] = OrderedDict()
        self._cache_size = cache_size
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="emotion_llm")
        self._pending = None
    def _get_llm(self) -> Any | None:
        if self._llm_ref is None:
            return None
        llm = self._llm_ref()
        if llm is None:
            logger.debug("LLM gateway 已被回收，情感分类器降级到规则模式")
        return llm
    def _get_cache_key(self, message: str, context: str) -> str:
        msg_hash = hashlib.md5(message.encode()).hexdigest()[:12]
        ctx_hash = hashlib.md5(context[:50].encode()).hexdigest()[:12]
        return f"{msg_hash}:{ctx_hash}"
    def classify(self, message: str, context: str = "") -> dict | None:
        from utils.llm_bridge import current_llm
        llm = current_llm(self._get_llm())
        if not llm:
            return None
        cache_key = self._get_cache_key(message, context)
        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]
        prompt = (
            f"分析以下消息的情感状态，考虑对话上下文。\n\n"
            f"上下文：\n{context[:200]}\n\n"
            f"当前消息：{message}\n\n"
            f'回复JSON格式：{{"primary": {{"type": "情感类型", "intensity": 0.0-1.0}}, '
            f'"secondary": [{{"type": "情感类型", "intensity": 0.0-1.0}}], '
            f'"energy_change": -0.1-0.1}}\n'
            f"情感类型限定：开心/伤心/生气/撒娇/吃醋/傲娇/温柔/调皮/疲惫/平常"
        )
        try:
            timeout_sec = self.timeout_ms / 1000.0
            if self._pending is not None and not self._pending.done():
                logger.debug("情感分类 worker 忙，本轮跳过 LLM 分类")
                return None
            future = self._executor.submit(
                llm.chat_sync, query=prompt, max_tokens=128, temperature=0.1
            )
            self._pending = future
            def _settle(f) -> None:
                if self._pending is f:
                    self._pending = None
            future.add_done_callback(_settle)
            try:
                response = future.result(timeout=timeout_sec)
            except FuturesTimeoutError:
                future.cancel()
                future.add_done_callback(
                    lambda f: self._absorb_late_result(cache_key, f)
                )
                raise
            result = json.loads(response)
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
            elif len(self._cache) >= self._cache_size:
                self._cache.popitem(last=False)
            self._cache[cache_key] = result
            return result  # type: ignore[no-any-return]
        except FuturesTimeoutError:
            logger.debug("LLM分类超时: %.0fms", self.timeout_ms)
            return None
        except Exception as e:  # noqa: BLE001
            logger.debug("LLM分类失败: %s", e)
            return None
    def _absorb_late_result(self, cache_key: str, future) -> None:
        try:
            result = json.loads(future.result())
            if not isinstance(result, dict):
                return
            if cache_key not in self._cache and len(self._cache) >= self._cache_size:
                self._cache.popitem(last=False)
            self._cache[cache_key] = result
        except Exception:  # noqa: BLE001
            pass
    def clear_cache(self) -> None:
        self._cache.clear()
    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None  # type: ignore[assignment]
            logger.debug("LLMEmotionClassifier 线程池已关闭")
class EmotionEngine:
    def __init__(
        self,
        config: dict | None = None,
        llm_gateway=None,
        use_llm: bool = True,
        blend_ratio: float = 0.4,
        classifier_timeout_ms: int = 500,
        classifier_mode: str = "hybrid",
    ):
        raw = config or {}
        flat: dict = dict(raw)
        emotion_block = raw.get("emotion")
        if isinstance(emotion_block, dict):
            decay_block = emotion_block.get("decay")
            if isinstance(decay_block, dict):
                flat.update(decay_block)
        affection_block = raw.get("affection")
        if isinstance(affection_block, dict):
            flat.update(affection_block)
        self._config = flat
        self._llm = llm_gateway
        self._classifier_mode = classifier_mode
        self._total_chats = 0
        self._classifier: LLMEmotionClassifier | None = None
        if use_llm and llm_gateway is not None:
            self._classifier = LLMEmotionClassifier(llm_gateway, classifier_timeout_ms)
        self._guard = ContinuityGuard(blend_ratio)
        self._state = CompoundEmotionalState()
        self._emotion_history: deque = deque(maxlen=500)
        self._default_config = {
            "energy_drain_per_message": 0.02,
            "energy_recovery_per_hour": 0.05,
            "intensity_per_minute": 0.001,
            "per_positive_reply": 1.0,
            "per_negative_reply": -0.5,
            "per_day_decay": 0.1,
        }
        logger.info(
            "EmotionEngine initialized (mode=%s, llm=%s)",
            classifier_mode,
            llm_gateway is not None,
        )
    @property
    def state(self) -> CompoundEmotionalState:
        return self._state
    @property
    def total_chats(self) -> int:
        return self._total_chats
    def analyze(self, message: str, context: str = "") -> CompoundEmotionalState:
        new_state = self._classify(message, context)
        return self._apply_analyzed_state(message, new_state)

    def analyze_fast(self, message: str, context: str = "") -> CompoundEmotionalState:
        """规则分类快路径（通话/语音实时场景用：跳过 LLM 情绪分类，避免额外 2s 等待）。"""
        new_state = self._rule_classify(message)
        return self._apply_analyzed_state(message, new_state)

    def _apply_analyzed_state(
        self, message: str, new_state: CompoundEmotionalState
    ) -> CompoundEmotionalState:
        allowed, intermediate = self._guard.check_transition(
            self._state.primary_emotion, new_state.primary_emotion
        )
        if not allowed and intermediate:
            new_state.primary_emotion = intermediate
        new_state.primary_intensity = self._guard.blend_intensity(
            self._state.primary_intensity, new_state.primary_intensity
        )
        new_state.energy = self._calc_new_energy(new_state.primary_emotion)
        affection_delta = self._calc_affection_delta(message)
        new_state.affection_points = self._state.affection_points + affection_delta
        new_state.last_update = time.time()
        self._state = new_state
        self._check_affinity_upgrade()
        self._check_affinity_downgrade()
        self._total_chats += 1
        self._record_history(new_state)
        return self._state
    def _record_history(self, state: CompoundEmotionalState) -> None:
        self._emotion_history.append(
            {
                "timestamp": state.last_update,
                "primary_emotion": state.primary_emotion.value,
                "intensity": round(state.primary_intensity, 3),
            }
        )
    def get_history(self, limit: int | None = None) -> list[dict[str, Any]]:
        items = list(self._emotion_history)
        return items[-limit:] if limit else items
    def process_message(self, user_message: str, context: dict | None = None) -> CompoundEmotionalState:
        recent = ""
        if isinstance(context, dict):
            recent = context.get("recent", "")
        elif isinstance(context, str):
            recent = context
        return self.analyze(user_message, recent)
    def _classify(self, message: str, context: str) -> CompoundEmotionalState:
        if self._classifier_mode == "rule":
            return self._rule_classify(message)
        elif self._classifier_mode == "llm":
            return self._llm_classify(message, context)
        else:
            return self._hybrid_classify(message, context)
    def _rule_classify(self, message: str) -> CompoundEmotionalState:
        msg = message.lower()
        scores: dict[Emotion, float] = {e: 0.0 for e in Emotion}
        for keyword, (emotion, weight) in KEYWORD_EMOTION_MAP.items():
            if keyword in msg:
                scores[emotion] += weight
        if self._state.affinity < 5 and scores.get(Emotion.LOVELY, 0) > 0:
            happy_score = scores.pop(Emotion.LOVELY, 0)
            scores[Emotion.HAPPY] = scores.get(Emotion.HAPPY, 0) + happy_score * 0.6
        if any(kw in msg for kw in ["夸", "好看", "漂亮", "可爱", "乖"]) and random.random() < 0.4:
            scores[Emotion.SULLEN] = scores.get(Emotion.SULLEN, 0) + 0.5
        total = sum(scores.values())
        if total > 0:
            primary_emotion = max(scores, key=scores.get)  # type: ignore[arg-type]
            primary_intensity = min(1.0, scores[primary_emotion])
        else:
            if self._state.energy > 0.7 and self._state.affinity >= 4:
                primary_emotion = Emotion.PLAYFUL
            elif self._state.energy < 0.3:
                primary_emotion = Emotion.TIRED
            else:
                primary_emotion = Emotion.NEUTRAL
            primary_intensity = 0.3
        secondary = []
        sorted_scores = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        for emotion, score in sorted_scores[1:4]:
            if score >= 0.3 and emotion != primary_emotion:
                secondary.append((emotion, min(1.0, score)))
        return CompoundEmotionalState(
            primary_emotion=primary_emotion,
            primary_intensity=primary_intensity,
            secondary_emotions=secondary,
            energy=self._state.energy,
            affinity=self._state.affinity,
            affection_points=self._state.affection_points,
        )
    def _llm_classify(self, message: str, context: str) -> CompoundEmotionalState:
        if self._classifier:
            result = self._classifier.classify(message, context)
            if result:
                return self._parse_llm_result(result)
        return self._rule_classify(message)
    def _hybrid_classify(self, message: str, context: str) -> CompoundEmotionalState:
        if self._classifier:
            result = self._classifier.classify(message, context)
            if result:
                return self._parse_llm_result(result)
        return self._rule_classify(message)
    def _parse_llm_result(self, result: dict) -> CompoundEmotionalState:
        primary = result.get("primary", {})
        emotion_name = primary.get("type", "平常")
        primary_emotion = Emotion.NEUTRAL
        for e in Emotion:
            if e.value == emotion_name:
                primary_emotion = e
                break
        primary_intensity = float(primary.get("intensity", 0.5))
        secondary = []
        for s in result.get("secondary", []):
            s_name = s.get("type", "")
            s_intensity = float(s.get("intensity", 0.0))
            for e in Emotion:
                if e.value == s_name and s_intensity >= 0.3:
                    secondary.append((e, s_intensity))
                    break
        energy_change = float(result.get("energy_change", 0.0))
        new_energy = max(0.0, min(1.0, self._state.energy + energy_change))
        return CompoundEmotionalState(
            primary_emotion=primary_emotion,
            primary_intensity=primary_intensity,
            secondary_emotions=secondary,
            energy=new_energy,
            affinity=self._state.affinity,
            affection_points=self._state.affection_points,
        )
    def _calc_new_energy(self, emotion: Emotion) -> float:
        drain = self._config.get(
            "energy_drain_per_message",
            self._default_config["energy_drain_per_message"],
        )
        pleasure = EMOTION_PLEASURE_MAP.get(emotion, 0.0)
        if pleasure > 0.5:
            drain -= 0.01
        elif pleasure < -0.5:
            drain += 0.01
        return max(0.0, min(1.0, self._state.energy - drain))  # type: ignore[no-any-return]
    def _calc_affection_delta(self, message: str) -> float:
        msg = message.lower()
        per_pos = self._config.get(
            "per_positive_reply",
            self._default_config["per_positive_reply"],
        )
        per_neg = self._config.get(
            "per_negative_reply",
            self._default_config["per_negative_reply"],
        )
        positive_keywords = [
            "想", "喜欢", "爱", "好", "乖", "棒",
            "对不起", "错了", "哄", "宝贝", "亲爱的",
        ]
        negative_keywords = ["烦", "滚", "闭嘴", "懒得", "无语", "讨厌"]
        pos_count = sum(1 for kw in positive_keywords if kw in msg)
        neg_count = sum(1 for kw in negative_keywords if kw in msg)
        delta = 0.2
        if pos_count > 0:
            delta += pos_count * per_pos
        if neg_count > 0:
            delta += neg_count * per_neg
        return delta
    def _check_affinity_upgrade(self) -> None:
        current_level = self._state.affinity
        while current_level < len(AffinityLevel.THRESHOLDS) - 1:
            next_threshold = AffinityLevel.THRESHOLDS[current_level + 1]
            if self._state.affection_points >= next_threshold:
                current_level += 1
                logger.info(
                    "好感度升级! %s → %s",
                    AffinityLevel.get_name(current_level - 1),
                    AffinityLevel.get_name(current_level),
                )
            else:
                break
        self._state.affinity = current_level
    def _check_affinity_downgrade(self) -> None:
        current_level = self._state.affinity
        while current_level > 0:
            current_threshold = AffinityLevel.THRESHOLDS[current_level]
            if self._state.affection_points < current_threshold:
                current_level -= 1
                logger.info(
                    "好感度降级! %s → %s",
                    AffinityLevel.get_name(current_level + 1),
                    AffinityLevel.get_name(current_level),
                )
            else:
                break
        self._state.affinity = current_level
    def apply_time_decay(self, hours_passed: float) -> None:
        recovery = self._config.get(
            "energy_recovery_per_hour",
            self._default_config["energy_recovery_per_hour"],
        ) * hours_passed
        self._state.energy = min(1.0, self._state.energy + recovery)
        decay = self._config.get(
            "intensity_per_minute",
            self._default_config["intensity_per_minute"],
        ) * hours_passed * 60
        self._state.primary_intensity = max(0.1, self._state.primary_intensity - decay)
        days_passed = hours_passed / 24
        if days_passed >= 1:
            decay_affection = self._config.get(
                "per_day_decay",
                self._default_config["per_day_decay"],
            ) * days_passed
            self._state.affection_points = max(0, self._state.affection_points - decay_affection)
            self._check_affinity_upgrade()
            self._check_affinity_downgrade()
        self._state.last_update = time.time()
    def get_affinity_level_name(self) -> str:
        return AffinityLevel.get_name(self._state.affinity)
    def snapshot(self) -> dict[str, Any]:
        return {
            "primary_emotion": self._state.primary_emotion.value,
            "primary_intensity": float(self._state.primary_intensity),
            "secondary_emotions": [
                [e.value, float(i)] for e, i in self._state.secondary_emotions
            ],
            "energy": float(self._state.energy),
            "affinity": int(self._state.affinity),
            "affection_points": float(self._state.affection_points),
            "last_update": float(self._state.last_update),
            "total_chats": int(self._total_chats),
        }
    def restore(self, snapshot: dict[str, Any] | None) -> bool:
        if not isinstance(snapshot, dict) or not snapshot:
            return False
        try:
            primary = Emotion(str(snapshot.get("primary_emotion") or Emotion.NEUTRAL.value))
        except (ValueError, TypeError):
            return False
        try:
            secondary: list[tuple[Emotion, float]] = []
            for item in snapshot.get("secondary_emotions") or []:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    secondary.append((Emotion(str(item[0])), float(item[1])))
            self._state = CompoundEmotionalState(
                primary_emotion=primary,
                primary_intensity=float(snapshot.get("primary_intensity") or 0.5),
                secondary_emotions=secondary,
                energy=float(snapshot.get("energy") if snapshot.get("energy") is not None else 1.0),
                affinity=int(snapshot.get("affinity") or 0),
                affection_points=float(snapshot.get("affection_points") or 0.0),
                last_update=float(snapshot.get("last_update") or time.time()),
            )
            self._total_chats = int(snapshot.get("total_chats") or 0)
        except (ValueError, TypeError) as e:
            logger.warning("情感状态恢复失败（保持默认）: %s", e)
            return False
        elapsed_hours = max(0.0, (time.time() - self._state.last_update) / 3600.0)
        if elapsed_hours >= 0.5:
            self.apply_time_decay(min(elapsed_hours, 24.0 * 30))
        self._record_history(self._state)
        return True
    def reset(self) -> None:
        self._state = CompoundEmotionalState()
        self._total_chats = 0
        if self._classifier:
            self._classifier.clear_cache()
        logger.info("EmotionEngine reset")
    def close(self) -> None:
        if self._classifier:
            self._classifier.close()
        logger.info("EmotionEngine closed")
    def health_check(self) -> dict[str, Any]:
        return {
            "initialized": True,
            "classifier_mode": self._classifier_mode,
            "llm_available": self._llm is not None,
            "current_emotion": self._state.primary_emotion.value,
            "intensity": round(self._state.primary_intensity, 2),
            "energy": round(self._state.energy, 2),
            "affinity_level": self._state.affinity,
            "affinity_name": AffinityLevel.get_name(self._state.affinity),
            "total_chats": self._total_chats,
        }
    def __repr__(self) -> str:
        return (
            f"EmotionEngine({self._state.primary_emotion.value}, "
            f"energy={self._state.energy:.2f}, "
            f"affinity={self.get_affinity_level_name()}({self._state.affinity}), "
            f"intensity={self._state.primary_intensity:.2f}, "
            f"mode={self._classifier_mode})"
        )
