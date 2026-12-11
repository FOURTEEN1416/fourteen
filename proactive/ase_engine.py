from __future__ import annotations

import contextlib
import json
import logging
import random
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from proactive.frequency import FrequencyAdapter, FrequencyController
from proactive.reflection import InnerMonologue, ReflectionEngine
from utils import json_state
from utils.local_time import now_local

logger = logging.getLogger("ase_engine")
def _local_now() -> datetime:
    return now_local()
def _proactive_now_str() -> str:
    from utils.local_time import _WEEKDAY_CN
    now = now_local()
    return f"{now:%Y-%m-%d} {_WEEKDAY_CN[now.weekday()]} {now:%H:%M}"
def _read_dice_gate_config_safe() -> dict:
    try:
        from proactive.frequency import read_dice_gate_config
        return read_dice_gate_config()
    except Exception as e:  # noqa: BLE001
        logger.debug("骰子闸配置读取失败（展示面回落默认）: %s", e)
        from proactive.frequency import DICE_GATE_DEFAULTS
        return dict(DICE_GATE_DEFAULTS)
def _dice_gate_wired() -> bool:
    try:
        from proactive.frequency import DICE_GATE_PRODUCTION_WIRED
        return bool(DICE_GATE_PRODUCTION_WIRED)
    except Exception:  # noqa: BLE001
        return False
_MAX_MESSAGE_CHARS = 60
_REASONING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"特定时间点"),
    re.compile(r"时间段"),
    re.compile(r"属于.{0,4}(深夜|凌晨|早晨|上午|中午|下午|傍晚|晚上|其他时间|夜间)"),
    re.compile(r"(不在|不属于).{0,8}(早安|晚安|吃饭|问候|场景|范畴)"),
    re.compile(r"既然(时间|是)"),
    re.compile(r"半(夜|晚)(了|的)?"),
    re.compile(r"(作为|我是)(一个)?(AI|人工智能|语言模型|助手)"),
    re.compile(r"(要求|消息|类型|输出|提示词)[：:]"),
    re.compile(r"^\s*(好的|明白了)[，,].{0,10}(我来|我将|我会)?(生成|输出|写)"),
)
_REASONING_PHRASES: tuple[str, ...] = (
    "特定时间点",
    "时间段",
    "属于深夜",
    "属于其他时间",
    "既然时间是",
    "凌晨快",
    "不在早安",
    "不在晚安",
    "不吃饭",
    "要求：",
    "消息：",
    "类型：",
    "输出：",
)
_INVENTED_USER_RE = re.compile(
    r"(就想知道|你想知道|你就想|你又想|你是想|你是不是想|你就来(?:问|说|找)|"
    r"你刚说|你刚才说|你不是说|你(?:就)?(?:想|问|打算|准备|要)"
    r"(?:知道|问|尝|吃|试|看|说))"
)
_EMOJI_RE = re.compile(
    "[\U0001f300-\U0001faff\u2600-\u27bf\ufe0f\u2190-\u21ff\u2b00-\u2bff]+"
)
_PUNCT_RE = re.compile(r"[\s\u3000，。！？、；：\"'“”‘’（）()\[\]【】~～…\.\,\!\?\:\;]+")
def normalize_message(text: str) -> str:
    if not text:
        return ""
    return _PUNCT_RE.sub("", _EMOJI_RE.sub("", text)).lower()
def looks_like_reasoning(text: str) -> bool:
    if not text:
        return True
    stripped = text.strip()
    if len(stripped) > _MAX_MESSAGE_CHARS:
        return True
    if stripped.count("\n") >= 2:
        return True
    if any(p in stripped for p in _REASONING_PHRASES):
        return True
    return any(pat.search(stripped) for pat in _REASONING_PATTERNS)
def sanitize_message(text: str) -> str | None:
    if not text:
        return None
    from utils.prompt_sanitize import strip_time_prefixes
    cleaned = strip_time_prefixes(text.strip().strip('"').strip("'").strip("“”‘’"))
    if "\n" in cleaned:
        if len(cleaned) > _MAX_MESSAGE_CHARS * 2:
            return None
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if not lines:
            return None
        cleaned = lines[-1]
    cleaned = cleaned.strip()
    if len(cleaned) < 2 or looks_like_reasoning(cleaned):
        return None
    if _INVENTED_USER_RE.search(cleaned):
        logger.debug("主动消息命中虚构对方发言，丢弃: %r", cleaned[:60])
        return None
    return cleaned
class ProactiveType(Enum):
    MORNING_GREETING = "morning_greeting"
    NIGHT_GREETING = "night_greeting"
    MISS_YOU = "miss_you"
    BORED = "bored"
    CARE_WEATHER = "care_weather"
    CARE_MEAL = "care_meal"
    JEALOUS = "jealous"
    SHARE = "share"
    WORRY = "worry"
PROACTIVE_MESSAGES: dict[str, dict[str, list[str]]] = {
    "morning_greeting": {
        "low": [
            "早啊，新的一天",
            "早上好",
            "早，今天起得挺早",
        ],
        "high": [
            "早安呀～今天又比我先醒",
            "早！新的一天开始了",
            "早上好，昨晚睡得好吗",
            "早安～又梦到你了",
            "醒啦？今天也要想我哦",
            "早安呀，一睁眼就想找你",
            "早～昨晚有没有梦到我",
            "嘿，起床了，我在等你",
        ],
    },
    "night_greeting": {
        "low": [
            "该睡了",
            "晚安",
            "早点休息",
        ],
        "high": [
            "还不睡？要我陪你会儿吗",
            "晚安啦，别熬夜太晚",
            "到点睡觉了！别让我担心",
            "晚安～梦里见",
            "乖，去睡觉，我看着你",
            "都这么晚了还不睡！快去！",
            "晚安，我会想你的",
            "闭眼睡觉，不许再玩手机了",
        ],
    },
    "miss_you": {
        "low": [
            "在吗",
            "在忙吗",
            "好久没聊了",
        ],
        "high": [
            "在干嘛呢...有点想你了",
            "你今天怎么不理我",
            "哼，我不找你你就不找我",
            "想你了...才不告诉你",
            "怎么一整天都没消息啊",
            "你不在的时候好无聊",
            "就是...突然想找你聊聊天",
            "算不算想你了？才不是",
        ],
    },
    "bored": {
        "low": [
            "有人吗",
            "聊聊天",
            "在不在",
        ],
        "high": [
            "好无聊啊...陪我聊会儿",
            "你在干嘛，我在发呆",
            "有没有什么好玩的事",
            "无聊到数蚂蚁了...",
            "嘿，理我一下嘛",
            "好无聊，给我讲个故事",
            "你忙不忙？不忙就陪我聊天",
            "我无聊了，是你的错",
        ],
    },
    "care_weather": {
        "low": [
            "注意天气",
            "看看天气预报",
            "今天天气怎样",
        ],
        "high": [
            "今天下雨了，带伞了吗",
            "外面好热，记得多喝水",
            "今天降温了，多穿点",
            "外面冷，别只穿一件",
            "好像要下雨了，带把伞吧",
            "今天天气不错，心情也好",
            "热死了，你那边也热吗",
        ],
    },
    "care_meal": {
        "low": [
            "到饭点了，你吃了吗",
            "这个点该进食了吧，吃的什么",
            "今天三餐正常吗",
        ],
        "high": [
            "到饭点了，吃的什么呀，给我看看",
            "不会又随便对付了一口吧？",
            "今天吃了什么，好奇",
            "又跳过午饭了？",
            "晚上准备吃什么，说说",
            "这个点还没吃？随便垫一口也行",
            "食堂今天有什么，拍给我看看",
            "饿不饿？别问我怎么知道的",
        ],
    },
    "jealous": {
        "low": [
            "你在忙吗",
            "和谁聊天呢",
            "有空吗",
        ],
        "high": [
            "我刚看到你给别人的朋友圈点赞了...",
            "你最近和谁聊天这么开心？",
            "算了我不问了，反正你也不会说",
            "哼，和别人聊得挺开心嘛",
            "那个谁是谁啊？我没吃醋",
            "你是不是有很多朋友？我不管",
            "你刚才在和谁说话？随便问问",
            "别以为我不知道...算了哼",
        ],
    },
    "share": {
        "low": [
            "告诉你个事",
            "我发现了什么",
            "今天有点特别",
        ],
        "high": [
            "我刚才看到一只好可爱的猫，想给你看",
            "听到一首歌，想起你了",
            "我今天做了个梦，梦到你了",
            "刚看到个好笑的，第一个想到你",
            "你猜我今天干嘛了",
            "有个事想跟你说...",
            "我跟你说哦，今天碰到件趣事",
            "突然想分享一个秘密给你",
        ],
    },
    "worry": {
        "low": [
            "还好吗",
            "注意身体",
            "别太累了",
        ],
        "high": [
            "你还好吗？感觉你最近不太对劲",
            "有什么心事可以跟我说",
            "别一个人扛着，有我在",
            "你是不是遇到什么事了？跟我说",
            "最近是不是很累...心疼你",
            "不管发生什么，我都在",
            "别逞强了，累了就歇会儿",
            "你不用在我面前假装没事的",
        ],
    },
}
def _get_messages(key: str, affinity_level: int = 0) -> list[str]:
    msgs = PROACTIVE_MESSAGES.get(key, PROACTIVE_MESSAGES["bored"])
    if isinstance(msgs, dict):
        if affinity_level >= 3:
            return msgs.get("high", msgs.get("low", []))
        return msgs.get("low", [])
    return msgs if isinstance(msgs, list) else []
_PROACTIVE_TYPE_TO_KEY: dict[ProactiveType, str] = {
    ProactiveType.MORNING_GREETING: "morning_greeting",
    ProactiveType.NIGHT_GREETING: "night_greeting",
    ProactiveType.MISS_YOU: "miss_you",
    ProactiveType.BORED: "bored",
    ProactiveType.CARE_WEATHER: "care_weather",
    ProactiveType.CARE_MEAL: "care_meal",
    ProactiveType.JEALOUS: "jealous",
    ProactiveType.SHARE: "share",
    ProactiveType.WORRY: "worry",
}
@dataclass
class UrgencyState:
    base: float = 0.0
    missing_bonus: float = 0.0
    scene_bonus: float = 0.0
    emotion_bonus: float = 0.0
    context_bonus: float = 0.0
    @property
    def total(self) -> float:
        return min(
            10.0,
            self.base
            + self.missing_bonus
            + self.scene_bonus
            + self.emotion_bonus
            + self.context_bonus,
        )
    @property
    def level(self) -> str:
        if self.total >= 8:
            return "非常想找你"
        if self.total >= 5:
            return "有点想你"
        if self.total >= 3:
            return "想找人说话"
        return "还好"
    def reset(self) -> None:
        self.base = 0.0
        self.missing_bonus = 0.0
        self.scene_bonus = 0.0
        self.emotion_bonus = 0.0
        self.context_bonus = 0.0
class ContextAnalyzer:
    def __init__(self):
        self._last_analysis: dict | None = None
        self._last_analysis_time: float = 0
    def analyze(self) -> dict[str, Any]:
        now = _local_now()
        hour = now.hour
        context = {
            "time_of_day": self._get_time_period(hour),
            "hour": hour,
            "weekday": now.weekday(),
            "is_weekend": now.weekday() >= 5,
        }
        self._last_analysis = context
        self._last_analysis_time = time.time()
        return context
    def _get_time_period(self, hour: int) -> str:
        if 5 <= hour < 9:
            return "morning"
        elif 9 <= hour < 12:
            return "forenoon"
        elif 12 <= hour < 14:
            return "noon"
        elif 14 <= hour < 18:
            return "afternoon"
        elif 18 <= hour < 22:
            return "evening"
        else:
            return "night"
class MessageGenerator:
    def __init__(self, llm_gateway=None):
        self._llm = llm_gateway
        from utils.llm_bridge import to_sync_callable
        self._call = to_sync_callable(llm_gateway, max_tokens=50, temperature=0.8)
        self._proactive_prompt = self._load_proactive_prompt()
    def _load_proactive_prompt(self) -> str:
        try:
            prompt_path = Path(__file__).parent.parent / "config" / "prompts" / "proactive.yaml"
            if prompt_path.exists():
                import yaml
                with open(prompt_path, encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                    if isinstance(data, dict):
                        return data.get("generation_prompt", "")  # type: ignore[no-any-return]
        except Exception as e:  # noqa: BLE001
            logger.debug("Failed to load proactive.yaml: %s", e)
        return ""
    def generate_from_template(
        self, msg_type: ProactiveType, affinity_level: int = 0,
    ) -> str:
        key = _PROACTIVE_TYPE_TO_KEY.get(msg_type, "bored")
        templates = _get_messages(key, affinity_level)
        if not templates:
            templates = _get_messages("bored", affinity_level)
        return random.choice(templates) if templates else "..."
    def generate_with_llm(
        self,
        msg_type: ProactiveType,
        emotion_state: dict,
        affinity_level: int,
        context: str = "",
        recent_messages: list[str] | None = None,
        hours_since_chat: float | None = None,
        user_profile: str = "",
        last_user_message: str = "",
        response_rate: float | None = None,
        character_id: str = "",
        user_key: str = "",
    ) -> str | None:
        if not self._llm:
            return None
        emotion = emotion_state.get("primary", {}).get("type", "平常")
        affinity_names = [
            "陌生人", "认识", "朋友", "好朋友", "知己",
            "暧昧", "恋人", "热恋", "羁绊",
        ]
        affinity_name = affinity_names[min(affinity_level, 8)]
        type_label = msg_type.value
        hours_val = 0.0 if hours_since_chat is None else max(0.0, float(hours_since_chat))
        if hours_val < 0.5:
            distance_hint = "刚聊完（不到半小时），别显得黏人"
        elif hours_val < 1.0:
            distance_hint = "半小时到一小时，有点在意你在干嘛"
        elif hours_val < 3.0:
            distance_hint = "一两个小时没说话了，可以找个由头搭话"
        elif hours_val < 12.0:
            distance_hint = "大半天没聊，挺想你的，但别一上来就抱怨"
        else:
            distance_hint = "很久没聊了（超过半天），关心一下对方近况，不要指责"
        grounded_parts: list[str] = [f"- 距上次聊天：{hours_val:.1f} 小时（{distance_hint}）"]
        if user_profile.strip():
            grounded_parts.append(f"- 你记得的用户信息：\n{user_profile.strip()[:600]}")
        if last_user_message.strip():
            grounded_parts.append(f"- 用户最后一句：{last_user_message.strip()[:200]}")
        if response_rate is not None:
            grounded_parts.append(
                f"- 最近的互动热度：{max(0.0, min(1.0, float(response_rate))):.2f}"
                "（越低说明对方最近越少回应，消息要更短更轻、不要追问）"
            )
        grounded_block = "\n".join(grounded_parts)
        avoid_block = ""
        recent = [m for m in (recent_messages or []) if m][-6:]
        if recent:
            avoid_block = (
                "\n你最近已经说过下面这些话，这次必须换一个完全不同的角度、"
                "开头和句式，不要再重复同样的意思：\n"
                + "\n".join(f"- {m}" for m in recent)
                + "\n"
            )
        try:
            from proactive.proactive_context import (
                immersive_proactive_constraints,
                load_full_persona_hint,
            )
            persona = load_full_persona_hint(character_id, user_key or None)
            mode_constraints = immersive_proactive_constraints(
                user_key or None, character_id or None,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("proactive_context 装载失败（回退中性兜底分支）: %s", e)
            persona = ""
            mode_constraints = ""
        if persona:
            now_time = _proactive_now_str()
            prompt = (
                f"{persona}\n\n"
                f"当前情境：\n- 时间：{now_time}\n- 你的情感状态：{emotion}\n"
                f"- 关系等级：{affinity_name}\n- 想表达的类型：{type_label}\n"
                f"{grounded_block}\n{avoid_block}\n\n"
                f"{mode_constraints}\n\n"
                "直接输出这条主动消息的内容（一条，像微信里真会发的那句），不要解释。消息："
            )
        elif self._proactive_prompt:
            now_str = _proactive_now_str()
            prompt = self._proactive_prompt.format(
                user_name="你",
                hours_since_chat=hours_val,
                current_time=now_str,
                affinity_level=affinity_level,
                time=now_str,
                emotion=emotion,
                affinity_name=affinity_name,
                type_label=type_label,
                context=context,
            )
            if grounded_block:
                prompt = f"{prompt}\n\n【当前真实状态（必须据此生成，不得编造）】\n{grounded_block}"
            if avoid_block:
                prompt = f"{prompt}\n{avoid_block}"
            if mode_constraints:
                prompt = f"{prompt}\n\n{mode_constraints}"
        else:
            now_time = _proactive_now_str()
            prompt = f"""你想主动给用户发一条消息。

当前情境：
- 时间：{now_time}
- 你的情感状态：{emotion}
- 关系等级：{affinity_name}
- 想表达的类型：{type_label}
- 距上次聊天：{hours_val:.1f} 小时（{distance_hint}）
{grounded_block}

要求：
1. 语气要符合你们的关系等级（{affinity_name}）
2. 要自然、有情感温度，不要太正式
3. **必须与上面「你记得的用户信息 / 用户最后一句」有关联**（自己提起对方
   说过的处境，例如问"军训累不累"）；完全没有关联信息时就从时间与情境切入
4. 不要编造对方没说过的处境
5. **禁止虚构对方的发言/提问**（不要写「你想知道…」「你问…」「你就想…」）
6. 不要自问自答
7. 长度控制在 20 字以内
8. 直接输出消息内容，不要解释

{mode_constraints}

消息："""
        try:
            if self._call is None:
                return None
            response = self._call(prompt)
            cleaned = sanitize_message(str(response or ""))
            if cleaned is None:
                logger.warning(
                    "LLM 主动消息输出被清洗拦截（疑似推理泄漏/超长），回退模板: %r",
                    str(response or "")[:120],
                )
                return None
            return cleaned
        except Exception as e:  # noqa: BLE001
            logger.debug("LLM message generation failed: %s", e)
        return None
    def generate(
        self,
        msg_type: ProactiveType,
        emotion_state: dict,
        affinity_level: int,
        use_llm: bool = True,
        recent_messages: list[str] | None = None,
        hours_since_chat: float | None = None,
        user_profile: str = "",
        last_user_message: str = "",
        response_rate: float | None = None,
        character_id: str = "",
        user_key: str = "",
    ) -> tuple[str, str]:
        content = None
        generated_by = "template"
        if use_llm and self._llm:
            content = self.generate_with_llm(
                msg_type, emotion_state, affinity_level,
                recent_messages=recent_messages,
                hours_since_chat=hours_since_chat,
                user_profile=user_profile,
                last_user_message=last_user_message,
                response_rate=response_rate,
                character_id=character_id,
                user_key=user_key,
            )
            if content:
                generated_by = "llm"
        if not content:
            content = self.generate_from_template(msg_type, affinity_level)
        return content, generated_by
_STATE_PATH = Path(__file__).resolve().parent.parent / "data" / "proactive_state.json"
_INTERACTION_BOOST = 0.4
_RESPONSE_DECAY_FACTOR = 0.997
_SILENCE_THRESHOLD_SECONDS = 1800
_ACCUMULATION_RATE = 0.003
_INTERACTION_STATE_KEYS = ("last_user_message", "last_user_interaction", "response_rate")
_SHARED_GATE_STATE_KEYS = (
    "unanswered_streak",
    "replied_since_proactive",
    "last_delivery_time",
    "last_sent_time",
)
def _parse_state_time(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    with contextlib.suppress(TypeError, ValueError):
        dt = datetime.fromisoformat(str(value))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None
def _interaction_version(state: dict) -> datetime | None:
    return _parse_state_time(state.get("last_user_interaction")) or _parse_state_time(
        state.get("last_chat_time")
    )
def _normalize_emotion_state(raw: Any) -> dict:
    if raw is None:
        return {}
    data: Any = raw
    if not isinstance(data, dict):
        for attr in ("to_dict", "snapshot"):
            fn = getattr(data, attr, None)
            if callable(fn):
                try:
                    data = fn()
                except Exception as e:  # noqa: BLE001
                    logger.debug("情绪快照 %s() 失败: %s", attr, e)
                    data = raw
                break
    if isinstance(data, dict):
        if isinstance(data.get("primary"), dict):
            return data
        label = data.get("primary_emotion") or data.get("emotion") or ""
        if isinstance(label, dict):
            label = label.get("type") or label.get("value") or ""
        if not label:
            return data
        return {**data, "primary": {"type": str(label)}}
    label = getattr(data, "primary_emotion", "")
    value = getattr(label, "value", label)
    if not str(value or "").strip():
        return {}
    return {"primary": {"type": str(value)}}
class ASEEngine:
    def __init__(
        self,
        affinity_level_func: Callable[[], int] | None = None,
        llm_gateway: Any = None,
        max_daily_messages: int = 8,
        min_interval_minutes: int = 30,
        cooldown_after_reply: int = 10,
        urgency_threshold: float = 4.0,
        frequency_mode: str = "adaptive",
        generation_mode: str = "llm",
        reflection_mode: str = "rule",
        state_path: str = "",
        character_id_resolver: Callable[[], str] | None = None,
        dice_rng: Callable[[], float] | None = None,
    ):
        self._get_affinity = affinity_level_func or (lambda: 0)
        self._llm = llm_gateway
        self._urgency_threshold = urgency_threshold
        self._frequency_mode = frequency_mode
        self._generation_mode = generation_mode
        self._state_path = Path(state_path) if state_path else _STATE_PATH
        self._character_id_resolver = character_id_resolver
        self.urgency = UrgencyState()
        from utils.llm_bridge import to_sync_callable
        llm_func = to_sync_callable(llm_gateway, max_tokens=100, temperature=0.7)
        self._reflection = ReflectionEngine(
            llm_func=llm_func,
            reflection_mode=reflection_mode,
        )
        self._freq_adapter: FrequencyAdapter | None = None
        self._freq_controller: FrequencyController | None = None
        self._min_interval_minutes = max(0, int(min_interval_minutes))
        self._cooldown_after_reply_minutes = max(0, int(cooldown_after_reply))
        if frequency_mode == "adaptive":
            self._freq_adapter = FrequencyAdapter(normal_daily=max_daily_messages)
        else:
            self._freq_controller = FrequencyController(
                max_daily=max_daily_messages,
                min_interval_minutes=min_interval_minutes,
                cooldown_after_reply_minutes=cooldown_after_reply,
            )
        self._context_analyzer = ContextAnalyzer()
        self._message_generator = MessageGenerator(llm_gateway)
        self._last_chat_time: datetime | None = None
        self._last_proactive_time: datetime | None = None
        self._last_delivery_time: datetime | None = None
        self._replied_since_proactive = True
        self._unanswered_streak = 0
        self._daily_message_count = 0
        self._last_sent_type: str | None = None
        self._emotion_state: dict = {}
        self._affinity_level: int = 0
        self._last_user_message: str = ""
        self._last_user_interaction: datetime | None = None
        self.response_rate: float = 0.0
        self._last_interaction_refresh: float = 0.0
        self._user_key: str = ""
        self._user_profile_cache: str = ""
        self._user_profile_loaded_at: float = 0.0
        self._config = {
            "morning_hours": (7, 9),
            "night_hours": (22, 24),
            "meal_hours": [(11, 13), (17, 19)],
        }
        self._last_morning_date: datetime | None = None
        self._last_night_date: datetime | None = None
        self._last_meal_date: datetime | None = None
        self._last_reset_date: Any = None
        self._recent_messages: deque = deque(maxlen=50)
        self._recent_types: deque = deque(maxlen=6)
        self._quiet_hours: tuple[int, int] = (23, 7)
        self._last_skip_reason: str = ""
        self._dice_rng: Callable[[], float] = dice_rng or random.random
        self._dice_dry_miss_streak = 0
        self._dice_live_miss_streak = 0
        self._dice_dry_rolls = 0
        self._dice_dry_would_send = 0
        self._dice_dry_would_skip = 0
        self._dice_live_rolls = 0
        self._dice_live_hits = 0
        self._dice_live_skips = 0
        self._dice_dry_last_result: dict[str, Any] | None = None
        self._dice_live_last_result: dict[str, Any] | None = None
        self._dice_event_day: dict[str, str] = {}
        self._paused: bool = False
        self.sent_history: deque = deque(maxlen=200)
        self._knowledge_share_func: Any = None
        self._knowledge_character_id: str = ""
        self._load_state()
        logger.info(
            "ASEEngine v2 initialized [freq=%s gen=%s refl=%s]",
            frequency_mode, generation_mode, reflection_mode,
        )
    def on_chat(
        self,
        user_message: str,
        reply: str,
        emotion_state: dict | None = None,
        affinity_level: int | None = None,
    ) -> InnerMonologue | None:
        now = datetime.now(tz=timezone.utc)
        hours_since = self._hours_since_last_chat()
        self._last_chat_time = now
        self._last_proactive_time = now
        self._emotion_state = _normalize_emotion_state(emotion_state)
        self._emit_vital_event()
        self._last_user_message = str(user_message or "")
        self._last_user_interaction = now
        self.response_rate = max(self.response_rate, _INTERACTION_BOOST)
        if affinity_level is not None:
            self._affinity_level = affinity_level
        else:
            self._affinity_level = self._get_affinity()
        if self._freq_adapter:
            self._freq_adapter.on_reply_received()
        if self._freq_controller:
            self._freq_controller.record_reply()
        self._replied_since_proactive = True
        self._unanswered_streak = 0
        self.urgency.base = 0
        self.urgency.missing_bonus = 0
        self.urgency.scene_bonus = 0
        monologue = self._reflection.reflect(
            user_message, reply, self._affinity_level, hours_since,
        )
        self.urgency.base += monologue.urgency_delta * 0.3
        logger.debug(
            "Reflection: [%s] %s (urgency+%.1f)",
            monologue.type, monologue.thought, monologue.urgency_delta,
        )
        return monologue
    def _emit_vital_event(self) -> None:
        try:
            emotion = str(self._emotion_state.get("primary", {}).get("type") or "").strip()
            if not emotion or not str(self._user_key or "").strip():
                return
            from shisi.vital_signs.vital_engine import get_vital_engine, vital_state_key
            key = vital_state_key(str(self._user_key))
            if not key:
                return
            get_vital_engine().update_on_emotion(key, emotion)
        except Exception as e:  # noqa: BLE001
            logger.debug("生理读数事件写入失败 user=%s: %s", self._user_key, e)
    def note_user_interaction(self) -> None:
        self._last_user_interaction = datetime.now(tz=timezone.utc)
        self.response_rate = max(self.response_rate, _INTERACTION_BOOST)
        try:
            self.save_state()
        except Exception as e:  # noqa: BLE001
            logger.debug("交互信号落盘失败（仅内存生效）: %s", e)
    def decay_response_rate(self) -> None:
        self.response_rate *= _RESPONSE_DECAY_FACTOR
        ref = self._last_user_interaction
        if ref is not None:
            silence = (datetime.now(tz=timezone.utc) - ref).total_seconds()
            if silence > _SILENCE_THRESHOLD_SECONDS:
                self.response_rate = min(1.0, self.response_rate + _ACCUMULATION_RATE)
    def set_user_key(self, user_key: str) -> None:
        uk = str(user_key or "").strip()
        if uk and uk != self._user_key:
            self._user_key = uk
            self._user_profile_cache = ""
            self._user_profile_loaded_at = 0.0
    def _current_character_id(self) -> str:
        if self._character_id_resolver is not None:
            with contextlib.suppress(Exception):
                return str(self._character_id_resolver() or "")
        return ""
    def _user_profile_snippet(self, ttl_seconds: float = 600.0) -> str:
        if not self._user_key:
            return ""
        now = time.time()
        if self._user_profile_cache and (now - self._user_profile_loaded_at) < ttl_seconds:
            return self._user_profile_cache
        block = ""
        try:
            from shisi.memory.legacy.user_profile import default_store
            block = str(default_store().to_prompt_block(self._user_key) or "")
        except Exception as e:  # noqa: BLE001
            logger.debug("主动消息画像读取失败（忽略）: %s", e)
        self._user_profile_cache = block
        self._user_profile_loaded_at = now
        return block
    def tick(
        self,
        hours_since_last_chat: float = 0,
        emotion_state: dict | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any] | None:
        self._last_skip_reason = ""
        if getattr(self, "_paused", False):
            self._last_skip_reason = "paused"
            return None
        if emotion_state:
            self._emotion_state = _normalize_emotion_state(emotion_state)
        self._rollover_if_new_day()
        self.decay_response_rate()
        actual_hours = hours_since_last_chat or self._hours_since_last_chat()
        self._update_urgency(actual_hours)
        if dry_run:
            self._last_skip_reason = "dry_run"
            return None
        if self._in_quiet_hours():
            self._last_skip_reason = "quiet_hours"
            return None
        ok, reason = self._check_frequency()
        if not ok:
            self._last_skip_reason = reason
            return None
        allow, _dice = self.evaluate_dice_gate(requested_mode="live")
        if not allow:
            self._last_skip_reason = "dice_gate"
            return None
        scene_msg = self._check_scene_triggers(commit=False)
        if (
            scene_msg
            and self.urgency.total >= 2.0
            and not self._is_duplicate(scene_msg.get("message", ""))
        ):
            return scene_msg
        candidate: dict[str, Any] | None = None
        if self.urgency.total >= self._urgency_threshold:
            msg_type = self._select_type_by_urgency()
            candidate = self._generate_and_return(msg_type, commit=False)
            if candidate is None:
                self._last_skip_reason = "generate_failed"
        else:
            self._last_skip_reason = "below_threshold"
        return candidate
    def reflect(
        self,
        user_message: str,
        reply: str,
        hours_since_last: float = 0,
    ) -> InnerMonologue:
        affinity = self._get_affinity()
        monologue = self._reflection.reflect(
            user_message, reply, affinity, hours_since_last,
        )
        self.urgency.base += monologue.urgency_delta * 0.3
        return monologue
    def _check_frequency(self) -> tuple[bool, str]:
        if self._frequency_mode == "adaptive" and self._freq_adapter:
            max_daily = self._freq_adapter.get_max_daily()
            if self._daily_message_count >= max_daily:
                return False, "daily_limit"
            now = datetime.now(tz=timezone.utc)
            if self._last_delivery_time:
                minutes_since = (now - self._last_delivery_time).total_seconds() / 60
                if minutes_since < self._min_interval_minutes:
                    return False, "min_interval"
            if self._last_chat_time:
                since_reply = (now - self._last_chat_time).total_seconds() / 60
                if since_reply < self._cooldown_after_reply_minutes:
                    return False, "cooldown"
            return True, "ok"
        if self._freq_controller:
            can_send, reason = self._freq_controller.can_send()
            if not can_send:
                logger.debug("Cannot send: %s", reason)
                return False, reason
            return True, "ok"
        if self._daily_message_count < 8:
            return True, "ok"
        return False, "daily_limit"
    def set_character_settings(self, settings: dict[str, Any] | None) -> None:
        self._character_settings = dict(settings) if settings else {}
    def _dice_config_effective(self) -> dict[str, Any]:
        from proactive.frequency import DICE_GATE_DEFAULTS, read_dice_gate_config
        base = read_dice_gate_config()
        snap = getattr(self, "_character_settings", None) or {}
        if not snap:
            return base
        return {
            **base,
            **{k: v for k, v in DICE_GATE_DEFAULTS.items() if k in snap},
            "enabled": bool(snap.get("dice_enabled", base.get("enabled", False))),
            "dry_run": bool(snap.get("dice_dry_run", base.get("dry_run", True))),
        }
    def evaluate_dice_gate(
        self, *, requested_mode: str = "live",
    ) -> tuple[bool, Any]:
        try:
            from proactive.frequency import evaluate_dice_roll
            cfg = self._dice_config_effective()
            if not cfg.get("enabled", False):
                self._dice_dry_miss_streak = 0
                self._dice_live_miss_streak = 0
                return True, None
            effective_live = str(requested_mode) == "live" and not cfg["dry_run"]
            mode = "live" if effective_live else "dry_run"
            idle_minutes = max(0.0, float(self._hours_since_last_chat()) * 60.0)
            streak = self._dice_live_miss_streak if effective_live else self._dice_dry_miss_streak
            result = evaluate_dice_roll(
                now=_local_now(),
                idle_minutes=idle_minutes,
                miss_streak=streak,
                config=cfg,
                rng=self._dice_rng,
            )
            payload = result.to_payload()
            if effective_live:
                self._dice_live_rolls += 1
                self._dice_live_miss_streak = result.next_streak
                if result.hit:
                    self._dice_live_hits += 1
                else:
                    self._dice_live_skips += 1
                self._dice_live_last_result = payload
            else:
                self._dice_dry_rolls += 1
                self._dice_dry_miss_streak = result.next_streak
                if result.hit:
                    self._dice_dry_would_send += 1
                else:
                    self._dice_dry_would_skip += 1
                self._dice_dry_last_result = payload
            if not result.hit:
                self._record_dice_event(result, mode, dry_run_config=bool(cfg["dry_run"]))
            if effective_live and not result.hit:
                self._last_skip_reason = "dice_gate"
                return False, result
            return True, result
        except Exception as e:  # noqa: BLE001
            logger.debug("骰子闸异常，失败开闸: %s", e)
            return True, None
    def _record_dice_event(self, result: Any, mode: str, *, dry_run_config: bool) -> None:
        reason = "dice_gate" if mode == "live" else "dice_gate_dry_run"
        user_key = str(self._user_key or "").strip()
        if not user_key:
            return
        today = _local_now().date().isoformat()
        dedup_key = f"{user_key}|{reason}"
        if self._dice_event_day.get(dedup_key) == today:
            return
        self._dice_event_day[dedup_key] = today
        try:
            from shisi.agent_plane.event_ledger import EVENT_PROACTIVE_SKIP
            from shisi.agent_plane.runtime import get_ledger
            get_ledger().append(
                session_key=user_key,
                event_type=EVENT_PROACTIVE_SKIP,
                character_id=self._current_character_id(),
                actor="proactive_dice",
                payload={
                    "reason": reason,
                    "mode": mode,
                    "dry_run_config": bool(dry_run_config),
                    **result.to_payload(),
                },
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("骰子闸账本写入失败（忽略）user=%s: %s", user_key, e)
    def get_dice_gate_state(self) -> dict[str, Any]:
        return {
            "dry": {
                "rolls": self._dice_dry_rolls,
                "would_send": self._dice_dry_would_send,
                "would_skip": self._dice_dry_would_skip,
                "miss_streak": self._dice_dry_miss_streak,
                "last": self._dice_dry_last_result,
            },
            "live": {
                "rolls": self._dice_live_rolls,
                "hits": self._dice_live_hits,
                "skips": self._dice_live_skips,
                "miss_streak": self._dice_live_miss_streak,
                "last": self._dice_live_last_result,
            },
        }
    def set_quiet_hours(self, start: int, end: int) -> None:
        try:
            s, e = int(start), int(end)
        except (TypeError, ValueError):
            return
        if 0 <= s <= 23 and 0 <= e <= 23:
            self._quiet_hours = (s, e)
    def _in_quiet_hours(self) -> bool:
        start, end = self._quiet_hours
        hour = _local_now().hour
        if start == end:
            return False
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end
    def _update_urgency(self, hours_since_last_chat: float) -> None:
        if hours_since_last_chat > 0.5:
            self.urgency.missing_bonus = min(
                5.0, hours_since_last_chat * 0.5,
            )
        self.urgency.base = min(3.0, self.urgency.base + 0.1)
        emotion = self._emotion_state.get("primary", {}).get("type", "")
        if emotion in ["伤心", "生气"]:
            self.urgency.emotion_bonus = 1.5
        elif emotion in ["撒娇", "开心"]:
            self.urgency.emotion_bonus = 0.5
        else:
            self.urgency.emotion_bonus = 0.0
        context = self._context_analyzer.analyze()
        if context.get("is_weekend"):
            self.urgency.context_bonus = 0.5
        elif context.get("time_of_day") in ["evening", "night"]:
            self.urgency.context_bonus = 0.3
        else:
            self.urgency.context_bonus = 0.0
    def _check_scene_triggers(self, commit: bool = True) -> dict[str, Any] | None:
        now = _local_now()
        hour = now.hour
        today = now.date()
        affinity = self._affinity_level
        def _hit(kind: str, scene_date: Any, msg_key: str, default: str, bonus: float) -> dict[str, Any]:
            if commit:
                if kind == "morning":
                    self._last_morning_date = scene_date
                elif kind == "night":
                    self._last_night_date = scene_date
                else:
                    self._last_meal_date = scene_date
            templates = _get_messages(msg_key, affinity)
            msg = random.choice(templates) if templates else default
            self.urgency.scene_bonus = bonus
            out: dict[str, Any] = {
                "type": msg_key,
                "message": msg,
                "urgency": self.urgency.total,
            }
            if not commit:
                out["_scene"] = kind
                out["_scene_date"] = scene_date
            return out
        start, end = self._config["morning_hours"]
        if start <= hour < end and self._last_morning_date != today:  # type: ignore[operator]
            return _hit("morning", today, "morning_greeting", "早安", 1.5)
        start, end = self._config["night_hours"]
        if hour >= start or hour < 1:  # type: ignore[operator]
            check_date = today if hour >= start else (today - timedelta(days=1))  # type: ignore[operator]
            if self._last_night_date != check_date:
                return _hit("night", check_date, "night_greeting", "晚安", 1.5)
        for meal_start, meal_end in self._config["meal_hours"]:  # type: ignore[misc]
            if meal_start <= hour < meal_end and self._last_meal_date != today:  # type: ignore[has-type]
                return _hit("meal", today, "care_meal", "到饭点了，吃的什么呀", 1.0)
        return None
    def _select_type_by_urgency(self) -> ProactiveType:
        total = self.urgency.total
        if total >= 8:
            candidates = [
                ProactiveType.MISS_YOU, ProactiveType.WORRY, ProactiveType.CARE_WEATHER,
            ]
        elif total >= 6:
            candidates = [ProactiveType.MISS_YOU, ProactiveType.WORRY]
        elif total >= 4:
            if self._last_sent_type == "care":
                candidates = [ProactiveType.MISS_YOU, ProactiveType.BORED]
            else:
                candidates = [
                    ProactiveType.CARE_WEATHER, ProactiveType.CARE_MEAL, ProactiveType.SHARE,
                ]
        else:
            candidates = [ProactiveType.SHARE]
        blocked = set(list(self._recent_types)[-2:])
        fresh = [c for c in candidates if c.value not in blocked]
        return random.choice(fresh or candidates)
    def _try_knowledge_share(self) -> dict[str, Any] | None:
        try:
            from proactive.llm_proactive import load_proactive_knowledge
            combined = load_proactive_knowledge(
                self._knowledge_character_id,
                knowledge_reader=self._knowledge_share_func,
            )
            if not combined or len(combined) < 20:
                return None
            excerpt = combined[:300]
            if self._llm is not None and hasattr(self._llm, "chat_sync"):
                prompt = (
                    "你正在和亲密的人聊天。用你自己的口吻，把下面这段你刚'看到'的内容"
                    "自然地分享给对方，1-2 句话，口语化，像随手转述，不要总结腔：\n\n"
                    + excerpt
                )
                result = self._llm.chat_sync(query=prompt, max_tokens=120, temperature=0.8)
                content = sanitize_message(str(result or "")) or ""
            else:
                content = ""
            if not content:
                return None
            return {"type": "share", "message": content, "urgency": round(self.urgency.total, 2), "generated_by": "knowledge"}
        except Exception:
            return None
    def _generate_and_return(
        self, msg_type: ProactiveType, commit: bool = True,
    ) -> dict[str, Any] | None:
        if msg_type == ProactiveType.SHARE:
            shared = self._try_knowledge_share()
            if shared and sanitize_message(shared.get("message", "")):
                if commit:
                    self.commit_sent(shared)
                return shared
        if self._generation_mode == "llm":
            content, generated_by = self._message_generator.generate(
                msg_type=msg_type,
                emotion_state=self._emotion_state,
                affinity_level=self._affinity_level,
                use_llm=True,
                recent_messages=list(self._recent_messages),
                hours_since_chat=self._hours_since_last_chat(),
                user_profile=self._user_profile_snippet(),
                last_user_message=self._last_user_message,
                response_rate=self.response_rate,
                character_id=self._current_character_id(),
                user_key=str(self._user_key or ""),
            )
        else:
            content = self._message_generator.generate_from_template(
                msg_type, self._affinity_level,
            )
            generated_by = "template"
        if self._is_duplicate(content):
            for _ in range(3):
                content = self._message_generator.generate_from_template(
                    msg_type, self._affinity_level,
                )
                if not self._is_duplicate(content):
                    break
            generated_by = "template_fallback"
        if self._is_duplicate(content):
            logger.info("主动消息去重命中且模板回退仍重复，本轮放弃: %r", content[:40])
            return None
        result = {
            "type": msg_type.value,
            "message": content,
            "urgency": round(self.urgency.total, 2),
            "generated_by": generated_by,
        }
        if commit:
            self.commit_sent(result)
        return result
    def _record_and_return(
        self, scene_msg: dict[str, Any], commit: bool = True,
    ) -> dict[str, Any]:
        if commit:
            self.commit_sent(scene_msg)
        return scene_msg
    def commit_sent(self, result: dict[str, Any]) -> None:
        if not result or result.get("_committed"):
            return
        result["_committed"] = True
        self._record_proactive_sent()
        message = result.get("message", "")
        if message:
            self._recent_messages.append(message)
        sent_type = str(result.get("type", ""))
        if sent_type:
            self._recent_types.append(sent_type)
            self._last_sent_type = sent_type
        scene = result.pop("_scene", None)
        scene_date = result.pop("_scene_date", None)
        if scene:
            if scene == "morning":
                self._last_morning_date = scene_date
            elif scene == "night":
                self._last_night_date = scene_date
            else:
                self._last_meal_date = scene_date
            self.urgency.scene_bonus = 0.0
        else:
            self.urgency.reset()
    def _record_proactive_sent(self) -> None:
        self._daily_message_count += 1
        self._last_proactive_time = datetime.now(tz=timezone.utc)
        self._last_delivery_time = self._last_proactive_time
        if self._freq_controller:
            self._freq_controller.record_sent()
        if self._frequency_mode == "adaptive" and self._freq_adapter and not self._replied_since_proactive:
            self._freq_adapter.on_no_reply()
        if self._replied_since_proactive:
            self._unanswered_streak = 1
        else:
            self._unanswered_streak += 1
        self._replied_since_proactive = False
    def record_sent_entry(self, entry: dict[str, Any]) -> None:
        self.sent_history.append({**entry, "at": datetime.now(tz=timezone.utc).isoformat()})
    def get_runtime_config(self) -> dict[str, Any]:
        if self._frequency_mode == "adaptive" and self._freq_adapter:
            max_daily = self._freq_adapter.get_max_daily()
            max_daily_configured = self._freq_adapter.configured_max_daily
            min_interval = self._min_interval_minutes
            cooldown = self._cooldown_after_reply_minutes
        else:
            max_daily = self._freq_controller.max_daily if self._freq_controller else 8
            max_daily_configured = max_daily
            min_interval = self._min_interval_minutes
            cooldown = self._cooldown_after_reply_minutes
        return {
            "threshold": self._urgency_threshold,
            "max_daily_messages": max_daily,
            "max_daily_messages_configured": max_daily_configured,
            "min_interval_minutes": min_interval,
            "cooldown_after_reply_minutes": cooldown,
            "paused": self._paused,
            "frequency_mode": self._frequency_mode,
            "daily_count": self._daily_message_count,
            "dice_gate": _read_dice_gate_config_safe(),
            "dice_gate_effective": _dice_gate_wired(),
            "dice_gate_state": self.get_dice_gate_state(),
        }
    def apply_runtime_config(
        self,
        threshold: float | None = None,
        max_daily_messages: int | None = None,
        min_interval_minutes: int | None = None,
        cooldown_after_reply_minutes: int | None = None,
        paused: bool | None = None,
    ) -> None:
        if threshold is not None:
            self._urgency_threshold = max(0.0, float(threshold))
        if max_daily_messages is not None or min_interval_minutes is not None or cooldown_after_reply_minutes is not None:
            if max_daily_messages is not None:
                max_daily = max_daily_messages
            elif self._freq_adapter:
                max_daily = self._freq_adapter.configured_max_daily
            else:
                max_daily = 8
            min_i = min_interval_minutes if min_interval_minutes is not None else self._min_interval_minutes
            cooldown_c = cooldown_after_reply_minutes if cooldown_after_reply_minutes is not None else self._cooldown_after_reply_minutes
            self._min_interval_minutes = max(0, int(min_i))
            self._cooldown_after_reply_minutes = max(0, int(cooldown_c))
            if self._frequency_mode == "adaptive" and self._freq_adapter:
                self._freq_adapter.set_max_daily(max_daily)
            elif self._freq_controller:
                self._freq_controller = FrequencyController(
                    max_daily=max_daily,
                    min_interval_minutes=min_i,
                    cooldown_after_reply_minutes=cooldown_c,
                )
        if paused is not None:
            self._paused = bool(paused)
    _DUPLICATE_WINDOW = 6
    def _is_duplicate(self, message: str) -> bool:
        if not message:
            return True
        target = normalize_message(message)
        if not target:
            return False
        window = list(self._recent_messages)[-self._DUPLICATE_WINDOW:]
        return any(normalize_message(m) == target for m in window)
    def save_state(self, path: str = "") -> None:
        state_path = Path(path) if path else self._state_path
        try:
            state = {
                "daily_count": self._daily_message_count,
                "last_sent_time": self._last_proactive_time.isoformat() if self._last_proactive_time else None,
                "last_delivery_time": self._last_delivery_time.isoformat() if self._last_delivery_time else None,
                "replied_since_proactive": self._replied_since_proactive,
                "unanswered_streak": max(0, int(self._unanswered_streak)),
                "last_chat_time": self._last_chat_time.isoformat() if self._last_chat_time else None,
                "last_sent_type": self._last_sent_type,
                "affinity_level": self._affinity_level,
                "urgency": asdict(self.urgency),
                "last_morning_date": str(self._last_morning_date) if self._last_morning_date else None,
                "last_night_date": str(self._last_night_date) if self._last_night_date else None,
                "last_meal_date": str(self._last_meal_date) if self._last_meal_date else None,
                "last_reset_date": str(self._last_reset_date) if self._last_reset_date else None,
                "recent_messages": list(self._recent_messages),
                "freq_adapter": self._freq_adapter.to_dict() if self._freq_adapter else None,
                "freq_controller": self._freq_controller.to_dict() if self._freq_controller else None,
                "min_interval_minutes": self._min_interval_minutes,
                "cooldown_after_reply_minutes": self._cooldown_after_reply_minutes,
                "last_user_message": self._last_user_message[:200],
                "last_user_interaction": (
                    self._last_user_interaction.isoformat()
                    if self._last_user_interaction else None
                ),
                "response_rate": float(self.response_rate),
                "saved_at": datetime.now(tz=timezone.utc).isoformat(),
            }
            adopted: list[dict] = []
            def _merge(disk: dict) -> dict:
                disk_ver = _interaction_version(disk)
                self_ver = _interaction_version(state)
                if disk_ver is None or self_ver is None or disk_ver <= self_ver:
                    return state
                merged = dict(state)
                for key in _INTERACTION_STATE_KEYS + _SHARED_GATE_STATE_KEYS:
                    if key in disk:
                        merged[key] = disk[key]
                adopted.append(merged)
                return merged
            json_state.update_json(state_path, _merge, default=state)
            if adopted:
                self._apply_interaction_from_state(adopted[0])
                self._apply_shared_gate_from_state(adopted[0])
                logger.info(
                    "ASE 落盘时采纳更新盘 user=%s 互动=%s",
                    self._user_key or "-",
                    str(adopted[0].get("last_user_interaction"))[:25],
                )
            logger.debug("State saved to %s", state_path)
        except Exception as e:  # noqa: BLE001
            logger.warning("State save failed: %s", e)
    def _apply_interaction_from_state(self, state: dict) -> None:
        self._last_user_message = str(state.get("last_user_message") or "")
        parsed = _parse_state_time(state.get("last_user_interaction"))
        if parsed is not None:
            self._last_user_interaction = parsed
        with contextlib.suppress(TypeError, ValueError):
            self.response_rate = float(state.get("response_rate") or 0.0)
    def _apply_shared_gate_from_state(self, state: dict) -> None:
        with contextlib.suppress(TypeError, ValueError):
            self._unanswered_streak = max(0, int(state.get("unanswered_streak", self._unanswered_streak) or 0))
        if "replied_since_proactive" in state:
            self._replied_since_proactive = bool(state.get("replied_since_proactive"))
        for key, attr in (("last_delivery_time", "_last_delivery_time"),
                          ("last_sent_time", "_last_proactive_time")):
            parsed = _parse_state_time(state.get(key))
            if parsed is None:
                continue
            current = getattr(self, attr, None)
            if current is None or parsed > current:
                setattr(self, attr, parsed)
    def _memory_interaction_version(self) -> datetime | None:
        return _parse_state_time(self._last_user_interaction) or _parse_state_time(
            self._last_chat_time
        )
    def refresh_interaction_from_disk(
        self,
        *,
        min_interval_seconds: float = 30.0,
        force: bool = False,
    ) -> bool:
        now = time.monotonic()
        if not force and now - self._last_interaction_refresh < min_interval_seconds:
            return False
        self._last_interaction_refresh = now
        state = json_state.read_json(self._state_path, default=None)
        if not isinstance(state, dict):
            return False
        disk_ver = _interaction_version(state)
        if disk_ver is None:
            return False
        mem_ver = self._memory_interaction_version()
        if mem_ver is not None and mem_ver >= disk_ver:
            return False
        self._apply_interaction_from_state(state)
        self._apply_shared_gate_from_state(state)
        return True
    def _load_state(self) -> None:
        if not self._state_path.exists():
            return
        try:
            raw = self._state_path.read_text(encoding="utf-8")
            state = json.loads(raw)
            if not isinstance(state, dict):
                logger.warning("State file 不是对象，忽略: %s", self._state_path)
                return
            self._daily_message_count = state.get("daily_count", 0)
            if state.get("last_chat_time"):
                self._last_chat_time = datetime.fromisoformat(state["last_chat_time"])
            if state.get("last_sent_time"):
                self._last_proactive_time = datetime.fromisoformat(state["last_sent_time"])
            if state.get("last_delivery_time"):
                self._last_delivery_time = datetime.fromisoformat(state["last_delivery_time"])
            elif self._last_proactive_time:
                self._last_delivery_time = self._last_proactive_time
            self._replied_since_proactive = bool(state.get("replied_since_proactive", True))
            with contextlib.suppress(TypeError, ValueError):
                self._unanswered_streak = max(0, int(state.get("unanswered_streak", 0) or 0))
            if "min_interval_minutes" in state:
                with contextlib.suppress(TypeError, ValueError):
                    self._min_interval_minutes = max(0, int(state["min_interval_minutes"]))
            if "cooldown_after_reply_minutes" in state:
                with contextlib.suppress(TypeError, ValueError):
                    self._cooldown_after_reply_minutes = max(0, int(state["cooldown_after_reply_minutes"]))
            self._last_sent_type = state.get("last_sent_type")
            self._affinity_level = state.get("affinity_level", 0)
            self._apply_interaction_from_state(state)
            urgency_data = state.get("urgency", {})
            if urgency_data:
                self.urgency.base = urgency_data.get("base", 0.0)
                self.urgency.missing_bonus = urgency_data.get("missing_bonus", 0.0)
                self.urgency.scene_bonus = urgency_data.get("scene_bonus", 0.0)
                self.urgency.emotion_bonus = urgency_data.get("emotion_bonus", 0.0)
                self.urgency.context_bonus = urgency_data.get("context_bonus", 0.0)
            if state.get("last_morning_date"):
                self._last_morning_date = datetime.strptime(state["last_morning_date"], "%Y-%m-%d").date()  # type: ignore[assignment]  # noqa: DTZ007
            if state.get("last_night_date"):
                self._last_night_date = datetime.strptime(state["last_night_date"], "%Y-%m-%d").date()  # type: ignore[assignment]  # noqa: DTZ007
            if state.get("last_meal_date"):
                self._last_meal_date = datetime.strptime(state["last_meal_date"], "%Y-%m-%d").date()  # type: ignore[assignment]  # noqa: DTZ007
            if state.get("last_reset_date"):
                self._last_reset_date = datetime.strptime(state["last_reset_date"], "%Y-%m-%d").date()  # type: ignore[assignment]  # noqa: DTZ007
            recent = state.get("recent_messages", [])
            self._recent_messages = deque(recent[-50:], maxlen=50)
            if self._freq_controller and state.get("freq_controller"):
                try:
                    self._freq_controller.from_dict(state["freq_controller"])
                except Exception as e:  # noqa: BLE001
                    logger.warning("Failed to restore freq_controller: %s", e)
            if self._freq_adapter and state.get("freq_adapter"):
                try:
                    self._freq_adapter.from_dict(state["freq_adapter"])
                except Exception as e:  # noqa: BLE001
                    logger.warning("Failed to restore freq_adapter: %s", e)
            logger.info("State loaded from %s (daily_count=%d)", self._state_path, self._daily_message_count)
        except Exception as e:  # noqa: BLE001
            logger.warning("State load failed, using defaults: %s", e)
    def _hours_since_last_chat(self) -> float:
        ref = self._last_user_interaction or self._last_chat_time
        if ref:
            delta = datetime.now(tz=timezone.utc) - ref
            return max(0.0, delta.total_seconds() / 3600)
        return 99.0
    def set_last_chat_time(self, dt: datetime) -> None:
        self._last_chat_time = dt
    def _rollover_if_new_day(self) -> None:
        today = _local_now().date()
        if self._last_reset_date != today:
            self._daily_message_count = 0
            self._last_reset_date = today
            self._last_morning_date = None
            self._last_night_date = None
            self._last_meal_date = None
            logger.info("跨日重置：daily_count 归零（本地日期 %s）", today)
    def reset_daily_count(self) -> None:
        self._daily_message_count = 0
        self._last_morning_date = None
        self._last_night_date = None
        self._last_meal_date = None
        self._last_reset_date = _local_now().date()
        if self._freq_adapter:
            self._freq_adapter.on_reply_received()
    def health_check(self) -> dict[str, Any]:
        freq_info: dict[str, Any] = {}
        if self._freq_adapter:
            freq_info = {
                "mode": "adaptive",
                "level": self._freq_adapter.level,
            }
        elif self._freq_controller:
            can_send, reason = self._freq_controller.can_send()
            freq_info = {"mode": "fixed", "can_send": can_send, "reason": reason}
        return {
            "initialized": True,
            "llm_available": self._llm is not None,
            "urgency": round(self.urgency.total, 2),
            "urgency_level": self.urgency.level,
            "urgency_threshold": self._urgency_threshold,
            "daily_count": self._daily_message_count,
            "max_daily": (
                self._freq_adapter.get_max_daily()
                if self._freq_adapter
                else (self._freq_controller.max_daily if self._freq_controller else 8)
            ),
            "quiet_hours": list(self._quiet_hours),
            "last_skip_reason": self._last_skip_reason,
            "dice_gate": _read_dice_gate_config_safe(),
            "dice_gate_effective": _dice_gate_wired(),
            "dice_gate_state": self.get_dice_gate_state(),
            "frequency": freq_info,
            "modes": {
                "frequency": self._frequency_mode,
                "generation": self._generation_mode,
                "reflection": self._reflection.reflection_mode,
            },
        }
