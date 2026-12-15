from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("fact_extractor")
FACT_CATEGORIES = [
    "preference",
    "habit",
    "event",
    "personal",
    "relationship",
    "work",
    "health",
    "commitment",
    "general",
]
PATTERNS = {
    "preference": [
        r"(?:喜欢|爱[好]?|最[爱喜]|超[级]?[喜爱]).{0,20}(?:吃|喝|玩|去|看|听|做|打)",
        r"(?:不[喜爱]|讨厌|受不了).{0,20}",
    ],
    "habit": [
        r"(?:每天|平时|经常|总是|习惯).{0,30}(?:睡觉|起床|吃饭|运动|工作|学习|打游戏)",
        r"(?:熬夜|早起|午睡|健身|跑步)",
    ],
    "event": [
        r"(?:下周|明天|后天|下个月|这周末|周末).{0,30}(?:去|要|打算|准备|计划)",
        r"(?:出差|旅行|搬家|考试|面试|约会|聚会)",
    ],
    "personal": [
        r"(?:我[叫是]|名字).{0,10}",
        r"(?:住在|来自|家在).{0,15}",
        r"(?:今年|岁|出生).{0,10}",
    ],
    "work": [
        r"(?:上班|工作|公司|同事|老板|项目|加班)",
        r"(?:学生|上学|考试|专业|毕业|学校)",
    ],
    "health": [
        r"(?:生病|感冒|发烧|头疼|肚子疼|不舒服|医院|吃药)",
        r"(?:失眠|睡不着|累|疲惫|乏力)",
    ],
    "commitment": [
        r"(?:提醒我|叫我|喊我|叫醒我|催我)[^。！？\n]{0,20}(?:起床|吃饭|睡觉|上班|上课|打卡|带|交|回)",
        r"(?:明早|明天早上|明天|今晚|睡前|下班|到点|早上)?\s*\d{1,2}[:：点]\d{0,2}[^。！？\n]{0,20}(?:叫我|提醒|喊我|叫醒)",
        r"(?:记得|别忘了)[^。！？\n]{0,10}(?:带|交|回|吃|吃药|打卡|上课|上班)[^。！？\n]{0,15}",
        r"(?:说好了|说定了|约好|答应[了你]?)[^。！？\n]{2,40}",
    ],
}
_COMMITMENT_MIN_LEN = 8
_COMMITMENT_FORBID = re.compile(r"^(?:叫我|叫我起床|提醒我|记得|明天要|后天也要|记得多少)[，。！？!?,.\s]*$")
_META_FACT = re.compile(
    r"(?:用户|该用户|对方).{0,16}(?:AI|ai|人工智能|模型|系统|在线|聊天|发消息)"
    r"|(?:在线|深夜|半夜).{0,10}(?:找|和|与|跟).{0,8}(?:AI|ai|聊天)"
    r"|(?:AI|人工智能).{0,8}(?:聊天|对话)"
)
def _humanize_fact(text: str) -> str:
    """把第三人称/系统视角的事实改成她对用户说话的口吻。"""
    s = str(text or "").strip()
    s = re.sub(r"^(?:用户|该用户|对方|他|她)\s*[：:，,]?\s*", "你", s)
    s = s.replace("该用户", "你").replace("用户", "你").replace("对方", "你")
    s = re.sub(r"(?:找|和|与|跟)\s*AI\s*(?:聊天|对话)", "找我聊天", s)
    s = s.replace("AI", "我")
    return s.strip()
def normalize_commitment_text(text: str) -> str | None:
    s = str(text or "").strip()
    if len(s) < _COMMITMENT_MIN_LEN:
        return None
    if _COMMITMENT_FORBID.match(s):
        return None
    if re.search(r"(叫|提醒|喊|催)$", s) and len(s) < 20:
        return None
    return s
class FactExtractor:
    def __init__(self, llm_func: Callable | None = None):
        self.llm_func = llm_func
    def extract_facts(self, user_messages: list[str]) -> list[dict[str, Any]]:
        facts = (
            self._extract_with_llm(user_messages)
            if self.llm_func
            else self._extract_with_rules(user_messages)
        )
        out = []
        for f in facts or []:
            if not isinstance(f, dict):
                continue
            cat = str(f.get("category") or "general")
            fact = _humanize_fact(str(f.get("fact") or ""))
            if not fact or _META_FACT.search(fact):
                continue
            if cat == "commitment":
                norm = normalize_commitment_text(fact)
                if not norm:
                    continue
                f = dict(f)
                f["fact"] = norm
            else:
                f = dict(f)
                f["fact"] = fact
            try:
                from utils.prompt_sanitize import is_injectable_fact
                if fact and not is_injectable_fact(f["fact"] if cat == "commitment" else fact):
                    continue
            except Exception:  # noqa: BLE001
                pass
            out.append(f)
        return out
    def _extract_with_llm(self, messages: list[str]) -> list[dict[str, Any]]:
        if not self.llm_func or not messages:
            return []
        text = json.dumps([{"source_index": i, "speaker": "user", "content": text} for i, text in enumerate(messages)], ensure_ascii=False)
        prompt = f"""从以下对话中提取关于用户的事实信息。
只提取明确提到的、有具体内容的事实。
发送者不等于事件主体；引用、转述、假设、小说角色的话不得当成用户经历。
否定不能丢，日期不能混；相对日期无法确定时保留原表述，不推断具体日期。
每条 fact 都用“你……”开头，像她在心里记着你；不要写“用户”“角色”“该用户”“对方”。
不要记录系统行为、在线状态、模型/AI、聊天软件本身；只记与你有关的具体生活、偏好、习惯、关系和约定。
对每个事实给出类别、置信度(0~1)和话题标签 topics。

输出 JSON 数组格式：
[
  {{"fact": "你爱吃火锅", "category": "preference", "confidence": 0.9, "topics": ["美食", "火锅"]}},
  {{"fact": "你约了我明早叫你起床", "category": "commitment", "confidence": 0.95, "topics": ["起床", "约定"]}}
]

类别: {', '.join(FACT_CATEGORIES)}
topics: 1~3 个短关键词，便于续聊。

对话内容:
{text}

JSON:"""
        try:
            result = self.llm_func(prompt)
            facts = self._parse_json_result(result)
            if not isinstance(facts, list):
                raise ValueError("事实抽取没有返回合法数组，保留水位等待重试")
            for f in facts:
                if isinstance(f, dict):
                    f["source"] = "llm"
            return facts
        except Exception as e:  # noqa: BLE001
            logger.warning("LLM fact extraction failed: %s", e)
            raise
    def _extract_with_rules(self, messages: list[str]) -> list[dict[str, Any]]:
        facts = []  # type: ignore[var-annotated]
        for msg in messages:
            for category, patterns in PATTERNS.items():
                if not any(re.search(pattern, msg) for pattern in patterns):
                    continue
                fact_text = self._rule_fact_text(msg)
                if len(fact_text) < 4:
                    continue
                if any(f["fact"] == fact_text for f in facts):
                    continue
                topics = self._topics_from_text(fact_text, category)
                facts.append({
                    "fact": fact_text,
                    "category": category,
                    "confidence": 0.5,
                    "source": "rule",
                    "topics": topics,
                })
        return facts
    @staticmethod
    def _rule_fact_text(msg: str) -> str:
        s = re.sub(r"\s+", " ", str(msg or "")).strip()
        return f"你曾说过：{s}"
    @staticmethod
    def _topics_from_text(text: str, category: str) -> list[str]:
        topics: list[str] = []
        text = str(text or "")
        for w in (
            "火锅", "咖啡", "出差", "旅行", "考试", "加班", "健身", "跑步",
            "睡觉", "起床", "生日", "纪念日", "上班", "学校", "工作",
            "上海", "北京", "云南", "昆明",
        ):
            if w in text:
                topics.append(w)
        if category in ("commitment", "relationship") and "约定" not in topics:
            topics.append("约定" if category == "commitment" else "我们")
        return topics[:3]
    @staticmethod
    def deduplicate(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not facts:
            return []
        by_category: dict[str, list] = {}
        for f in facts:
            cat = f.get("category", "general")
            if cat not in by_category:
                by_category[cat] = []
            by_category[cat].append(f)
        result = []
        for cat, items in by_category.items():  # noqa: B007
            items.sort(key=lambda x: x.get("confidence", 0), reverse=True)
            seen_texts = set()
            for item in items:
                text = item["fact"].strip()
                if text not in seen_texts:
                    seen_texts.add(text)
                    result.append(item)
        return result
    @staticmethod
    def _parse_json_result(text: str) -> list[dict[str, Any]] | None:
        try:
            return json.loads(text)  # type: ignore[no-any-return]
        except json.JSONDecodeError:
            pass
        match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))  # type: ignore[no-any-return]
            except json.JSONDecodeError:
                pass
        match = re.search(r'\[.*?\]', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))  # type: ignore[no-any-return]
            except json.JSONDecodeError:
                pass
        return None
    def health_check(self) -> dict[str, Any]:
        return {
            "llm_available": self.llm_func is not None,
            "rule_patterns": sum(len(p) for p in PATTERNS.values()),
        }
