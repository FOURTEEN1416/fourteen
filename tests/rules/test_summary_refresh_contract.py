"""摘要刷新不得卡住回复主链。"""

from __future__ import annotations

import threading
import time

from shisi.memory.legacy.conversation_summarizer import ConversationSummarizer


def _messages(count: int, offset: int = 0) -> list[dict]:
    return [
        {
            "id": i + offset,
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"message-{i + offset}",
            "character_id": "c1",
        }
        for i in range(count)
    ]


def test_stale_summary_returns_immediately_and_refreshes_in_background():
    calls: list[str] = []
    refresh_started = threading.Event()
    release = threading.Event()

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) > 1:
            refresh_started.set()
            release.wait(2)
        return f"summary-{len(calls)}"

    summarizer = ConversationSummarizer(fake_llm, non_blocking=True)
    first = _messages(30)
    _, summary = summarizer.get_chat_context(
        first, session_id="s1", character_id="c1"
    )
    assert summary == "summary-1"
    assert len(calls) == 1

    grown = first + _messages(20, offset=100)
    began = time.perf_counter()
    _, stale = summarizer.get_chat_context(
        grown, session_id="s1", character_id="c1"
    )
    elapsed = time.perf_counter() - began

    assert stale == "summary-1"
    assert elapsed < 0.1
    assert refresh_started.wait(0.5)

    release.set()
    deadline = time.time() + 1.0
    while summarizer._refresh_inflight and time.time() < deadline:
        time.sleep(0.02)

    _, refreshed = summarizer.get_chat_context(
        grown, session_id="s1", character_id="c1"
    )
    assert refreshed == "summary-2"
