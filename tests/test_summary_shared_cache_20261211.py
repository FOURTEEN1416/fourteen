"""2026-12-11 性能批：对话摘要跨 worker 共享缓存。

生产 4 个 worker 各自持有一份进程内摘要缓存，同一会话被轮询到不同 worker
时必然 miss。实测重启后 7/7 轮都在回复路径里同步重算摘要（每轮 4~9s）。
本文件钉死：同一 SQLite 库上的不同 summarizer 实例（模拟不同 worker）
必须复用同一份摘要；只有新增消息超过 refresh_every 才重算。
"""

from __future__ import annotations

from shisi.memory.legacy.conversation_summarizer import ConversationSummarizer


def _rows(start: int = 0, count: int = 90, character_id: str = "c1"):
    return [
        {
            "id": i,
            "role": "user" if i % 2 else "assistant",
            "content": f"message-{i}",
            "character_id": character_id,
            "session_id": "1:web:test",
        }
        for i in range(start, start + count)
    ]


def test_summary_is_shared_across_workers_via_sqlite(tmp_path):
    db = tmp_path / "sqlite.db"
    calls: list[int] = []

    def make_worker():
        s = ConversationSummarizer(None, refresh_every=3, cache_db_path=str(db))
        s._summarize = lambda rows: calls.append(rows[-1]["id"]) or f"summary-{rows[-1]['id']}"
        return s

    worker_a = make_worker()
    first = worker_a.get_chat_context(_rows(), session_id="s", keep_recent=20)[1]
    assert first == "summary-69"
    assert calls == [69]

    # 同一会话轮到另一个 worker：必须直接命中 SQLite 共享缓存，不再打 LLM。
    worker_b = make_worker()
    assert worker_b.get_chat_context(_rows(), session_id="s", keep_recent=20)[1] == first
    assert calls == [69]

    # 新 worker 继续追加 2 条（< refresh_every=3）：仍复用。
    worker_c = make_worker()
    assert worker_c.get_chat_context(_rows(count=92), session_id="s", keep_recent=20)[1] == first
    assert calls == [69]

    # 追加 3 条达到阈值：只重算一次，并写回共享层。
    worker_d = make_worker()
    second = worker_d.get_chat_context(_rows(count=93), session_id="s", keep_recent=20)[1]
    assert second == "summary-72"
    assert calls == [69, 72]

    # 再来一个新 worker：命中新摘要，不重算。
    worker_e = make_worker()
    assert worker_e.get_chat_context(_rows(count=93), session_id="s", keep_recent=20)[1] == second
    assert calls == [69, 72]


def test_summary_cache_is_partitioned_by_session_and_character(tmp_path):
    db = tmp_path / "sqlite.db"
    calls: list[str] = []
    s = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    s._summarize = lambda rows: calls.append(rows[-1]["content"]) or f"sum-{rows[-1]['character_id']}-{rows[-1]['content']}"

    a = s.get_chat_context(_rows(character_id="a"), session_id="s1", keep_recent=20, character_id="a")[1]
    b = s.get_chat_context(_rows(character_id="b"), session_id="s1", keep_recent=20, character_id="b")[1]
    c = s.get_chat_context(_rows(character_id="a"), session_id="s2", keep_recent=20, character_id="a")[1]
    assert a != b
    assert a == c  # 同角色不同会话：内容相同但缓存键不同，允许各自算一次
    assert len(calls) == 3


def test_clear_cache_drops_persistent_rows(tmp_path):
    db = tmp_path / "sqlite.db"
    calls: list[int] = []
    s = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    s._summarize = lambda rows: calls.append(rows[-1]["id"]) or "x"
    s.get_chat_context(_rows(), session_id="s", keep_recent=20)
    s.clear_cache("s")

    other = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    other._summarize = lambda rows: calls.append(rows[-1]["id"]) or "y"
    assert other.get_chat_context(_rows(), session_id="s", keep_recent=20)[1] == "y"
    assert calls == [69, 69]


def test_summary_reuses_when_fixed_size_window_slides(tmp_path):
    """生产历史窗口固定 90 条：新增 2 条就滑出最老 2 条。

    旧指纹覆盖「窗口起点→last_key」，窗口一滑整段变化，每轮都重算
    （生产实测 7/7 轮）。新指纹只取尾部 20 条，滑动不应导致失效。
    """
    db = tmp_path / "sqlite.db"
    calls: list[int] = []
    s = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    s._summarize = lambda rows: calls.append(rows[-1]["id"]) or f"sum-{rows[-1]['id']}"

    first = s.get_chat_context(_rows(start=0, count=90), session_id="s", keep_recent=20)[1]
    assert first == "sum-69"
    # 窗口右移 2 条，长度不变；last_key 仍在窗口内且新增 2 条 < 8。
    assert s.get_chat_context(_rows(start=2, count=90), session_id="s", keep_recent=20)[1] == first
    assert s.get_chat_context(_rows(start=4, count=90), session_id="s", keep_recent=20)[1] == first
    assert calls == [69]


def test_summary_rebuilds_after_window_slides_past_refresh_window(tmp_path):
    db = tmp_path / "sqlite.db"
    calls: list[int] = []
    s = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    s._summarize = lambda rows: calls.append(rows[-1]["id"]) or f"sum-{rows[-1]['id']}"
    first = s.get_chat_context(_rows(start=0, count=90), session_id="s", keep_recent=20)[1]
    assert first == "sum-69"
    # 窗口右移 20 条：last_key 前新增 20 条 >= 8，必须重算。
    second = s.get_chat_context(_rows(start=20, count=90), session_id="s", keep_recent=20)[1]
    assert second == "sum-89"
    assert calls == [69, 89]


def test_empty_session_never_uses_shared_cache(tmp_path):
    """空会话键没有用户隔离边界，必须退回进程内行为。"""
    db = tmp_path / "sqlite.db"
    calls: list[int] = []
    a = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    a._summarize = lambda rows: calls.append(rows[-1]["id"]) or "a"
    assert a.get_chat_context(_rows(), session_id="", keep_recent=20)[1] == "a"
    b = ConversationSummarizer(None, refresh_every=8, cache_db_path=str(db))
    b._summarize = lambda rows: calls.append(rows[-1]["id"]) or "b"
    assert b.get_chat_context(_rows(), session_id="", keep_recent=20)[1] == "b"
    assert calls == [69, 69]


def test_no_db_path_keeps_pure_in_memory_behaviour(tmp_path):
    calls: list[int] = []
    s = ConversationSummarizer(None, refresh_every=8)
    s._summarize = lambda rows: calls.append(rows[-1]["id"]) or "x"
    s.get_chat_context(_rows(), session_id="s", keep_recent=20)
    # 另一个实例没有共享层，必须重算（保持旧行为，测试替身不受影响）。
    other = ConversationSummarizer(None, refresh_every=8)
    other._summarize = lambda rows: calls.append(rows[-1]["id"]) or "y"
    assert other.get_chat_context(_rows(), session_id="s", keep_recent=20)[1] == "y"
    assert calls == [69, 69]


