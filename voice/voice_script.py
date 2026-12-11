from __future__ import annotations

import re

_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_HEADER_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_QUOTE_RE = re.compile(r"(?m)^\s{0,3}>\s?")
_LIST_RE = re.compile(r"(?m)^\s*(?:[-*+·]|\d+[.、)])\s+")
_EMPHASIS_RE = re.compile(r"\*\*|__|~~|\*|`")
_STRONG_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__", re.DOTALL)
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F\u200D]+"
)
_BREAK_PUNCT = "。！？…!?．，、；：,;:"
_DUP_PUNCT_RE = re.compile(r"([，。！？、；：])\1+")
_SPACE_RE = re.compile(r"[ \t\u3000]{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([，。！？、；：…])")
def to_spoken_script(text: object, *, max_chars: int = 200) -> str:
    from utils.prompt_sanitize import _strip_system_markers
    from utils.reply_mode import strip_stage_directions
    s = str(text or "")
    if not s.strip():
        return ""
    s = _CODE_FENCE_RE.sub("", s)
    s = _strip_system_markers(s)
    s = _STRONG_RE.sub(lambda m: m.group(1) or m.group(2) or "", s)
    s = strip_stage_directions(s)
    s = _INLINE_CODE_RE.sub(r"\1", s)
    s = _HEADER_RE.sub("", s)
    s = _QUOTE_RE.sub("", s)
    s = _LIST_RE.sub("", s)
    s = _EMPHASIS_RE.sub("", s)
    s = _URL_RE.sub("", s)
    s = _EMOJI_RE.sub("", s)
    parts: list[str] = []
    for raw_line in s.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not parts:
            parts.append(line)
        elif parts[-1] and parts[-1][-1] in _BREAK_PUNCT:
            parts[-1] = parts[-1] + line
        else:
            parts[-1] = f"{parts[-1]}，{line}"
    out = "".join(parts)
    out = _DUP_PUNCT_RE.sub(r"\1", out)
    out = _SPACE_RE.sub(" ", out)
    out = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", out)
    out = out.strip()
    return out[:max_chars]
