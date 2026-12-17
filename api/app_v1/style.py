"""语言风格引擎：把「像真人发微信」变成确定性后处理，而不是指望模型自觉。

1.2.0 的真实现状（真实云端实测）
--------------------------------
用户埋了暗号，她回的是四行、带句号、还带省略号的长段落：

    行，记下了。
    哼，搞得跟什么秘密情报一样。
    蓝莓七号……
    下次见面要是说错，看我怎么收拾你。

prompt 里写了「短句、少标点」，模型照样四条长句。`split_reply_for_wechat`
挂在微信 connector（speaker / humanize_delivery 也会复用），App BFF 不走它，
单聊/群聊回复条数一律由本文件的 `plan_bubbles` 收口。所以风格这件事必须有代码兜底。

三件事
------
1. `de_punctuate`  —— 去标点：。，！？；：、 以及全角/半角变体；问句靠语序。
2. `plan_bubbles`  —— 拆条：单聊最多 2 条、每条 ≤30 字；多人每人 1 条、≤45 字。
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
    # 一次回复最多几条气泡
    "max_bubbles": 2,
    # 多人会话里的上限（每人只说一句）
    "multi_max_chars": 45,
    "multi_max_bubbles": 1,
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


def _pack(clauses: list[str], max_chars: int) -> list[str]:
    """把短句按顺序装进不超过 max_chars 的气泡里。

    * 单句略超长（≤1.5×上限）→ 整条发，不硬切：截图里「先」/「把外套找出来穿上」
      这种半个词的断句比稍长一条难看得多；
    * 真超长（>1.5×上限）→ 优先在空格处断开，找不到才按上限切；
    * 装不下就开新气泡；
    * 太短的尾巴（<6 字）并回上一个气泡，避免「嗯」单独一条的碎片感。
    """
    hard_cap = max(max_chars, int(max_chars * 1.5))
    bubbles: list[str] = []
    for clause in clauses:
        clean = de_punctuate(clause, keep_ellipsis=False)
        if not clean:
            continue
        # 真正超长才切，且优先切在空格/词边界上
        while len(clean) > hard_cap:
            cut = clean.rfind(" ", max_chars // 2, hard_cap)
            if cut <= 0:
                cut = hard_cap
            bubbles.append(clean[:cut].strip())
            clean = clean[cut:].strip()
        if not clean:
            continue
        if bubbles and len(bubbles[-1]) + 1 + len(clean) <= max_chars:
            bubbles[-1] = f"{bubbles[-1]} {clean}"
        else:
            bubbles.append(clean)
    # 碎片合并：最后一条太短且不是唯一一条 → 并进上一条（允许略微超限）
    if len(bubbles) >= 2 and len(bubbles[-1]) < 6:
        tail = bubbles.pop()
        bubbles[-1] = f"{bubbles[-1]} {tail}".strip()
    return bubbles


def plan_bubbles(
    text: str,
    *,
    style: dict[str, Any] | None = None,
    multi: bool = False,
    max_chars: int | None = None,
    max_bubbles: int | None = None,
) -> list[str]:
    """把模型原文变成「一条条要发出去的消息」。

    这是 App 单聊与多人共用的唯一入口：`done` 事件里的 `bubbles` 直接来自这里，
    前端不做二次加工，保证「风格只在服务端定一次」。
    """
    cfg = style_of(style)
    limit_chars = int(
        max_chars
        if max_chars is not None
        else (cfg["multi_max_chars"] if multi else cfg["max_chars"])
    )
    limit_count = int(
        max_bubbles
        if max_bubbles is not None
        else (cfg["multi_max_bubbles"] if multi else cfg["max_bubbles"])
    )
    limit_chars = max(8, limit_chars)
    limit_count = max(1, limit_count)

    bubbles = _pack(_clauses(text), limit_chars)
    if not bubbles:
        return []
    if len(bubbles) > limit_count:
        # 超出条数：保留前几条，剩下的并进最后一条（宁可长一点，不要刷屏）
        head = bubbles[: limit_count - 1]
        tail = " ".join(bubbles[limit_count - 1 :]).strip()
        bubbles = [*head, tail]
    return bubbles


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
    """撞句式时的最小修正：换一个语气开头（不改变语义）。"""
    if not looks_repetitive(reply, previous):
        return reply
    text = de_punctuate(reply)
    for prefix in ("嗯 ", "也行 ", "说真的 "):
        candidate = f"{prefix}{text}"
        if not looks_repetitive(candidate, previous):
            return candidate
    return text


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
