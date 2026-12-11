from __future__ import annotations

import inspect
import logging
import re
from difflib import SequenceMatcher
from typing import Any

from utils.prompt_sanitize import SENTENCE_TERMINATORS, _is_extra_error_sentinel

logger = logging.getLogger("outbound_quality")
_CJK_ALNUM_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")
def normalize_quality_text(text: Any) -> str:
    return _CJK_ALNUM_RE.sub("", str(text or "")).lower()
HISTORY_LIMIT = 8
REPEAT_MIN_CHARS = 20
REPEAT_JACCARD_THRESHOLD = 0.72
REPEAT_SEQUENCE_THRESHOLD = 0.86
SENTENCE_DUP_MIN_CHARS = 10
SENTENCE_DUP_THRESHOLD = 0.92
FRAGMENT_REPEAT_MIN_CHARS = 12
FRAGMENT_REPEAT_THRESHOLD = 0.92
SAFE_MINIMAL_REPLY = "嗯，我在呢。你接着说。"
ACTION_ONLY_RETRY_INSTRUCTION = (
    "刚才那条回复只有动作/神态描写，没有真正说出口的台词。"
    "请只补一句你真正要对用户说的话，不要写任何括号动作、神态或旁白。"
    "直接输出这句话。"
)
_TEMPLATE_SENTENCES: tuple[str, ...] = tuple(
    normalize_quality_text(s)
    for s in (
        "把手机放下",
        "放下手机",
        "早点休息",
        "早点睡",
        "别熬夜",
        "不要熬夜",
        "好好休息",
        "记得吃饭",
        "按时吃饭",
        "多喝热水",
        "多喝点热水",
        "注意身体",
        "照顾好自己",
        "注意保暖",
        "多穿点",
        "别太累了",
        "别想太多",
        "不要想太多",
        "我在这里",
        "我一直都在",
        "有我呢",
        "一切都会好的",
        "会好起来的",
        "抱抱你",
        "么么哒",
    )
)
_MINIMAL_ACKS: frozenset[str] = frozenset(
    {"嗯", "嗯嗯", "哦", "哦哦", "好", "好的", "行", "可以", "收到", "知道了", "在", "在的", "在呢"}
)
_EMOTION_WORDS: tuple[str, ...] = (
    "开心",
    "高兴",
    "难过",
    "伤心",
    "累",
    "困",
    "烦",
    "担心",
    "心疼",
    "生气",
    "委屈",
    "害怕",
    "紧张",
    "孤单",
    "难受",
    "放心",
    "安心",
    "想你",
    "喜欢",
    "舍不得",
    "舒服",
)
_STOP_CHARS = frozenset(
    "的了呢吗啊吧哦呀嘛是在有和就都也还又很太我你他她它这那一个不没要会能可以"
)
_SENTENCE_SPLIT_RE = re.compile("(?<=[" + re.escape(SENTENCE_TERMINATORS) + "])")
_VOCATIVE_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}[，,、]")
_QUESTION_RE = re.compile(r"[？?]|(?:吗|呢|什么|怎么|为什么|哪|谁|多少)\s*[。！!]?\s*$")
_DIGIT_RE = re.compile(r"[0-9二三四五六七八九十百千万]")
def _split_sentences(text: Any) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_RE.split(str(text or "")) if s.strip()]
def char_ngram_jaccard(a: str, b: str, n: int = 3) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) < n or len(b) < n:
        return 0.0
    ga = {a[i : i + n] for i in range(len(a) - n + 1)}
    gb = {b[i : i + n] for i in range(len(b) - n + 1)}
    union = ga | gb
    if not union:
        return 0.0
    return len(ga & gb) / len(union)
def extract_recent_assistant_messages(rows: Any, limit: int = HISTORY_LIMIT) -> list[str]:
    if not isinstance(rows, list):
        return []
    try:
        from utils.fallback_lines import is_machine_sentinel_line
    except Exception:  # noqa: BLE001 - 极端环境下退化为只按 role 过滤
        is_machine_sentinel_line = None  # type: ignore[assignment]
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("role") or "").strip().lower() != "assistant":
            continue
        text = str(row.get("content") or "").strip()
        if not text:
            continue
        if is_machine_sentinel_line is not None and is_machine_sentinel_line(text):
            continue
        out.append(text)
    try:
        want = max(1, int(limit))
    except Exception:  # noqa: BLE001
        want = HISTORY_LIMIT
    return out[-want:]
def is_repetitive_text(reply: Any, candidates: Any) -> bool:
    text = str(reply or "")
    norm = normalize_quality_text(text)
    if len(norm) < REPEAT_MIN_CHARS:
        return False
    if not isinstance(candidates, (list, tuple)):
        candidates = [candidates]
    for candidate in candidates:
        cand = str(candidate or "")
        cand_norm = normalize_quality_text(cand)
        if len(cand_norm) < REPEAT_MIN_CHARS:
            continue
        if norm == cand_norm:
            return True
        jaccard = char_ngram_jaccard(norm, cand_norm)
        if jaccard >= REPEAT_JACCARD_THRESHOLD:
            return True
        if SequenceMatcher(None, norm, cand_norm).ratio() >= REPEAT_SEQUENCE_THRESHOLD:
            return True
    return False
def _sentence_matches_any(sentence: str, candidate_sentences: list[str]) -> bool:
    norm = normalize_quality_text(sentence)
    if len(norm) < 4:
        return False
    for cand in candidate_sentences:
        cand_norm = normalize_quality_text(cand)
        if not cand_norm:
            continue
        if norm == cand_norm:
            return True
        if len(norm) < SENTENCE_DUP_MIN_CHARS or len(cand_norm) < SENTENCE_DUP_MIN_CHARS:
            continue
        if char_ngram_jaccard(norm, cand_norm) >= SENTENCE_DUP_THRESHOLD:
            return True
        if SequenceMatcher(None, norm, cand_norm).ratio() >= SENTENCE_DUP_THRESHOLD:
            return True
    return False
def strip_repeated_reply(reply: Any, candidates: Any) -> str:
    text = str(reply or "")
    if not text or not candidates:
        return text
    if not isinstance(candidates, (list, tuple)):
        candidates = [candidates]
    cand_texts = [str(c or "").strip() for c in candidates if str(c or "").strip()]
    if not cand_texts:
        return text
    candidate_sentences: list[str] = []
    for cand in cand_texts:
        candidate_sentences.extend(_split_sentences(cand))
    kept: list[str] = []
    dropped = False
    for sentence in _split_sentences(text):
        if _sentence_matches_any(sentence, candidate_sentences):
            dropped = True
            continue
        kept.append(sentence)
    if dropped:
        out = "".join(kept).strip()
        if not out:
            return ""
        if len(normalize_quality_text(out)) < 4 and is_repetitive_text(text, cand_texts):
            return ""
        return out
    if is_repetitive_text(text, cand_texts):
        return ""
    return text
def is_repeated_fragment(fragment: Any, candidates: Any) -> bool:
    norm = normalize_quality_text(fragment)
    if len(norm) < 6:
        return False
    if not isinstance(candidates, (list, tuple)):
        candidates = [candidates]
    for candidate in candidates:
        cand = str(candidate or "")
        units = [cand, *_split_sentences(cand)]
        for unit in units:
            unit_norm = normalize_quality_text(unit)
            if len(unit_norm) < 6:
                continue
            if norm == unit_norm:
                return True
            if len(norm) < FRAGMENT_REPEAT_MIN_CHARS or len(unit_norm) < FRAGMENT_REPEAT_MIN_CHARS:
                continue
            if char_ngram_jaccard(norm, unit_norm) >= FRAGMENT_REPEAT_THRESHOLD:
                return True
            if SequenceMatcher(None, norm, unit_norm).ratio() >= FRAGMENT_REPEAT_THRESHOLD:
                return True
    return False
def _split_clauses(text: Any) -> list[str]:
    return [c for c in re.split(r"[，,；;、。！？!?…\n]+", str(text or "")) if c.strip()]
def _is_template_clause(clause: Any) -> bool:
    norm = normalize_quality_text(clause)
    if not norm:
        return False
    if norm in _TEMPLATE_SENTENCES:
        return True
    for template in _TEMPLATE_SENTENCES:
        if template and template in norm:
            extra = norm.replace(template, "", 1)
            if len(extra) <= 2 and all(ch in "吧了呢啊哦呀嘛哈" for ch in extra):
                return True
    return False
def is_template_sentence(sentence: Any) -> bool:
    clauses = _split_clauses(sentence)
    if not clauses:
        return False
    return all(_is_template_clause(clause) for clause in clauses)
def is_minimal_ack(sentence: Any) -> bool:
    return normalize_quality_text(sentence) in _MINIMAL_ACKS
def is_template_only_reply(reply: Any) -> bool:
    sentences = _split_sentences(reply)
    if not sentences:
        return False
    return all(is_template_sentence(sentence) or is_minimal_ack(sentence) for sentence in sentences)
def _content_bigrams(text: Any) -> set[str]:
    norm = normalize_quality_text(text)
    grams: set[str] = set()
    for i in range(len(norm) - 1):
        gram = norm[i : i + 2]
        if any(ch in _STOP_CHARS for ch in gram):
            continue
        grams.add(gram)
    return grams
def has_minimum_information(reply: Any, user_msg: Any = "") -> bool:
    text = str(reply or "")
    norm = normalize_quality_text(text)
    if not norm:
        return False
    if any(word in norm for word in _EMOTION_WORDS):
        return True
    if "你" in norm or "您" in norm:
        return True
    if _VOCATIVE_RE.match(text.strip()):
        return True
    if _QUESTION_RE.search(text):
        return True
    if _DIGIT_RE.search(norm):
        return True
    user_grams = _content_bigrams(user_msg)
    return bool(any(gram in norm for gram in user_grams))
def _norm_in_candidates(norm: str, candidate_norms: list[str]) -> bool:
    for cand in candidate_norms:
        if norm == cand:
            return True
        if len(norm) >= 4 and norm in cand:
            return True
    return False
def strip_repeated_templates(reply: Any, candidates: Any, *, user_msg: Any = "") -> str:
    text = str(reply or "")
    if not text or not candidates:
        return text
    if not isinstance(candidates, (list, tuple)):
        candidates = [candidates]
    cand_texts = [str(c or "").strip() for c in candidates if str(c or "").strip()]
    if not cand_texts:
        return text
    candidate_norms = [normalize_quality_text(c) for c in cand_texts]
    kept: list[str] = []
    dropped = False
    for sentence in _split_sentences(text):
        norm = normalize_quality_text(sentence)
        if not norm:
            continue
        if (is_template_sentence(sentence) or is_minimal_ack(sentence)) and _norm_in_candidates(
            norm, candidate_norms
        ):
            dropped = True
            continue
        kept.append(sentence)
    if dropped:
        text = "".join(kept).strip()
        if not text:
            return ""
    if is_template_only_reply(text) and not has_minimum_information(text, user_msg):
        if any(
            is_template_only_reply(c) and not has_minimum_information(c, user_msg)
            for c in cand_texts
        ):
            return ""
        clauses = _split_clauses(text)
        if len(clauses) > 1:
            first = clauses[0].strip()
            if not first.endswith(("。", "！", "？", "!", "?", "…")):
                first += "。"
            return first
    return text
def strip_repeated_template_fragment(fragment: Any, candidates: Any) -> str:
    text = str(fragment or "")
    norm = normalize_quality_text(text)
    if not norm or not candidates:
        return text
    if not (is_template_sentence(text) or is_minimal_ack(text)):
        return text
    if not isinstance(candidates, (list, tuple)):
        candidates = [candidates]
    candidate_norms = [normalize_quality_text(c) for c in candidates if str(c or "").strip()]
    if _norm_in_candidates(norm, candidate_norms):
        return ""
    return text
def is_action_only_reply(reply: Any, reply_mode: Any) -> bool:
    if str(reply_mode or "").strip().lower() != "immersive":
        return False
    raw = str(reply or "").strip()
    if not raw:
        return False
    if _is_extra_error_sentinel(raw):
        return False
    if any(marker in raw for marker in ("处理消息", "处理超时", "请稍后重试", "未生成角色回复")):
        return False
    try:
        from llm_provider.multi_provider_gateway import _is_error_reply
        if _is_error_reply(raw):
            return False
    except Exception:  # noqa: BLE001 - 网关导入失败时按动作-only 判定，不影响主链
        pass
    from utils.reply_mode import strip_stage_directions
    stripped = strip_stage_directions(raw)
    return not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", stripped)
async def regenerate_action_only_reply(
    llm: Any,
    *,
    previous_reply: Any,
    user_msg: Any,
    system_prompt: str = "",
    history: Any = None,
    reply_mode: Any = "immersive",
    max_tokens: int = 256,
) -> str:
    if not is_action_only_reply(previous_reply, reply_mode):
        return str(previous_reply or "")
    chat = getattr(llm, "chat", None)
    if not callable(chat):
        logger.warning("[quality][step=action_only_no_llm] 网关不可用，回退安全句")
        return SAFE_MINIMAL_REPLY
    query = (
        f"{ACTION_ONLY_RETRY_INSTRUCTION}\n\n"
        f"用户刚才说：{str(user_msg or '').strip() or '（无）'}\n"
        "只输出你真正要说的一句话。"
    )
    try:
        result = chat(
            query=query,
            system_prompt=str(system_prompt or ""),
            history=list(history or []),
            temperature=0.7,
            max_tokens=max_tokens,
        )
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001 - 重生成失败必须安全回退
        logger.warning("[quality][step=action_only_retry_failed] %s", exc)
        return SAFE_MINIMAL_REPLY
    text = str(result or "").strip()
    if not text or is_action_only_reply(text, reply_mode):
        logger.info("[quality][step=action_only_retry_empty] 重试仍无台词，回退安全句")
        return SAFE_MINIMAL_REPLY
    return text
