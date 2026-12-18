"""模型内部推理 / 思考标签的统一清洗层。

背景
----
带推理能力的模型会把「内部思考」通过两条渠道泄漏到用户可见回复：

1. 独立字段：`delta.reasoning_content` / `message.reasoning_content`——
   provider 选取字段时必须整段丢弃，不得拼进正文；
2. 正文内嵌标签：思考块包在 ``<think>…</think>`` 里，标签可能跨 chunk
   分片、可能未闭合、流结束后还残留游离的 ``</think>``。

本模块提供：

* :class:`ReasoningFilter`——流式状态机，逐 chunk 喂入，只外发思考块之外的
  正文；跨分片标签、未闭合 think、游离残留标签都能正确收口；
* :func:`clean_reasoning`——非流式 / 落库前 / 路由出包前的一次性最终清洗。

边界：只剥除思考字段与 ``<think>`` 标签块；**不做英文句子删除**，用户或角色
自己的正常英文对话原样保留。
"""

from __future__ import annotations

import re
from collections.abc import Iterator

# 标签大小写不敏感；允许标签名后带属性/空白，如 <think type="reasoning">。
_OPEN_TAG = re.compile(r"<think\b[^>]*>", re.IGNORECASE)
_CLOSE_TAG = re.compile(r"</think\b[^>]*>", re.IGNORECASE)
# 标签缺少收尾 `>` 时的宽松形态（分片边界上可能只到 `<think` / `</think`）。
_OPEN_LOOSE = re.compile(r"<think\b[^\s>]*", re.IGNORECASE)
_CLOSE_LOOSE = re.compile(r"</think\b[^\s>]*", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

_OPEN_TOKEN = "<think"
_CLOSE_TOKEN = "</think"


def _consume_open(rest: str) -> int:
    m = _OPEN_TAG.match(rest)
    if m:
        return m.end()
    m = _OPEN_LOOSE.match(rest)
    return m.end() if m else 0


def _consume_close(rest: str) -> int:
    m = _CLOSE_TAG.match(rest)
    if m:
        return m.end()
    m = _CLOSE_LOOSE.match(rest)
    return m.end() if m else 0


class ReasoningFilter:
    """流式思考块状态机。

    用法::

        flt = ReasoningFilter()
        async for piece in upstream:
            safe = flt.feed(piece)
            if safe:
                yield safe
        tail = flt.finish()
        if tail:
            yield tail
    """

    def __init__(self) -> None:
        self._in_think = False
        self._pending = ""
        # 模型可能把推理直接塞进 content 且漏掉开标签，只留收尾的 </think>。
        # 在看到第一段正常正文（首个汉字）之前先扣住前缀，等 </think> 出现时整体丢弃，
        # 避免流式阶段把英文推理抢先发给气泡；正常中文回复在首个汉字到达时立即可流式。
        self._committed = False

    @property
    def in_think(self) -> bool:
        return self._in_think

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._pending += chunk
        out: list[str] = []

        while True:
            if self._in_think:
                close_idx = self._pending.lower().find(_CLOSE_TOKEN)
                if close_idx == -1:
                    # 保留可能构成半个闭合标签的尾部字符，避免跨分片丢标签边界。
                    keep = min(len(self._pending), len(_CLOSE_TOKEN) - 1)
                    self._pending = self._pending[-keep:]
                    break
                rest = self._pending[close_idx:]
                consumed = _consume_close(rest)
                self._in_think = False
                self._pending = rest[consumed:]
                continue

            open_idx = self._pending.lower().find(_OPEN_TOKEN)
            close_idx = self._pending.lower().find(_CLOSE_TOKEN)
            if close_idx != -1 and (open_idx == -1 or close_idx < open_idx):
                # 游离的闭合标签：多半是「无开标签的推理 + </think> + 正文」，
                # 标签前的整段内容都是内部推理，必须整体丢弃，不能当正文外发。
                rest = self._pending[close_idx:]
                consumed = _consume_close(rest)
                self._pending = rest[consumed:]
                self._committed = True
                continue
            if open_idx == -1:
                if not self._committed and not _CJK_RE.search(self._pending):
                    # 暂未出现汉字：可能是无标签的英文推理，先全量扣住等 </think>。
                    break
                keep = min(len(self._pending), len(_OPEN_TOKEN) - 1)
                safe = self._pending[: len(self._pending) - keep] if keep else self._pending
                if safe:
                    out.append(safe)
                    self._committed = True
                self._pending = self._pending[-keep:] if keep else ""
                break
            prefix = self._pending[:open_idx]
            if prefix:
                out.append(prefix)
                self._committed = True
            rest = self._pending[open_idx:]
            consumed = _consume_open(rest)
            self._in_think = True
            self._pending = rest[consumed:]

        return "".join(out)

    def finish(self) -> str:
        """流结束收口：未闭合 think 的尾部思考整体丢弃；其余残留标签剥离。"""
        if self._in_think:
            self._pending = ""
            return ""
        cleaned = _CLOSE_LOOSE.sub("", self._pending)
        self._pending = ""
        return cleaned


def clean_reasoning(text: str | None) -> str:
    """一次性最终清洗：剥除思考块、未闭合 think 与残留标签，折叠多余空行。"""
    if not text:
        return ""
    flt = ReasoningFilter()
    out = flt.feed(text)
    out += flt.finish()
    # 兜底：状态机之外若残留完整标签，直接摘除。
    out = _OPEN_TAG.sub("", out)
    out = _CLOSE_TAG.sub("", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def iter_clean_stream(chunks: Iterator[str]) -> Iterator[str]:
    """把一个同步/异步可迭代的 chunk 流过状态机（provider 链式复用）。"""
    flt = ReasoningFilter()
    for chunk in chunks:
        safe = flt.feed(chunk)
        if safe:
            yield safe
    tail = flt.finish()
    if tail:
        yield tail
