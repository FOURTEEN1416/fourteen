"""语言风格引擎：把「像真人发微信」变成确定性后处理，而不是指望模型自觉。

1.2.0 的真实现状（真实云端实测）
--------------------------------
用户埋了暗号，她回的是四行、带句号、还带省略号的长段落：

    行，记下了。
    哼，搞得跟什么秘密情报一样。
    蓝莓七号……
    下次见面要是说错，看我怎么收拾你。

prompt 里写了「短句、少标点」，模型照样四条长句。`split_reply_for_wechat`
供外部消息通道 connector（speaker / humanize_delivery 也会复用）使用；
App BFF 的单聊、群聊与朋友圈回复统一由本文件的 `plan_bubbles` 收口
（`routes_chat.py`、`routes_moments.py` 均调用），所以风格这件事必须有代码兜底。

三件事
------
1. `de_punctuate`  —— 去标点：。，！？；：、 以及全角/半角变体；问句靠语序。
2. `plan_bubbles`  —— 拆条：单聊每条 ≤30 字，多人每条 ≤45 字；长回复始终按 max_chars
   继续拆块，不合并超长尾气泡。
3. `looks_repetitive` —— 连续两条不得同一句式开头、不得复述上一轮。

风格参数按角色存在 `app_style_profile`（见 threads.get_style/put_style），
默认值即产品语义，角色级只做覆盖。
"""

from __future__ import annotations

import re
from typing import Any

# ── 默认风格（产品语义，不是配置项）────────────────────

DEFAULT_STYLE: dict[str, Any] = {
    # 标点：默认一条都不留；exception 见 _KEEP
    "punctuation_rate": 0.0,
    # 单条气泡字数上限
    "max_chars": 30,
    # 多人会话里的上限（每人只说一句）
    "multi_max_chars": 45,
    # 表情：默认不加
    "emoji_rate": 0.0,
    # 角色口头禅（不强制出现，只用于校验「像不像」）
    "particles": [],
    # 称呼（她怎么叫你）
    "address_terms": [],
    # 建议的回复节奏（毫秒，前端「正在输入」用）
    "reply_delay": 900,
}

# 需要剥掉的标点（全角 + 半角 + 常见替代）
_PUNCT = "。，！？；：、,.!?;:～~"
PUNCT = _PUNCT
# 允许保留的：省略号最多一处（可选），破折号统一成省略号
_ELLIPSIS = "…"

# 「元话术」：出现即说明模型在自我暴露，必须剥掉整句
_META_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"作为(一个)?\s*(AI|ai|人工智能|语言模型|助手)[^。！？\n]*"),
    re.compile(r"(我|本)?(是|作为)(一个)?\s*(AI|ai|人工智能|语言模型)[^。！？\n]*"),
    re.compile(r"账号与\s*Web\s*端[^。！？\n]*", re.IGNORECASE),
    re.compile(r"根据(你的|您的)(资料|画像|信息)[^。！？\n]*"),
    re.compile(r"(系统|提示词|prompt)[^。！？\n]*", re.IGNORECASE),
)

# 句子切分：换行 + 标点都算断点
_SENT_SPLIT = re.compile(f"[\\n\\r]+|[{re.escape(_PUNCT)}]+")


def style_of(override: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并角色级覆盖与默认风格（只认白名单键，别把脏数据带进来）。"""
    merged = dict(DEFAULT_STYLE)
    for key, value in (override or {}).items():
        if key in DEFAULT_STYLE and value is not None:
            merged[key] = value
    return merged


def strip_meta(text: str) -> str:
    """删掉「作为 AI」「根据你的资料」这类自我暴露的句子。"""
    out = str(text or "")
    for pattern in _META_PATTERNS:
        out = pattern.sub("", out)
    return out


# 表情符号：默认一条都不留（emoji_rate=0），范围覆盖常见 emoji 与变体选择符
_EMOJI = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F0FF"
    "\U00002190-\U000021FF"
    "\U0000FE0E-\U0000FE0F"
    "\U0001F1E6-\U0001F1FF"
    "\U0000200D"
    "\U00002B00-\U00002BFF"
    "]+"
)


def de_punctuate(text: str, *, keep_ellipsis: bool = False) -> str:
    """去标点与表情。问句靠语序，不靠问号。

    省略号默认也去掉（她打字不带这个）；需要保留时最多留一处。
    """
    raw = _EMOJI.sub("", strip_meta(str(text or "")))
    ellipsis_used = False
    chars: list[str] = []
    for ch in raw:
        if ch == _ELLIPSIS or ch == "⋯":
            if keep_ellipsis and not ellipsis_used:
                chars.append(_ELLIPSIS)
                ellipsis_used = True
            continue
        if ch in _PUNCT:
            continue
        chars.append(ch)
    # 破折号/书名号成对残留不额外处理：它们不属于「语气标点」
    out = "".join(chars)
    # 多空格收成一个；行首行尾空格去掉
    out = re.sub(r"[ \t]{2,}", " ", out)
    return "\n".join(line.strip() for line in out.splitlines()).strip()


def _clauses(text: str) -> list[str]:
    """把一段话切成句子（换行与标点都是断点），丢掉空片段。"""
    parts = [p.strip() for p in _SENT_SPLIT.split(strip_meta(str(text or "")))]
    return [p for p in parts if p]


# 长句内部的优先断点：尽量在关联词 / 转折词前断开，别把半个词切到两条气泡里
_BREAK_WORDS = (
    "然后", "但是", "不过", "所以", "因为", "其实", "而且", "还有", "只是", "可是",
    "如果", "虽然", "结果", "后来", "最后", "不然", "要不", "或者", "反正", "毕竟",
    "就是说", "我觉得", "我知道", "你看", "对了", "算了", "说真的", "总之", "另外",
    "于是", "接着", "同时",
)
_BREAK_RE = re.compile("|".join(sorted(map(re.escape, _BREAK_WORDS), key=len, reverse=True)))


def _split_long_clause(clean: str, max_chars: int) -> list[str]:
    """把没有标点的超长单句切成 ≤max_chars 的均分短块。

    断点优先级：关联词前 / 空格后（靠近均分目标长度）；找不到就在均分位置切，
    并避免把英文数字单词从中间切开。
    """
    rest = clean.strip()
    if not rest:
        return []
    if len(rest) <= max_chars:
        return [rest]
    chunks: list[str] = []
    while len(rest) > max_chars:
        n = -(-len(rest) // max_chars)
        target = -(-len(rest) // n)
        lo = max(4, target - 6)
        cuts: list[int] = []
        for m in _BREAK_RE.finditer(rest, lo):
            if m.start() > max_chars:
                break
            if m.start() >= 4:
                cuts.append(m.start())
        for i in range(lo, max_chars):
            if rest[i] == " ":
                cuts.append(i + 1)
        cut = min(cuts, key=lambda c: (abs(c - target), -c)) if cuts else target
        if (
            0 < cut < len(rest)
            and rest[cut - 1].isascii()
            and rest[cut - 1].isalnum()
            and rest[cut].isascii()
            and rest[cut].isalnum()
        ):
            j = cut
            while j > lo and rest[j - 1].isascii() and rest[j - 1].isalnum():
                j -= 1
            if j > 0:
                cut = j
        piece = rest[:cut].strip()
        if piece:
            chunks.append(piece)
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


def _pack(clauses: list[str], max_chars: int) -> list[str]:
    """把短句按顺序装进不超过 max_chars 的气泡里。

    * 单句 ≤ 上限 → 和相邻短句拼装；
    * 无标点超长单句（> 上限）→ 先拆成 ≤max_chars 的短块（优先关联词/空格，均分目标长度）；
    * 装不下就开新气泡；
    * 太短的尾巴（<6 字）仅在合并后不超过 max_chars 时并回上一条，避免超长气泡。
    """
    bubbles: list[str] = []
    for clause in clauses:
        clean = de_punctuate(clause, keep_ellipsis=False)
        if not clean:
            continue
        for piece in _split_long_clause(clean, max_chars):
            if bubbles and len(bubbles[-1]) + 1 + len(piece) <= max_chars:
                bubbles[-1] = f"{bubbles[-1]} {piece}"
            else:
                bubbles.append(piece)
    if (
        len(bubbles) >= 2
        and len(bubbles[-1]) < 6
        and len(bubbles[-1]) + 1 + len(bubbles[-2]) <= max_chars
    ):
        tail = bubbles.pop()
        bubbles[-1] = f"{bubbles[-1]} {tail}".strip()
    return bubbles


def plan_bubbles(
    text: str,
    *,
    style: dict[str, Any] | None = None,
    multi: bool = False,
    max_chars: int | None = None,
) -> list[str]:
    """把模型原文变成「一条条要发出去的消息」。

    这是 App 单聊与多人的唯一入口：`done` 事件里的 `bubbles` 直接来自这里，
    前端不做二次加工，保证「风格只在服务端定一次」。

    输入必须是**还没去标点/换行的原文**：先按换行与标点切句，再逐句去标点、打包，
    否则长段落会被 de_punctuate 抹成一个无标点 clause 而无法分块。
    每条气泡严格 ≤ max_chars，长回复继续增加条数，不做尾块合并。
    """
    cfg = style_of(style)
    limit_chars = int(
        max_chars
        if max_chars is not None
        else (cfg["multi_max_chars"] if multi else cfg["max_chars"])
    )
    limit_chars = max(8, limit_chars)
    return _pack(_clauses(text), limit_chars)


# ── 语音短句分段（TTS 专用）─────────────────────────────

_VOICE_PUNCT = "。！？!?；;…，,、：:～~"
_VOICE_SPLIT_RE = re.compile(f"[\\s]+|[{re.escape(_VOICE_PUNCT)}]+")
_QUOTE_TRIM = "\"'“”‘’「」『』 "


def spoken_script(text: str, *, max_chars: int = 4000) -> str:
    """把模型回复清洗成「能读出口」的文本：去掉括号/星号动作、心理旁白、markdown、
    emoji、URL、代码块，保留语气标点供分段。"""
    from voice.voice_script import to_spoken_script

    return to_spoken_script(text, max_chars=max_chars)


def _join_voice(left: str, right: str) -> str:
    if left and right and left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum():
        return f"{left} {right}"
    return f"{left}{right}"


def plan_voice_segments(
    text: str,
    *,
    min_chars: int = 8,
    max_chars: int = 18,
) -> list[str]:
    """把回复切成「真人短句」给 TTS 分段合成。

    * 先剥离括号/星号动作、心理描写、旁白、emoji、markdown（TTS 绝不念这些）；
    * 再按标点 / 换行断句，超长句按关联词优先 `_split_long_clause` 切；
    * 按顺序打包到 ≤ max_chars（默认 18），短尾从上一段挪字补齐到约 min_chars；
    * 单段严格不超过 max_chars；只有整条回复本身很短时才可能短于 min_chars。
    """
    script = spoken_script(text)
    if not script:
        return []
    pieces: list[str] = []
    for part in _VOICE_SPLIT_RE.split(script):
        clean = (part or "").strip().strip(_QUOTE_TRIM)
        clean = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", clean)
        if not clean:
            continue
        for sub in _split_long_clause(clean, max_chars):
            sub = sub.strip().strip(_QUOTE_TRIM)
            if sub:
                pieces.append(sub)
    segments: list[str] = []
    for piece in pieces:
        if segments:
            merged = _join_voice(segments[-1], piece)
            if len(merged) <= max_chars:
                segments[-1] = merged
                continue
        segments.append(piece)
    # 短尾（例如最后 1–5 个语气词）从上一段挪字，尽量让每段 ≥ min_chars 且不超上限。
    if len(segments) >= 2 and len(segments[-1]) < min_chars:
        tail = segments[-1]
        prev = segments[-2]
        need = min_chars - len(tail)
        take = min(need, max(0, len(prev) - min_chars))
        if take > 0:
            segments[-2] = prev[:-take]
            segments[-1] = prev[-take:] + tail
    # 中段出现过短片段（口气词独立成段）时，尝试与前一段合并（不超上限）。
    for i in range(len(segments) - 1, 0, -1):
        if len(segments[i]) < min_chars:
            merged = _join_voice(segments[i - 1], segments[i])
            if len(merged) <= max_chars:
                segments[i - 1] = merged
                segments.pop(i)
    return [s for s in segments if s]


# ── 重复检测 ──────────────────────────────────────────

_FILLER_PREFIX = re.compile(r"^(嗯+|哦+|啊+|嘿+|那个|就是|所以|然后)")


def _head_signature(text: str, size: int = 4) -> str:
    """取句首特征：去掉语气词后的前 N 个字。"""
    raw = de_punctuate(text)
    raw = _FILLER_PREFIX.sub("", raw)
    return raw[:size]


def looks_repetitive(reply: str, previous: list[str] | None = None) -> bool:
    """是否和最近两条雷同（同句式开头 / 整句复述）。"""
    text = de_punctuate(reply)
    if not text:
        return False
    sig = _head_signature(text)
    for prev in list(previous or [])[-2:]:
        prev_text = de_punctuate(prev)
        if not prev_text:
            continue
        if text == prev_text:
            return True
        if sig and sig == _head_signature(prev_text):
            return True
        # 一条是另一条的完整前缀（复述上一轮开头）也算
        if len(text) >= 6 and prev_text.startswith(text[:6]):
            return True
    return False


def diversify(reply: str, previous: list[str] | None = None) -> str:
    """撞句式时的最小修正：换一个语气开头（不改变语义，保留原文标点/换行）。"""
    if not looks_repetitive(reply, previous):
        return reply
    for prefix in ("嗯 ", "也行 ", "说真的 "):
        candidate = f"{prefix}{reply}"
        if not looks_repetitive(candidate, previous):
            return candidate
    return reply


def reply_delay_ms(bubbles: list[str], style: dict[str, Any] | None = None) -> int:
    """估算「正在输入」时长：按字数，60–1400ms 之间。"""
    cfg = style_of(style)
    base = int(cfg.get("reply_delay") or 900)
    chars = sum(len(b) for b in bubbles)
    return max(60, min(1400, base // 3 + chars * 18))


__all__ = [
    "DEFAULT_STYLE",
    "de_punctuate",
    "diversify",
    "looks_repetitive",
    "plan_bubbles",
    "reply_delay_ms",
    "strip_meta",
    "style_of",
]
