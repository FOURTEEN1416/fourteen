from __future__ import annotations

import logging
import re

logger = logging.getLogger("address_terms")
LEGAL_FALLBACK = "你"
AFFECTIONATE_TERMS = frozenset(
    {"笨蛋", "傻瓜", "傻瓜蛋", "小笨蛋", "小傻瓜", "笨死了", "呆子", "傻丫头", "小坏蛋"}
)
_VOCATIVE_RE = re.compile(
    r"^[\s『「“\"'【\[（(]*([\u4e00-\u9fffA-Za-z0-9]{1,6})\s*[，,、：:！!~～]"
)
_SELF_VOCATIVE_RE = re.compile(
    r"(?:叫你|喊你|称呼你(?:为|作)?|管你叫)\s*[「『“\"'【\[]?"
    r"([\u4e00-\u9fffA-Za-z0-9]{1,8})"
)
_SELF_VOCATIVE_TRIM = "和跟与的吧呀啊呢哦嘛啦了，,。.！!？?~～"
_SELF_VOCATIVE_STOP = {
    "你", "您", "什么", "怎么", "老师", "同学", "大家",
    "起床", "吃饭", "回家", "过来", "出去", "进来", "睡觉", "上课", "放学",
    "作业", "一声", "一下", "名字",
}
_SELF_INTRO_NAME_RE = re.compile(
    r"(?:我叫|我的名字是|名字叫|(?<!别)(?<!不要)叫我)\s*"
    r"([\u4e00-\u9fffA-Za-z0-9]{1,6})(?=[，,。.！!？?、\s]|$)"
)
_SELF_INTRO_STOP = {
    "什么", "怎么", "这个", "那个", "一个", "上班", "学生", "军训", "后端",
    "前端", "安全", "工作", "老师", "同学",
}
_BOUNDARY_CHARS = r"\s，,、：:；;。！!？?~～·…—\-—"
_PUNCT_PAIR_RE = re.compile(r"([，,、：:；;])\s*([。！!？?~～])")
_PUNCT_DUP_RE = re.compile(r"([，,、：:；;])[\s，,、：:；;]*")
_PUNCT_HEAD_RE = re.compile(r"^[\s，,、：:；;。！!？?~～]+")
_SPACE_DUP_RE = re.compile(r"[ \t]{2,}")
def extract_self_vocatives(text: str) -> set[str]:
    out: set[str] = set()
    for m in _SELF_VOCATIVE_RE.finditer(str(text or "")):
        name = m.group(1).strip().strip(_SELF_VOCATIVE_TRIM)
        if name and name not in _SELF_VOCATIVE_STOP and 1 <= len(name) <= 8:
            out.add(name)
    return out
def character_card_self_names(character_id: str) -> set[str]:
    cid = str(character_id or "").strip()
    if not cid:
        return set()
    try:
        from utils.character_resolver import characters_dir
        path = characters_dir() / f"{cid}.json"
        if not path.exists():
            return set()
        import json
        card = json.loads(path.read_text(encoding="utf-8"))
        fields = ("creator_notes", "mes_example", "first_mes")
        text = "\n".join(str(card.get(f) or "") for f in fields)
        return extract_self_vocatives(text)
    except Exception as e:  # noqa: BLE001
        logger.debug("character card self names resolve failed: %s", e)
        return set()
def card_vocative_guard(*texts: str) -> str:
    names: set[str] = set()
    for text in texts:
        names |= extract_self_vocatives(text)
    if not names:
        return ""
    return (
        "⚠️ 卡文中的「叫你 X」指**你自己**的称呼（角色名/自称），"
        "不是用户的名字；绝不能用来称呼用户。"
    )
def ai_self_name_from_profile(profile: dict | None) -> str:
    p = profile or {}
    name = str(p.get("user_calls_ai") or "").strip()
    if not name or name in {"你", "您"} or len(name) > 12:
        return ""
    return name
def self_intro_name(text: str) -> str:
    m = _SELF_INTRO_NAME_RE.search(str(text or ""))
    if not m:
        return ""
    name = m.group(1).strip().strip("吧啊呀呢哦嘛啦了")
    if name in _SELF_INTRO_STOP or "的" in name or len(name) > 6:
        return ""
    return name
def resolve_user_address_from_profile(
    profile: dict | None,
    character_id: str = "",
    denied: set[str] | frozenset[str] | None = None,
) -> str:
    p = profile or {}
    nick = str(p.get("nickname") or "").strip()
    blocked = set(denied or ())
    blocked |= character_name_derivatives(character_id)
    blocked |= character_card_self_names(character_id)
    semantics = int(p.get("_address_semantics") or p.get("address_semantics") or 0)
    nick_trusted = bool(
        nick
        and nick not in blocked
        and nick not in {"你", "您"}
        and not (semantics < 2 and str(p.get("user_calls_ai") or "").strip())
    )
    if nick_trusted:
        return nick
    intro = self_intro_name(str(p.get("self_intro") or ""))
    if intro and intro not in blocked:
        return intro
    return LEGAL_FALLBACK
def _profile_projection(session_key: str) -> dict:
    try:
        from shisi.agent_plane.runtime import project_profile_for
        return project_profile_for(str(session_key or "")) or {}
    except Exception as e:  # noqa: BLE001
        logger.debug("profile projection resolve failed: %s", e)
        return {}
def _profile_nickname(session_key: str) -> str:
    return resolve_user_address_from_profile(_profile_projection(session_key))
def _profile_user_calls_ai(session_key: str) -> str:
    return ai_self_name_from_profile(_profile_projection(session_key))
def _denied_names(session_key: str) -> set[str]:
    try:
        from shisi.agent_plane.runtime import denied_names_for
        return {
            str(x).strip() for x in denied_names_for(str(session_key or "")) if str(x).strip()
        }
    except Exception as e:  # noqa: BLE001
        logger.debug("denied names resolve failed: %s", e)
        return set()
def character_name_derivatives(character_id: str) -> set[str]:
    if not str(character_id or "").strip():
        return set()
    try:
        from utils.character_resolver import display_name
        name = str(display_name(str(character_id or "")) or "").strip()
    except Exception as e:  # noqa: BLE001
        logger.debug("character name resolve failed: %s", e)
        name = ""
    out: set[str] = set()
    chars = [c for c in name if "\u4e00" <= c <= "\u9fff"]
    if len(chars) < 2:
        return out
    for c in chars:
        out.add(c + c)
    for i in range(len(chars) - 1):
        out.add(chars[i] + chars[i + 1])
    last = chars[-1]
    for prefix in ("小", "阿", "老", "大"):
        out.add(prefix + last)
    out.add(name)
    return out
def resolve_address(session_key: str, character_id: str = "") -> tuple[str, frozenset[str]]:
    nick = _profile_nickname(session_key)
    denied = _denied_names(session_key)
    forbidden: set[str] = (
        character_name_derivatives(character_id)
        | character_card_self_names(character_id)
        | denied
    )
    legal = nick if nick and nick not in denied and nick not in forbidden else LEGAL_FALLBACK
    forbidden.discard(legal)
    return legal, frozenset(forbidden)
def address_prompt_block(session_key: str, character_id: str = "") -> str:
    if not str(session_key or "").strip():
        return ""
    legal, _ = resolve_address(session_key, character_id)
    denied = _denied_names(session_key)
    ai_name = _profile_user_calls_ai(session_key)
    card_names = character_card_self_names(character_id)
    lines = [
        "# 用户称呼（最高优先级，唯一合法来源）",
        f"- 称呼用户**只能**用：「{legal}」；其余场合一律用代词「你/你的」。",
        "- **你自己的名字（以及名字里的字、字的各种叠写与变体）永远只能指你自己**，"
        "任何情况下不得用来称呼用户，也不得当成用户的名字。",
    ]
    if ai_name and ai_name != legal:
        lines.append(
            f"- 用户平时叫你「{ai_name}」——这是**你**的称呼，不是用户的名字；"
            "不得反过来用它称呼用户。"
        )
    if card_names:
        lines.append(
            "- 角色卡里出现的「叫你 X」（"
            + "、".join(f"「{n}」" for n in sorted(card_names))
            + "）是**角色自己的称呼**，不是用户的名字，绝不能用来称呼用户。"
        )
    else:
        lines.append(
            "- 角色卡/人设文本里若出现「叫你 X」，X 指**你自己**，"
            "不是用户的名字，绝不能用来称呼用户。"
        )
    lines.append(
        "- 自称只能用「我」（或角色名本身）；不得用「你」指代自己，"
        "也不得把自己的名字/卡文自称当成对用户的称呼。"
    )
    if denied:
        lines.append(
            "【被否认称呼】以下名字已被用户明确否认（用户说过「谁是X/X是谁/我不是X/别叫我X」）："
            + "、".join(f"「{d}」" for d in sorted(denied))
            + "。任何场景下都不得再用这些名字称呼用户——包括道歉、复盘、引用历史时；"
            "对用户只能称「你」。"
        )
    lines.append("- 亲密语气呼语（如「笨蛋」「傻瓜」）是语气不是称呼，不受此限。")
    return "\n".join(lines)
def strip_illegal_vocative(
    text: str, legal: str, forbidden: frozenset[str] | set[str]
) -> str:
    s = str(text or "")
    m = _VOCATIVE_RE.match(s)
    if not m:
        return s
    token = m.group(1)
    if token in AFFECTIONATE_TERMS or token == legal:
        return s
    if token in set(forbidden):
        rest = s[m.end(1):]
        rest = _PUNCT_HEAD_RE.sub("", rest)
        return rest
    return s
def strip_forbidden_vocatives(
    text: str, legal: str, forbidden: frozenset[str] | set[str]
) -> str:
    s = str(text or "")
    if not s:
        return s
    targets = sorted(
        (t for t in set(forbidden) if t and t != legal),
        key=len,
        reverse=True,
    )
    for aff in AFFECTIONATE_TERMS:
        for tok in targets:
            if aff + tok in s:
                s = s.replace(aff + tok, aff)
    for tok in targets:
        pat = re.compile(
            rf"(?:(?<=^)|(?<=\n)|(?<=[{_BOUNDARY_CHARS}]))"
            + re.escape(tok)
            + rf"(?=[{_BOUNDARY_CHARS}]|$)"
        )
        s = pat.sub("", s)
    s = _PUNCT_PAIR_RE.sub(r"\1", s)
    s = _PUNCT_DUP_RE.sub(r"\1", s)
    s = _PUNCT_HEAD_RE.sub("", s)
    s = _SPACE_DUP_RE.sub(" ", s)
    s = s.strip()
    if len(s) < 2:
        return ""
    return s
def scrub_text(
    text: str, legal: str, forbidden: frozenset[str] | set[str]
) -> str:
    s = str(text or "")
    if not s:
        return s
    tokens = [t for t in set(forbidden) if t and t != legal]
    for tok in sorted(tokens, key=len, reverse=True):
        s = re.sub(rf"[（(][^（()）]*{re.escape(tok)}[^（()）]*[）)]", "", s)
    return strip_forbidden_vocatives(s, legal, forbidden)
