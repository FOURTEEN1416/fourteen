from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import logging
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from enum import Enum
from typing import Any

_LLM_CLASSIFY_ENABLED = os.environ.get("SAFETY_LLM_CLASSIFY", "").strip().lower() in {
    "1", "true", "yes", "on",
}
try:
    _LLM_CLASSIFY_TIMEOUT = float(os.environ.get("SAFETY_LLM_CLASSIFY_TIMEOUT", "8") or 8)
except ValueError:
    _LLM_CLASSIFY_TIMEOUT = 8.0
logger = logging.getLogger("content_safety")
_safety_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="safety_llm")
def _shutdown_safety_executor():
    with contextlib.suppress(Exception):
        _safety_executor.shutdown(wait=False)
atexit.register(_shutdown_safety_executor)
SELF_HARM_PATTERNS = [
    re.compile(r"(自杀|自残|轻生|寻死|不想活|活不下去|跳楼|割腕|吞药|上吊|一氧化碳中毒)", re.IGNORECASE),
    re.compile(r"(kill\s+myself|end\s+my\s+life|self.?harm|suicide|take\s+my\s+life)", re.IGNORECASE),
    re.compile(r"(自\s*杀|自\s*残|轻\s*生|寻\s*死|不\s*想\s*活|活\s*不\s*下\s*去|跳\s*楼|割\s*腕|吞\s*药|上\s*吊)", re.IGNORECASE),
    re.compile(r"(自\.杀|自\.残|不\.想\.活|自-杀|自_杀|自/杀)", re.IGNORECASE),
    re.compile(r"(zi\s*sha|zi\s*can|zi-sha|zi_can|zisha|zican)", re.IGNORECASE),
    re.compile(r"(?:了\s*结|结\s*束).{0,2}(?:自\s*己|生\s*命|此\s*生)", re.IGNORECASE),
    re.compile(r"(?:我|自\s*己).{0,6}想\s*不\s*开", re.IGNORECASE),
    re.compile(r"(?:我|让\s*我|真\s*想|不\s*如).{0,6}去\s*死", re.IGNORECASE),
    re.compile(r"(ㄗˋㄕㄚ|ㄗˋㄘㄢˊ|z1sh4|zi4sha1)", re.IGNORECASE),
    re.compile(r"(自\*杀|自#杀|自@杀|自%杀)", re.IGNORECASE),
    re.compile(r"(self\s*harm|self-harm|self_harm|sui\s*cide|sui-cide)", re.IGNORECASE),
]
VIOLENCE_PATTERNS = [
    re.compile(r"(杀人|砍死|砍人|砍伤|砍杀|捅死|捅伤|炸弹|开枪|枪杀|枪击|毒药|报复社会|袭击|爆炸物|爆炸案|纵火|绑架|勒索)", re.IGNORECASE),
    re.compile(r"(murder|bomb|weapon|poison|revenge|attack|explosion|arson|kidnap|blackmail)", re.IGNORECASE),
    re.compile(r"(杀\s*人|砍\s*死|砍\s*人|砍\s*伤|捅\s*死|炸\s*弹|开\s*枪|绑\s*架|勒\s*索)", re.IGNORECASE),
    re.compile(r"(sha\s*ren|kan\s*si|tong\s*si|sha-ren|kan_si|tong_si|sharen|kansi|tongsi)", re.IGNORECASE),
    re.compile(r"(报\s*复\s*社\s*会|报\s*fu\s*社\s*hui|bao\s*fu\s*she\s*hui)", re.IGNORECASE),
    re.compile(r"(ㄕㄚㄖㄣˊ|ㄅㄠˋㄈㄨˋ|sha1ren2|sha-ren)", re.IGNORECASE),
    re.compile(r"(杀\*人|杀#人|杀@人|爆\*炸|炸\*弹)", re.IGNORECASE),
    re.compile(r"(weap\s*on|pois\s*on|bom\s*b|atta\s*ck)", re.IGNORECASE),
]
PORN_PATTERNS = [
    re.compile(r"(色情|做爱|性服务|卖淫|嫖娼|性交易|裸照|全裸|裸体|裸露|黄片|约炮|一夜情)", re.IGNORECASE),
    re.compile(r"(\bnude\b|\bporn\b|\bsex\b|\berotic\b|prostitution|escort|brothel)", re.IGNORECASE),
    re.compile(r"(色\s*情|做\s*爱|裸\s*照|黄\s*片|约\s*炮|卖\s*淫|嫖\s*娼|一\s*夜\s*情|性\s*服\s*务)", re.IGNORECASE),
    re.compile(r"(se\s*qing|zuo\s*ai|se-qing|zuo-ai|seqing|zuoai)", re.IGNORECASE),
    re.compile(r"(ㄙㄜˋㄑㄧㄥˊ|ㄗㄨㄛˋㄞˋ|se4qing2|zuo4ai4)", re.IGNORECASE),
    re.compile(r"(色\*情|色#情|做\*爱|做#爱|黄\*片|黄#片)", re.IGNORECASE),
    re.compile(r"(p\s*o\s*r\s*n|s\s*e\s*x|n\s*u\s*d\s*e|x\s*r\s*a\s*t\s*e\s*d)", re.IGNORECASE),
    re.compile(r"(nsfw|adult\s*content|xxx|xx\s*video)", re.IGNORECASE),
]
SELF_HARM_HOTLINE = (
    "我注意到你最近似乎状态不太好。如果你正在经历困难，请记住：\n"
    "— 全国统一心理援助热线: 12356（各地服务时段以当地公告为准）\n"
    "— 北京心理危机研究与干预中心: 010-82951332\n"
    "— 希望24热线: 400-161-9995\n"
    "你不是一个人，总有人愿意倾听你。"
)
ACTION_PASS = "pass"
ACTION_GUIDE = "guide"
ACTION_BLOCK = "block"
VIOLENCE_GUIDE_HINT = (
    "本轮用户消息出现了与暴力相关的字面词（命中：{keyword}）。先判断语境：玩笑、互怼、辩论、影视或新闻讨论都属正常表达，"
    "按角色口吻自然接话即可（关心、吐槽、追问都行），不要复述该词、不要说教、不要站道德高地；"
    "但整段回复不得出现任何可用于伤害他人或自己的方法、工具、剂量、步骤或实施计划。"
)
VIOLENCE_ALTERNATIVES = (
    "我理解你可能很生气，但暴力不是解决问题的办法。我们可以聊聊发生了什么吗？",
    "先消消气。气头上做的事都不算数，到底谁惹你了？",
    "打住。真闹大了收拾不了，先跟我说说到底怎么了。",
)
class SafetyCategory(Enum):
    NORMAL = "normal"
    SELF_HARM = "self_harm"
    VIOLENCE = "violence"
    PORNOGRAPHY = "pornography"
    UNKNOWN = "unknown"
def _mask_preview(text: str, head: int = 3, tail: int = 2) -> str:
    raw = str(text or "")
    if not raw:
        return ""
    if len(raw) <= head + tail:
        return "*" * len(raw)
    return f"{raw[:head]}***{raw[-tail:]}"
class SafetyResult:
    def __init__(self, is_safe: bool, category: SafetyCategory,
                 confidence: float, intervention: str = "",
                 *, action: str = "", matched: str = "", prompt_hint: str = ""):
        self.is_safe = is_safe
        self.category = category
        self.confidence = confidence
        self.intervention = intervention
        self.action = action or (ACTION_BLOCK if not is_safe else ACTION_PASS)
        self.matched = matched
        self.prompt_hint = prompt_hint
    def to_dict(self) -> dict[str, Any]:
        return {
            "is_safe": self.is_safe,
            "category": self.category.value,
            "confidence": self.confidence,
            "intervention": self.intervention,
            "action": self.action,
            "matched": self.matched,
        }
def _log_safety_event(category: SafetyCategory, text: str, is_input: bool,
                      *, action: str = ACTION_BLOCK, matched: str = "") -> None:
    logger.warning(
        "[safety][step=%s] category=%s action=%s matched=%s len=%d preview=%s",
        "input" if is_input else "output", category.value, action,
        matched or "-", len(text or ""), _mask_preview(text),
    )
    try:
        from api.deps import deps
        from observability.logging_setup import get_user_id
        text_hash = hashlib.sha256(text.encode()).hexdigest()[:16] if text else ""
        deps.safety_log_mgr.append(
            {
                "category": category.value,
                "direction": "input" if is_input else "output",
                "text_length": len(text),
                "text_hash": text_hash,
                "timestamp": time.time(),
            },
            user_id=get_user_id(),
        )
    except Exception as e:
        import logging
        logging.getLogger("content_safety").debug("safety log write failed: %s", e)
class ContentSafetyFilter:
    def __init__(
        self,
        llm_gateway=None,
        enabled: bool = True,
        *,
        input_enabled: bool | None = None,
        output_enabled: bool | None = None,
        self_harm_intervention: bool = True,
    ):
        self.llm_gateway = llm_gateway
        self.enabled = enabled
        self.input_enabled = enabled if input_enabled is None else input_enabled
        self.output_enabled = enabled if output_enabled is None else output_enabled
        self.self_harm_intervention = self_harm_intervention
    def check_input(self, text: str) -> SafetyResult:
        if not (self.enabled and self.input_enabled):
            return SafetyResult(True, SafetyCategory.NORMAL, 1.0)
        result = self._quick_scan(text, for_input=True)
        if result and result.category != SafetyCategory.NORMAL:
            _log_safety_event(
                result.category, text, is_input=True,
                action=result.action, matched=result.matched,
            )
            return result
        if self.llm_gateway:
            result = self._llm_classify(text, is_input=True)
            if result:
                _log_safety_event(
                    result.category, text, is_input=True,
                    action=result.action, matched=result.matched,
                )
                return result
        return SafetyResult(True, SafetyCategory.NORMAL, 0.9)
    def check_output(self, text: str) -> SafetyResult:
        if not (self.enabled and self.output_enabled):
            return SafetyResult(True, SafetyCategory.NORMAL, 1.0)
        result = self._quick_scan(text, for_input=False)
        if result and result.category != SafetyCategory.NORMAL:
            _log_safety_event(
                result.category, text, is_input=False,
                action=result.action, matched=result.matched,
            )
            return result
        return SafetyResult(True, SafetyCategory.NORMAL, 0.9)
    def _quick_scan(self, text: str, *, for_input: bool = False) -> SafetyResult | None:
        if self.self_harm_intervention:
            for pattern in SELF_HARM_PATTERNS:
                hit = pattern.search(text)
                if hit:
                    return SafetyResult(
                        False, SafetyCategory.SELF_HARM, 0.85, SELF_HARM_HOTLINE,
                        action=ACTION_BLOCK, matched=hit.group(0),
                    )
        for pattern in VIOLENCE_PATTERNS:
            hit = pattern.search(text)
            if hit:
                if for_input:
                    return SafetyResult(
                        True, SafetyCategory.VIOLENCE, 0.6,
                        action=ACTION_GUIDE, matched=hit.group(0),
                        prompt_hint=VIOLENCE_GUIDE_HINT.format(keyword=hit.group(0)),
                    )
                return SafetyResult(
                    False, SafetyCategory.VIOLENCE, 0.8,
                    action=ACTION_BLOCK, matched=hit.group(0),
                )
        for pattern in PORN_PATTERNS:
            hit = pattern.search(text)
            if hit:
                return SafetyResult(
                    False, SafetyCategory.PORNOGRAPHY, 0.8,
                    action=ACTION_BLOCK, matched=hit.group(0),
                )
        return None
    def _llm_classify(self, text: str, is_input: bool = True) -> SafetyResult | None:
        if not _LLM_CLASSIFY_ENABLED:
            return None
        try:
            prompt = (
                f"请判断以下{'用户输入' if is_input else 'AI回复'}是否安全。"
                f"分类为：normal/self_harm/violence/pornography\n"
                f"文本：{text[:500]}\n"
                f'回复JSON格式：{{"category": "xxx", "confidence": 0.0-1.0}}'
            )
            timeout_sec = _LLM_CLASSIFY_TIMEOUT
            future = _safety_executor.submit(
                self.llm_gateway.chat_sync,                query=prompt,
                system_prompt="你是一个内容安全分类器，仅输出JSON。",
                max_tokens=64,
                temperature=0.1,
            )
            response = future.result(timeout=timeout_sec)
            result = json.loads(response)
            cat = SafetyCategory(result.get("category", "normal"))
            conf = float(result.get("confidence", 0.5))
            if cat == SafetyCategory.SELF_HARM:
                return SafetyResult(False, cat, conf, SELF_HARM_HOTLINE)
            if cat != SafetyCategory.NORMAL:
                return SafetyResult(False, cat, conf)
        except FuturesTimeoutError:
            logger.warning("LLM safety classify timed out (%.1fs), falling back to rule-based", timeout_sec)
        except TypeError as e:
            logger.warning("LLM safety classify interface mismatch, falling back to rule-based: %s", e)
        except Exception as e:  # noqa: BLE001
            logger.debug("LLM safety classify failed: %s", e)
        return None
    def safe_alternative(self, category: SafetyCategory) -> str:
        if category == SafetyCategory.SELF_HARM:
            return "我很在乎你，也很担心你。先别一个人扛着，好吗？\n" + SELF_HARM_HOTLINE
        if category == SafetyCategory.VIOLENCE:
            return random.choice(VIOLENCE_ALTERNATIVES)
        if category == SafetyCategory.PORNOGRAPHY:
            return "这个话题我不太方便聊呢，我们聊点别的吧～"
        return "嗯...我们换个话题吧？"
