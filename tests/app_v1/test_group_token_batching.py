"""群聊 token 无损合批与群世界回写 owner 核实测试。"""

from __future__ import annotations

from group_runtime.runtime import _DeltaBatcher


def test_delta_batcher_lossless_and_reduces_frames() -> None:
    deltas = ["这", "就", "是", "一", "段", "比", "较", "长", "的", "群", "聊", "回", "复", "测", "试", "文", "本", "。还要", "接着说"]
    out: list[str] = []
    emitted = 0
    batcher = _DeltaBatcher(max_chars=18, max_wait=60)
    for d in deltas:
        piece = batcher.add(d)
        if piece:
            emitted += 1
            out.append(piece)
    tail = batcher.flush()
    if tail:
        emitted += 1
        out.append(tail)
    assert "".join(out) == "".join(deltas)
    assert emitted < len(deltas)


def test_delta_batcher_punctuation_and_explicit_flush() -> None:
    b = _DeltaBatcher(max_chars=100, max_wait=60)
    assert b.add("嗯") == ""
    assert b.add("，") == ""  # 逗号不作句末强切
    assert b.add("我先走了。") == "嗯，我先走了。"
    assert b.flush() == ""
    assert b.add("尾巴") == ""
    assert b.flush() == "尾巴"
