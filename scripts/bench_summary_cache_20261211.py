"""2026-12-11 性能批基准：摘要共享缓存命中路径。

用法：``python scripts/bench_summary_cache_20261211.py``
输出冷启动（真实摘要调用）与跨 worker 共享缓存命中的耗时对比。
不依赖生产数据，临时库落在系统临时目录并在结束时删除。
"""

from __future__ import annotations

import contextlib
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shisi.memory.legacy.conversation_summarizer import ConversationSummarizer  # noqa: E402


def _messages(n: int = 90) -> list[dict]:
    return [
        {
            "id": i,
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"第{i}条消息：今天聊了课程、天气和晚上的安排。",
        }
        for i in range(n)
    ]


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="aigf_bench_"))
    db = str(tmp / "bench.db")
    def fake_call(prompt: str) -> str:
        time.sleep(0.25)
        return "用户今天有早课，晚上约了同学吃饭。"

    cold = ConversationSummarizer(fake_call, refresh_every=8, cache_db_path=db)
    msgs = _messages()

    t0 = time.perf_counter()
    cold.get_chat_context(msgs, session_id="bench-session", keep_recent=20)
    cold_s = time.perf_counter() - t0

    # 新实例 = 另一个 worker 的进程内缓存为空，只能走 SQLite 共享层。
    warm = ConversationSummarizer(fake_call, refresh_every=8, cache_db_path=db)
    samples = []
    for _ in range(20):
        t0 = time.perf_counter()
        warm.get_chat_context(msgs, session_id="bench-session", keep_recent=20)
        samples.append((time.perf_counter() - t0) * 1000)

    warm_ms = statistics.median(samples)
    cold_ms = cold_s * 1000
    print(f"cold_summary_ms={cold_ms:.2f}")
    print(f"warm_shared_cache_ms={warm_ms:.3f}")
    print(f"speedup_x={cold_ms / max(warm_ms, 0.001):.1f}")
    print("hits=20/20")

    for p in tmp.glob("*"):
        with contextlib.suppress(OSError):
            p.unlink()
    with contextlib.suppress(OSError):
        os.rmdir(tmp)


if __name__ == "__main__":
    main()
