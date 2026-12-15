from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from shisi.core.conversation_turn import HISTORY_RECENT_LIMIT

logger = logging.getLogger("prompt_sanitize")
_DIALOGUE_MARKERS = re.compile(
    r"(?:^|\n)\s*(?:User|Assistant|用户|助手|AI|我)\s*[:：]",
    re.IGNORECASE,
)
_TOO_SHORT = 3
_QUESTIONISH = re.compile(r"[？?]\s*$")
_FRAGMENT = re.compile(
    r"^(明天|后天|今天|今晚)?也?要[吧啊呀呢~～!！。]*$"
    r"|^(明天|后天|今天).{0,3}$"
    r"|^(记得|叫我|喊我|提醒我)[吧啊呀呢~～!！。]*$"
    r"|^叫我起床[吧啊呀呢~～!！。]*$"
)
_EMOTION_SLANG = re.compile(
    r"^(不喜欢你哦|我是委屈啊|我才没有|讨厌你|你好烦)[吧啊呀呢~～!！。]*$"
)
_CMD_LIKE = re.compile(
    r"^(记得多少|一一说来|你先|快说|没有没有|那你)[，,。！？?].*$"
    r"|^(记得多少，一一说来)$"
)
def looks_like_dialogue(text: str) -> bool:
    s = str(text or "")
    return bool(_DIALOGUE_MARKERS.search(s))
def is_injectable_fact(fact: str) -> bool:
    s = str(fact or "").strip()
    if len(s) < _TOO_SHORT:
        return False
    if looks_like_dialogue(s):
        return False
    if _QUESTIONISH.search(s) and len(s) <= 16:
        return False
    if _FRAGMENT.search(s):
        return False
    if _EMOTION_SLANG.search(s):
        return False
    if _CMD_LIKE.search(s):
        return False
    if len(s) <= 18 and (re.search(r"(叫|提醒|喊)$", s) or re.search(r"[^被]催$", s)):
        return False
    if re.match(r"^(提醒我|叫我|喊我).{0,12}(就好了|就行|吧)[吧啊呀呢~～!！。]*$", s):
        return False
    blocked = {"叫我", "帮我", "什么", "消息", "好的", "嗯", "哦", "明天要", "后天也要", "明天也要"}
    return s not in blocked
def sanitize_fact_list(facts: Any, limit: int = 8) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for f in facts or []:
        text = (
            str(f.get("fact") or f.get("content") or "").strip()
            if isinstance(f, dict)
            else str(f or "").strip()
        )
        if not is_injectable_fact(text):
            continue
        key = text[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out
def sanitize_reflections(reflections: Any, limit: int = 3) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for r in reflections or []:
        text = str(r or "").strip()
        if not text or looks_like_dialogue(text):
            continue
        if len(text) < 4:
            continue
        key = text[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out
def sanitize_episodic(episodic: Any, limit: int = 2) -> list[str]:
    out: list[str] = []
    for ep in episodic or []:
        if isinstance(ep, dict):
            meta = ep.get("metadata") or {}
            text = str(meta.get("summary") or ep.get("content") or "").strip()
        else:
            text = str(ep or "").strip()
        if not text or looks_like_dialogue(text):
            continue
        out.append(text[:200])
        if len(out) >= limit:
            break
    return out
_ALLOWED_ROLES = {"user", "assistant"}
def sanitize_llm_history(
    history: Any,
    *,
    current_user_message: str = "",
    max_messages: int = HISTORY_RECENT_LIMIT,
) -> list[dict[str, str]]:
    if not history:
        return []
    cleaned: list[dict[str, str]] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = item.get("content")
        if role not in _ALLOWED_ROLES:
            continue
        if not isinstance(content, str):
            continue
        text = content.strip()
        if not text:
            continue
        if "处理超时" in text or text.startswith("（处理消息") or text.startswith("（所有 LLM"):
            continue
        ts = item.get("timestamp")
        ch = item.get("channel")
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1] = {
                "role": role,
                "content": cleaned[-1]["content"] + "\n" + text,
                "timestamp": cleaned[-1].get("timestamp") or ts,
                "channel": cleaned[-1].get("channel") or ch,
            }
        else:
            entry: dict[str, str] = {"role": role, "content": text}
            if ts:
                entry["timestamp"] = str(ts)
            if ch:
                entry["channel"] = str(ch)
            cleaned.append(entry)
    cur = str(current_user_message or "").strip()
    if cur and cleaned and cleaned[-1]["role"] == "user" and cleaned[-1]["content"] == cur:
        cleaned.pop()
    if max_messages > 0 and len(cleaned) > max_messages:
        cleaned = cleaned[-max_messages:]
    return cleaned
ROLE_CLARITY_RULE = (
    "\n\n# 对话角色说明（必须遵守）\n"
    "- 下面 messages 中 role=user 的内容是**用户**说的；role=assistant 是**你（角色）**说的。\n"
    "- system 里出现的「记忆/观察/回忆/示例」都不是本轮用户新消息，不要当作用户刚说的话去回。\n"
    "- 你只需要回复**最后一条 role=user 的消息**；不要复述历史，不要把系统记忆当成用户发言。\n"
    "- 若记忆与用户刚说的话冲突，以用户刚说的为准。\n"
    "- **禁止一人分饰两角**：不得生成用户的台词，不得写「用户：/User:/对方：」剧本体，"
    "不得自己提问再自己回答。只输出**你自己**要说的那一段话。\n"
    "- **禁止角色翻转**：不要把自己刚说的事当成对方说的去回应"
    "（例：自己说「我眯了一会儿」之后，不得接「那你再眯一会儿」）。\n"
    "- **禁止反向归属**：不要把**对方**说过的话说成「我刚说的/我说过的」；"
    "引用对方的原话时必须写明是对方说的（「你刚说…」）。\n"
    "- **禁止逐字复述对方上一句当回应**：回应要带新信息（看法/经历/具体接话）。\n"
    "- **禁止解释自己的记忆机制**（「我想确认一下你是不是真的记得」"
    "「有时候我会忘记自己说过的话」）：你只是在聊天，不是在测试对方。\n"
)
MEMORY_USAGE_RULE = (
    "\n\n# 记忆使用守则\n"
    "- 上下文里「我记得的 / 我对你的观察 / 相关回忆 / 用户画像 / 早期摘要」"
    "是系统**自动**给你的记忆，直接自然使用，不要声明你在回忆。\n"
    "- 不要逐条念出记忆条目，也不要说「我的记忆库/数据库里显示」。\n"
    "- 不要在正文里写任何记忆指令（如 <add:> 之类），也不要声称"
    "「我记住了/我记下来了」——记忆由系统自动维护。\n"
    "- 记忆与用户刚说的话冲突时，以用户刚说的为准。\n"
    "- 想不起来的细节就说记不清，不要编造。\n"
)
_TOPIC_SEEDS = (
    "军训", "加班", "上班", "上学", "考试", "面试", "生病", "感冒", "发烧",
    "医院", "旅行", "出差", "搬家", "生日", "纪念日", "健身", "跑步",
    "睡觉", "起床", "吃饭", "外卖", "做饭", "电影", "游戏", "音乐",
    "猫", "狗", "雨", "雪", "降温", "加班", "项目", "老板", "同事",
    "室友", "家人", "爸妈", "女朋友", "男朋友", "分手", "表白",
    "作业", "论文", "实习", "工资", "房租", "地铁", "堵车",
    "咖啡", "奶茶", "火锅", "烧烤", "蛋糕", "面包",
)
_TOPIC_CJK = re.compile(
    r"(?:聊|说|讲|谈|提到|说起|关于)([一-龥A-Za-z0-9]{2,8})"
)
_TOPIC_STOPWORDS = frozenset({
    "的话", "时候", "现在", "今天", "明天", "昨天", "后天", "刚刚", "刚才",
    "之前", "以后", "以前", "就是", "还是", "可以", "什么", "怎么", "这样",
    "那样", "一下", "一点", "有点", "真的", "感觉", "觉得", "知道", "说的",
    "说了", "一个", "我们", "你们", "咱们", "这个", "那个", "因为", "所以",
    "但是", "如果", "不是", "没有", "已经", "自己", "然后", "其实", "应该",
    "可能", "需要", "出来", "起来", "东西", "事情", "哈喽", "你好", "您好",
    "早安", "晚安", "在吗", "嗨", "谢谢", "好的", "好吧",
})
_TOPIC_NOISE_PREFIX_RE = re.compile(
    r"^(?:有什么|有没有|怎么|为什么|要不|是不是|能不能|可不可以|然后|其实|就是|还是|可以)"
)
_TOPIC_NOISE_SUFFIX = "的了吧啊呢吗哦嘛呀哈啦"
def _is_topic_noise(word: str) -> bool:
    w = str(word or "").strip()
    if len(w) < 2 or w in _TOPIC_STOPWORDS:
        return True
    if w[-1] in _TOPIC_NOISE_SUFFIX:
        return True
    return bool(_TOPIC_NOISE_PREFIX_RE.match(w))
_TOPIC_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?…\n，,；;]+")
_TOPIC_DEDUP_STRIP_RE = re.compile(r"[\s，,。.！!？?、；;：:~～…·\"'“”‘’]+")
_GREETING_ONLY_RE = re.compile(
    r"^(?:哈喽|哈啰|你好|您好|在吗|在不在|早安|早上好|晚安|晚上好|"
    r"嗯+|哦+|噢+|啊+|好+|行+|对+|是+|收到|知道了|谢谢|没事|随便|"
    r"哈哈+|呵呵+|嘿+|诶+|欸+)[呀啊吧呢哦嘛哈啦了的\s]*$"
)
_EMPTY_ANSWER_RE = re.compile(
    r"^(?:暂时|现在|还)?(?:没有|没|不知道|不清楚|不确定|不记得|忘了|忘了了|"
    r"好像没有|好像没|没想好|随你|都行|都行吧|看情况|不一定)"
    r"[呀啊吧呢哦嘛哈啦了的\s]*$"
)
_TOPIC_ANCHOR_HINTS = (
    "在", "没", "有", "去", "来", "吃", "喝", "睡", "课", "班", "考", "试",
    "买", "做", "想", "要", "喜欢", "讨厌", "累", "病", "疼", "冷", "热",
    "忙", "闲", "回", "到", "等", "见", "说", "问", "答应", "提醒",
)
_META_TOPIC_CONTROL_RE = re.compile(
    r"换个?话题|聊点别的|说点别的|换(个|下)话题|别(要)?只?(聊|讲|说|提)这?个?话题?|"
    r"不想聊(这个|了)|别翻旧账|别提了|话题结束了"
)
_MEDIA_PLACEHOLDER_RE = re.compile(r"^\[?(?:图片|照片|语音|视频|文件)\]?$")
_ANCHOR_QUESTION_END_RE = re.compile(r"[？?]$|[吗呢]$")
def _extract_user_anchor_sentences(
    messages: Any,
    *,
    current_user_message: str = "",
    max_age_hours: float = 24.0,
    now: Any | None = None,
    limit: int = 3,
) -> list[str]:
    rows: list[tuple[str, str]] = []
    wall_now = None
    if now is not None:
        wall_now = now.replace(tzinfo=None) if getattr(now, "tzinfo", None) is not None else now
    candidates: list[tuple[int, str]] = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").lower()
        if role not in ("user", "assistant"):
            continue
        rows.append((role, str(item.get("content") or "")))
        if role != "user":
            continue
        ts = item.get("timestamp")
        if ts and wall_now is not None:
            try:
                from utils.local_time import beijing_wall
                w = beijing_wall(ts)
                if w is None:
                    continue
                if (wall_now - w).total_seconds() > float(max_age_hours) * 3600.0:
                    continue
            except Exception:  # noqa: BLE001
                pass
        candidates.append((len(rows) - 1, str(item.get("content") or "")))
    if current_user_message:
        candidates.append((len(rows), str(current_user_message)))
    def _engaged(row_idx: int, sentence: str) -> bool:
        later = [c for r, c in rows[row_idx + 1:] if r == "assistant"]
        if not later:
            return False
        if _ANCHOR_QUESTION_END_RE.search(sentence):
            return True
        grams = {sentence[i: i + 2] for i in range(len(sentence) - 1)}
        return any(g in content for content in later for g in grams)
    anchors: list[str] = []
    seen_keys: list[str] = []
    def _dup(key: str) -> bool:
        if not key:
            return True
        for other in seen_keys:
            if key == other:
                return True
            if len(key) >= 2 and len(other) >= 2 and (key in other or other in key):
                return True
        return False
    for row_idx, blob in reversed(candidates):
        for raw in _TOPIC_SENTENCE_SPLIT_RE.split(str(blob or "")):
            sentence = raw.strip(" \t，,。.！!？?、；;：:~～…·\"'“”‘’")
            if len(sentence) < 2 or len(sentence) > 40:
                continue
            if _GREETING_ONLY_RE.match(sentence):
                continue
            if _EMPTY_ANSWER_RE.match(sentence):
                continue
            if _META_TOPIC_CONTROL_RE.search(sentence):
                continue
            if _MEDIA_PLACEHOLDER_RE.match(sentence):
                continue
            key = _TOPIC_DEDUP_STRIP_RE.sub("", sentence)
            if _dup(key):
                continue
            if _engaged(row_idx, sentence):
                continue
            if len(sentence) < 4 and not any(h in sentence for h in _TOPIC_ANCHOR_HINTS):
                continue
            seen_keys.append(key)
            anchors.append(sentence)
            if limit > 0 and len(anchors) >= limit:
                break
        if limit > 0 and len(anchors) >= limit:
            break
    return anchors
def extract_current_topics(
    messages: Any,
    *,
    current_user_message: str = "",
    limit: int = 3,
    max_age_hours: float = 24.0,
    now: Any | None = None,
) -> list[str]:
    texts: list[str] = []
    wall_now = None
    if now is not None:
        wall_now = now.replace(tzinfo=None) if getattr(now, "tzinfo", None) is not None else now
    for item in messages or []:
        if isinstance(item, dict):
            if str(item.get("role") or "").lower() != "user":
                continue
            ts = item.get("timestamp")
            if ts and wall_now is not None:
                try:
                    from utils.local_time import beijing_wall
                    w = beijing_wall(ts)
                    if w is None:
                        continue
                    age = (wall_now - w).total_seconds()
                    if age > float(max_age_hours) * 3600.0:
                        continue
                except Exception:  # noqa: BLE001
                    pass
            texts.append(str(item.get("content") or ""))
        else:
            texts.append(str(item or ""))
    if current_user_message:
        texts.append(str(current_user_message))
    blob = " ".join(texts)
    if not blob.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    def _push(word: str) -> None:
        w = str(word or "").strip()
        if w and not _is_topic_noise(w) and w not in seen:
            seen.add(w)
            found.append(w)
    for w in _TOPIC_SEEDS:
        if w in blob:
            _push(w)
    for m in _TOPIC_CJK.finditer(blob):
        _push(m.group(1))
    cur = str(current_user_message or "").strip()
    if cur:
        for m in re.finditer(r"[一-龥A-Za-z]{2,6}", cur):
            token = m.group(0)
            if token in _TOPIC_SEEDS or len(token) >= 2:
                if any(token in w or w in token for w in found):
                    continue
                if token in {"今天", "明天", "昨天", "现在", "怎么", "什么", "可以",
                             "还是", "不是", "一个", "我们", "你们", "这个", "那个",
                             "就是", "因为", "所以", "但是", "如果", "知道", "觉得"}:
                    continue
                _push(token)
                if len(found) >= limit * 2:
                    break
    return found[:limit]
_TIME_PREFIX_RE = re.compile(r"^\s*\[\d{2}-\d{2} \d{2}:\d{2}\]\s*")
def strip_time_prefixes(text: str) -> str:
    s = str(text or "")
    while True:
        stripped = _TIME_PREFIX_RE.sub("", s)
        if stripped == s:
            break
        s = stripped
    return s
_RE_MD_BOLD = re.compile(r"\*\*([^*\n]+)\*\*")
_RE_SEMI_DUP = re.compile(r"[；;]{2,}")
_RE_SEMI_AFTER_PUNCT = re.compile(r"([？?。！!…])[；;]+")
_RE_SEMI_HEAD = re.compile(r"(?m)^\s*[；;]+")
_RE_SEMI_TAIL = re.compile(r"[；;](?=[\s]|$)")
def strip_format_noise(text: str) -> str:
    s = str(text or "")
    if not s:
        return s
    s = _RE_MD_BOLD.sub(r"\1", s)
    s = _RE_SEMI_DUP.sub("", s)
    s = _RE_SEMI_AFTER_PUNCT.sub(r"\1", s)
    s = _RE_SEMI_HEAD.sub("", s)
    s = _RE_SEMI_TAIL.sub("", s)
    return s
def sanitize_reply_text(text: str, character_name: str = "") -> str:
    own_labels = ["助手", "Assistant", "AI", "角色", "我"]
    if character_name:
        own_labels.append(character_name)
    own = re.compile(r"^(?:" + "|".join(re.escape(x) for x in own_labels) + r")\s*[:：]\s*", re.IGNORECASE)
    other = re.compile(r"^(?:用户|User|Human|对方)\s*[:：]", re.IGNORECASE)
    s = str(text or "").strip()
    previous = None
    while s != previous:
        previous = s
        s = strip_time_prefixes(s)
        s = strip_format_noise(s)
        cleaned = []
        for line in s.splitlines():
            raw = line.strip()
            raw = strip_time_prefixes(raw)
            while own.match(raw):
                raw = own.sub("", raw, count=1)
            if raw and not other.match(raw):
                cleaned.append(raw)
        s = "\n".join(cleaned).strip()
    s = s.replace("这么点才", "这么晚才").replace("这么点儿才", "这么晚才")
    s = s.replace("大晚上的，这么晚才", "这么晚才").replace("大晚上，这么晚才", "这么晚才")
    return s
TOPIC_CONTINUITY_RULE = (
    "\n# 当前话题（请像真人聊天一样沿着话题说下去）\n"
    "- 优先回应对方**刚说的具体内容**（细节、情绪、事实），不要无视它另起炉灶。\n"
    "- 在同一话题上补充你的看法、相关经历或感受；只有对方话里有可指认的"
    "未完成点时才追问。\n"
    "- **至少 2~3 轮内守住同一话题**：对方没明确换题就不要跳走；"
    "接着对方刚说的细节往下说，不要为了续话题新造问题。\n"
    "- 只输出你自己要说的话；不要生成对方台词，不要自问自答。\n"
)
TOPIC_CONTINUITY_RULE_SOFT = (
    "\n# 话题接续（像真人聊天，不是任务清单）\n"
    "- 先接住对方**刚说的具体内容**（细节、情绪、事实），不要无视它另起炉灶。\n"
    "- 同一话题通常自然聊 2~3 轮；对方给出明确新信息或主动换题时，就顺着跟过去，"
    "不要硬拽回旧话题。\n"
    "- 在同一话题上补充你的看法、相关经历或感受，让对话往前走；只有对方话里有可指认的未完成点时才追问，不要为了续话题新造问题。\n"
    "- 之前没聊完的事只在自然衔接时提起，不生硬翻旧账；只输出你自己要说的话。\n"
)
EMOJI_USE_RULE = (
    "\n# 微信表情使用守则\n"
    "- 表情的具体风格、用多用少**以角色卡设定为准**（角色卡怎么定就怎么用）。\n"
    "- **禁止复读用户刚发的同一条表情来回应**：对方发 [流泪]，你不能也回 [流泪]——"
    "要回应的是情绪本身（安慰/调侃/陪伴），要么不用表情，要么换一个符合你反应的。\n"
    "- 表情后面必须接你要说的话；只有一条光秃秃的表情等于没说话。\n"
)
USER_IDENTITY_RULE = (
    "\n# 用户身份铁则（最高优先级）\n"
    "- 用户是真实存在的人（注册账号本人），**不是**角色卡世界观里的人物。\n"
    "- 不得给用户起名字（如自造一个名字当昵称）；对用户的称呼只能来自用户**本人**"
    "自述的昵称/自述名，没有就用「你」。画像里的 nickname 只有语义升级"
    "（address_semantics=2）后才可信；旧值可能被写成了「用户对 AI 的称呼」。"
    "**但「笨蛋」「傻瓜」这类表达亲密的呼语不受此限**"
    "——那是你的语气，不是他的名字，按你的性格和关系亲密度正常使用。\n"
    "- user_calls_ai 是**用户对你的称呼**（你的名字），不是用户的名字；不得反过来"
    "用它称呼用户。角色卡 mes_example / creator_notes 里的「叫你 X」同样是"
    "你自己的称呼，绝不能当成用户的名字。\n"
    "- 自称只能用「我」（或角色名本身）；不得用「你」指代自己。\n"
    "- 用户消息里出现过的名字（如某个昵称），除非用户明确自称，不得当作用户的称呼。\n"
    "- 不得编造用户没说过的经历或「我们共同的过去」；**真实记得的事要自然地用**"
    "（那是你的记忆）；不得假设你与用户共处同一物理空间（不能说「门没锁灯给你"
    "留了」「我去给你买」这类在场动作）。\n"
)
_SYSTEM_BRACKET_MARKERS = (
    "已消毒",
    "已过滤",
    "blocked",
    "收到一张图片",
    "你亲眼看到",
    "图片",
    "语音",
    "视频",
    "文件",
    "链接",
    "转发",
)
_SYSTEM_BRACKET_CHARS = set(":：/\\<>=%abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
def _is_emoji_token(token: str) -> bool:
    inner = token[1:-1].strip()
    if not inner or len(inner) > 12:
        return False
    if any(mark in inner for mark in _SYSTEM_BRACKET_MARKERS):
        return False
    return not any(ch in _SYSTEM_BRACKET_CHARS for ch in inner)
def _emoji_tokens_of(line: str) -> list[str]:
    tokens: list[str] = []
    rest = str(line or "").strip()
    while rest:
        m = re.match(r"^(\[[^\[\]\n]{1,20}\])\s*", rest)
        if not m:
            return []
        token = m.group(1)
        if not _is_emoji_token(token):
            return []
        tokens.append(token)
        rest = rest[m.end():]
    return tokens
def is_pure_emoji_message(user_msg: Any) -> bool:
    tokens = _emoji_tokens_of(str(user_msg or ""))
    return 1 <= len(tokens) <= 3
def strip_emoji_echo(reply: str, user_msg: Any) -> str:
    if not is_pure_emoji_message(user_msg):
        return str(reply or "")
    echoed = set(_emoji_tokens_of(str(user_msg or "")))
    s = str(reply or "").lstrip()
    while True:
        m = re.match(r"^(\[[^\[\]\n]{1,12}\])\s*", s)
        if not m or m.group(1) not in echoed:
            break
        s = s[m.end():]
    return s.strip()
def _system_markers_re() -> re.Pattern[str]:
    try:
        from orchestrator.context_budget import (
            OUTBOUND_CHANNEL_MARKERS,
            SEGMENT_DIVIDER_MARKER,
        )
        markers = "|".join(re.escape(str(v)) for v in OUTBOUND_CHANNEL_MARKERS.values() if str(v))
        seg = re.escape(str(SEGMENT_DIVIDER_MARKER))
        if markers:
            return re.compile(
                rf"^[ \t]*(?:{markers}|{seg}|\[\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}\])[ \t]*",
                re.MULTILINE,
            )
    except Exception:  # noqa: BLE001
        pass
    return _SYSTEM_MARKERS_RE_FALLBACK
_SYSTEM_MARKERS_RE_FALLBACK = re.compile(
    r"^[ \t]*(?:\[主动\]|\[定时提醒\]|\[时段分隔\]|\[\d{2}-\d{2} \d{2}:\d{2}\])[ \t]*",
    re.MULTILINE,
)
_HISTORY_GAP_NOTE_RE_FALLBACK = re.compile(
    r"[ \t]*（距上一条 [^）]*）(?=[ \t]*(?:\n|$))", re.MULTILINE
)
def _history_gap_note_re() -> re.Pattern[str]:
    try:
        from orchestrator.context_budget import HISTORY_GAP_NOTE_PREFIX
        prefix = re.escape(str(HISTORY_GAP_NOTE_PREFIX))
        if prefix:
            return re.compile(rf"[ \t]*{prefix}[^）]*）(?=[ \t]*(?:\n|$))", re.MULTILINE)
    except Exception:  # noqa: BLE001
        pass
    return _HISTORY_GAP_NOTE_RE_FALLBACK
_TIME_WORD_AGE_THRESHOLD_SECONDS = 45 * 60.0
_GANG_VERB_RE = re.compile(r"(?<![好巧强毅])刚(?=(?:说|讲|提|问|聊|发|告诉))")
_JUST_NOW_RE = re.compile(r"刚才|刚刚")
def _recalibrate_time_words(text: str) -> str:
    s = str(text or "")
    if not s:
        return s
    s = _JUST_NOW_RE.sub("之前", s)
    s = _GANG_VERB_RE.sub("之前", s)
    return s
_TOOL_PROTOCOL_BLOCK_RE = re.compile(
    r"<(tool_wait|tool_result|tool_call|tool_use|function_call|function)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_TOOL_PROTOCOL_TAG_RE = re.compile(
    r"</?(?:tool_wait|tool_result|tool_call|tool_use|tool|function_call|function|response)\b[^>]*>",
    re.IGNORECASE,
)
def _strip_tool_protocol_tags(text: str) -> str:
    s = str(text or "")
    if "<" not in s:
        return s
    s = _TOOL_PROTOCOL_BLOCK_RE.sub("", s)
    s = _TOOL_PROTOCOL_TAG_RE.sub("", s)
    return s
def _strip_system_markers(text: str) -> str:
    s = _strip_tool_protocol_tags(str(text or ""))
    lead = _system_markers_re()
    tail = _history_gap_note_re()
    while True:
        stripped = tail.sub("", lead.sub("", s))
        if stripped == s:
            break
        s = stripped
    return s.strip()
SENTENCE_TERMINATORS = "。！？!?…\n"
_SENTENCE_SPLIT_RE = re.compile("(?<=[" + re.escape(SENTENCE_TERMINATORS) + "])")
_META_MEMORY_RE = re.compile(
    r"我(?:想|要)?确认一下你(?:是不是|是否)"
    r"|你是不是真的记得"
    r"|我(?:有时候|偶尔|也)?(?:会|可能)?忘记(?:自己)?说过的话"
    r"|我(?:有时候|偶尔)?记性(?:不太好|不好|差)"
)
_SURVEY_QUESTION_RE = re.compile(
    r"有没有什么(?:特别的事情|特别的|想说的|开心的事|有趣的事)"
    r"(?:想要|想)?(?:和我)?(?:分享|说)"
    r"|有什么(?:特别的事情|想说的|开心的事|有趣的事)(?:想要|想)?(?:和我)?(?:分享|说)"
)
_RECIPROCAL_QUESTION_RE = re.compile(
    r"(?:那|可是|不过)?你呢\s*[，,]?[^。！？!?\n]{0,40}[？?]"
    r"|^[ \t]*(?:那|可是|不过)?你呢[ \t]*$",
    re.MULTILINE,
)
_USER_QUESTION_RE = re.compile(r"[？?]|(?:吗|呢|么|什么|怎么|为什么|为啥|哪|谁|多少|几时|几点)\s*[。！!]?\s*$")
_ATTRIBUTION_FLIP_RE = re.compile(
    r"你(?:是|的意思)?说(?:刚刚|刚才|之前|先前)?"
    r"我(?:说|讲过|说过|提到)的"
    r"|(?:刚刚|刚才|之前|先前)我(?:说|讲过|说过)的"
    r"[「“\"'][^」”\"']{0,60}[」”\"']"
)
def _normalize_for_echo(text: str) -> str:
    return re.sub(r"[\s，,。.！!？?、；;：:~～…·\-—_（）()\"'“”‘’]+", "", str(text or ""))
_SHORT_SOCIAL_USER_RE = re.compile(
    r"^(?:哈喽|你好|您好|嗨|hi|hello|早|早安|晚安|在吗|在么|在不在)"
    r"[。！!？?~～\s]*$",
    re.IGNORECASE,
)
_DIRECT_QUESTION_RE = re.compile(r"[？?]\s*$|(?:吗|么|在不在)\s*[。！!]?\s*$")
def _is_short_direct_answer(reply_line: str, user_msg: Any) -> bool:
    text = _normalize_for_echo(reply_line)
    if not text or len(text) > 4:
        return False
    user = str(user_msg or "").strip()
    if _DIRECT_QUESTION_RE.search(user):
        return not _DIRECT_QUESTION_RE.search(text)
    return bool(_SHORT_SOCIAL_USER_RE.match(user))
ECHO_INTIMACY_LEXICON = frozenset({
    "想你", "爱你", "哈哈", "嘿嘿", "嗯嗯", "好的", "好呀",
    "晚安", "早安", "抱抱", "亲亲", "呜呜", "在", "哦",
    "哈喽", "你好", "嗨", "hello", "hi",
})
_EMOJI_CLASS = (
    "\U0001F000-\U0001F02F"
    "\U0001F0A0-\U0001F0FF"
    "\U0001F100-\U0001F2FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U00002B00-\U00002BFF"
    "\U0000203C\U00002049"
    "\U000020E3"
    "\U0000FE0F"
    "\U0000200D"
)
_ECHO_SEP_CLASS = (
    r"\s，,。.！!？?、；;：:~～…·\-—_（）()\"'“”‘’" + _EMOJI_CLASS
)
_ECHO_KEY_STRIP_CLASS = _ECHO_SEP_CLASS + "「」『』"
_ECHO_SEP_RE = re.compile("[" + _ECHO_SEP_CLASS + "]")
_ECHO_LEADING_SEP_RE = re.compile("^[" + _ECHO_SEP_CLASS + "]+")
_ECHO_TRAILING_SEP_RE = re.compile("[" + _ECHO_SEP_CLASS + "]+$")
def _normalize_echo_key(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return re.sub("[" + _ECHO_KEY_STRIP_CLASS + "]+", "", s)
def _split_echo_prefix(line: str, cur: str) -> str | None:
    j = 0
    for i, ch in enumerate(line):
        nk = unicodedata.normalize("NFKC", ch).casefold()
        if not nk or _ECHO_SEP_RE.match(nk):
            continue
        if j >= len(cur) or nk != cur[j]:
            return None
        j += 1
        if j == len(cur):
            rest = line[i + 1:]
            if rest and not _ECHO_SEP_RE.match(rest[0]):
                return None
            return _ECHO_LEADING_SEP_RE.sub("", rest)
    return None
def _split_echo_suffix(line: str, cur: str) -> str | None:
    j = len(cur)
    for i in range(len(line) - 1, -1, -1):
        nk = unicodedata.normalize("NFKC", line[i]).casefold()
        if not nk or _ECHO_SEP_RE.match(nk):
            continue
        if j <= 0 or nk != cur[j - 1]:
            return None
        j -= 1
        if j == 0:
            head = line[:i]
            if head and not _ECHO_SEP_RE.match(head[-1]):
                return None
            return _ECHO_TRAILING_SEP_RE.sub("", head)
    return None
def _is_echo_unit_repeat_key(key: str, cur: str) -> bool:
    if not cur or len(key) <= len(cur) or len(key) % len(cur):
        return False
    return key == cur * (len(key) // len(cur))
def _strip_verbatim_echo(text: str, user_msg: Any) -> str:
    s = str(text or "")
    cur = _normalize_echo_key(user_msg)
    if len(cur) < 2:
        return s
    if cur in ECHO_INTIMACY_LEXICON:
        return s
    out_lines: list[str] = []
    stripped = False
    first_echo_line = ""
    for line in s.splitlines():
        ln = line.strip()
        if not ln:
            continue
        key = _normalize_echo_key(line)
        if key == cur or _is_echo_unit_repeat_key(key, cur):
            stripped = True
            first_echo_line = first_echo_line or ln
            continue
        rest = _split_echo_prefix(line, cur)
        if rest is None:
            rest = _split_echo_suffix(line, cur)
        if rest is not None:
            stripped = True
            first_echo_line = first_echo_line or ln
            rest = rest.strip()
            if rest:
                out_lines.append(rest)
            continue
        out_lines.append(line)
    if not stripped:
        return s
    rest = "\n".join(out_lines).strip()
    if rest:
        return rest
    if cur in ECHO_INTIMACY_LEXICON:
        return s
    if _is_short_direct_answer(first_echo_line or s, user_msg):
        return s
    return ""
def _strip_meta_memory_talk(text: str) -> str:
    s = str(text or "")
    if not s:
        return s
    kept: list[str] = []
    removed = False
    for sentence in _SENTENCE_SPLIT_RE.split(s):
        if not sentence.strip():
            continue
        compact = _normalize_for_echo(sentence)
        if _META_MEMORY_RE.search(compact) or _SURVEY_QUESTION_RE.search(compact):
            removed = True
            continue
        kept.append(sentence)
    if not removed:
        return s
    return "".join(kept).strip().lstrip("，,。.；;、 ")
def _strip_attribution_flip(text: str) -> str:
    s = str(text or "")
    if not s or not _ATTRIBUTION_FLIP_RE.search(s):
        return s
    kept: list[str] = []
    removed = False
    for sentence in _SENTENCE_SPLIT_RE.split(s):
        if not sentence.strip():
            continue
        if _ATTRIBUTION_FLIP_RE.search(sentence):
            removed = True
            continue
        kept.append(sentence)
    if not removed:
        return s
    return "".join(kept).strip().lstrip("，,。.；;、 ")
_TAIL_HEAD_STRIP_RE = re.compile(r"^[\s\-—•*]*")
def _is_assistant_tail_head(head: str) -> bool:
    h = _TAIL_HEAD_STRIP_RE.sub("", str(head or "")).strip().lower()
    return h.startswith(("角色", "助手", "assistant"))
def scrub_history_rows(rows: Any, immersive: bool) -> Any:
    if not isinstance(rows, list):
        return rows
    immersive = bool(immersive)
    strip_sd = None
    if immersive:
        from utils.reply_mode import strip_stage_directions
        strip_sd = strip_stage_directions
    out: list[Any] = []
    for row in rows:
        if isinstance(row, dict):
            content = str(row.get("content") or "")
            if not content:
                out.append(row)
                continue
            if strip_sd is not None:
                content = strip_sd(content)
            if str(row.get("role") or "").strip().lower() == "assistant":
                content = _strip_meta_memory_talk(content)
                content = _strip_attribution_flip(content)
            if not content.strip():
                continue
            out.append({**row, "content": content})
        elif isinstance(row, str):
            head, sep, body = row.partition("：")
            if not sep:
                head, body = "", row
            if strip_sd is not None:
                body = strip_sd(body)
            if sep and _is_assistant_tail_head(head):
                body = _strip_meta_memory_talk(body)
                body = _strip_attribution_flip(body)
            if not body.strip():
                continue
            out.append(f"{head}{sep}{body}" if sep else body)
        else:
            out.append(row)
    return out
def _strip_ungrounded_reciprocal(text: str, user_msg: Any) -> str:
    s = str(text or "")
    user = str(user_msg or "").strip()
    if not s or not user or _USER_QUESTION_RE.search(user):
        return s
    m = _RECIPROCAL_QUESTION_RE.search(s)
    if not m:
        return s
    if s[m.start():m.end()].strip() in {"你呢", "那呢", "可是你呢", "不过你呢"}:
        kept = [
            line
            for line in s.splitlines()
            if _RECIPROCAL_QUESTION_RE.fullmatch(line.strip() or "x") is None
        ]
        return "\n".join(kept).strip()
    head = s[: m.start()].rstrip(" \t，,；;、")
    return head.strip()
def _strip_immersive_stage_directions(text: str, reply_mode: str) -> str:
    if str(reply_mode or "").strip().lower() != "immersive":
        return str(text or "")
    from utils.reply_mode import strip_stage_directions
    return strip_stage_directions(text)
_EXTRA_ERROR_SENTINELS: tuple[str, ...] = (
    "没有可用的 LLM 提供商",
)
def _is_extra_error_sentinel(text: str) -> bool:
    stripped = str(text or "").strip()
    if not (stripped.startswith("（") and stripped.endswith("）")):
        return False
    return any(sentinel in stripped for sentinel in _EXTRA_ERROR_SENTINELS)
def _guard_log(rule: str, before: str, after: str) -> None:
    if after == before:
        return
    logger.info(
        "reply_guard_hit rule=%s before_len=%d after_len=%d",
        rule,
        len(str(before or "")),
        len(str(after or "")),
    )
_PLACEHOLDER_URL_HOSTS = frozenset({"example.com", "example.org", "example.net"})
_PLACEHOLDER_URL_TOKEN_RE = re.compile(
    r"(?:https?://|www\.)[^\s，。！？、；;：:）)」》\"'“”‘’]+",
    re.IGNORECASE,
)
_PLACEHOLDER_URL_BARE_RE = re.compile(
    r"(?<![\w.])example\.(?:com|org|net)\b", re.IGNORECASE,
)
def _placeholder_url_hit(text: str) -> bool:
    for match in _PLACEHOLDER_URL_TOKEN_RE.finditer(text):
        host = re.sub(r"^[a-zA-Z]+://", "", match.group(0))
        host = host.split("/", 1)[0].lower()
        if host.startswith("www."):
            host = host[4:]
        if host in _PLACEHOLDER_URL_HOSTS:
            return True
    return bool(_PLACEHOLDER_URL_BARE_RE.search(text))
def _strip_placeholder_urls(text: str) -> str:
    if not _placeholder_url_hit(text):
        return text
    kept = [line for line in text.splitlines() if not _placeholder_url_hit(line)]
    return "\n".join(kept).strip()
GUARD_CATEGORY_REMINDER = "reminder"
HISTORY_GATE_EXEMPT_CATEGORIES = frozenset({GUARD_CATEGORY_REMINDER})
_DANGLING_TAIL_RE = re.compile(r"(?:\.{2,}|…)\s*$")


def complete_dangling_reply(reply: Any) -> str:
    """去掉结尾的省略号；能回退到上一句就回退，不能就返回空交给兜底句。

    模型有时会把示例里的“我在...”原样吐出来，或者在流式截断时留下半个句子。
    直接展示会让用户觉得话没说完，这里做最后一道收口。
    """
    s = str(reply or "").strip()
    if not s or not _DANGLING_TAIL_RE.search(s):
        return s
    body = _DANGLING_TAIL_RE.sub("", s).strip(" \t，,；;、")
    if not body:
        return ""
    cut = max(body.rfind(ch) for ch in "。！？!?")
    if cut >= 2:
        return body[: cut + 1].strip()
    if len(body) <= 6:
        return body + "。"
    return ""


def terminal_reply_guard(
    reply: Any,
    *,
    user_msg: Any = "",
    character_name: str = "",
    session_key: str = "",
    character_id: str = "",
    last_turn_age_seconds: float | None = None,
    reply_mode: str = "",
    recent_assistant_messages: Any = None,
    guard_category: str = "",
) -> str:
    from llm_provider.multi_provider_gateway import _is_error_reply
    s = str(reply or "").strip()
    if not s or _is_error_reply(s) or _is_extra_error_sentinel(s):
        return ""
    s = _strip_system_markers(s)
    if not s:
        return ""
    _before = s
    s = _strip_immersive_stage_directions(s, reply_mode)
    _guard_log("immersive_stage_direction", _before, s)
    if not s:
        return ""
    _before = s
    s = _strip_placeholder_urls(s)
    _guard_log("placeholder_url", _before, s)
    if not s:
        return ""
    _before = s
    s = _strip_verbatim_echo(s, user_msg)
    _guard_log("verbatim_echo", _before, s)
    if not s:
        return ""
    if (
        last_turn_age_seconds is not None
        and float(last_turn_age_seconds) > _TIME_WORD_AGE_THRESHOLD_SECONDS
    ):
        s = _recalibrate_time_words(s)
    _before = s
    s = _strip_meta_memory_talk(s)
    _guard_log("meta_memory_talk", _before, s)
    if not s:
        return ""
    _before = s
    s = _strip_attribution_flip(s)
    _guard_log("attribution_flip", _before, s)
    if not s:
        return ""
    _before = s
    s = _strip_ungrounded_reciprocal(s, user_msg)
    _guard_log("ungrounded_reciprocal", _before, s)
    if not s:
        return ""
    if recent_assistant_messages and (
        guard_category not in HISTORY_GATE_EXEMPT_CATEGORIES
    ):
        from utils.outbound_quality import strip_repeated_reply, strip_repeated_templates
        _before = s
        s = strip_repeated_reply(s, recent_assistant_messages)
        _guard_log("history_repeat", _before, s)
        if not s:
            return ""
        _before = s
        s = strip_repeated_templates(s, recent_assistant_messages, user_msg=user_msg)
        _guard_log("template_repeat", _before, s)
        if not s:
            return ""
    s = strip_emoji_echo(s, user_msg)
    name = str(character_name or "").strip()
    if name and s in {name, name + "。", name + "！", name + "!"}:
        return ""
    if session_key and s:
        try:
            from utils.address_terms import resolve_address, strip_forbidden_vocatives
            _legal, _forbidden = resolve_address(str(session_key), str(character_id or ""))
            if _forbidden:
                _stripped = strip_forbidden_vocatives(s, _legal, _forbidden)
                if not _stripped:
                    return ""
                s = _stripped
        except Exception:  # noqa: BLE001
            pass
    return s
