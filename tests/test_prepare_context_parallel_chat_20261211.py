"""2026-12-11 性能批：对话历史/摘要必须与情感分析并行。

旧实现把 ``get_chat_context`` 放在 ``asyncio.gather`` 之后串行执行：
摘要 LLM 一跑就是数秒，这段时间情感/记忆/RAG 已经全部结束，纯等待。
本测试用两个线程事件互相等待来证明两条分支确实同时起跑；若退回串行，
``emotion.analyze`` 等到超时也看不到 ``chat_started``，overlap 断言失败。
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

from orchestrator.optimized_orchestrator import OptimizedOrchestrator


async def test_chat_context_runs_parallel_with_emotion() -> None:
    chat_started = threading.Event()
    emotion_started = threading.Event()
    observed = {"overlap": False}
    seen: dict = {}

    class _Memory:
        structured_memory = None

        def get_recent_context(self, n, session_id="", character_id=""):
            return ""

        def retrieve_context(self, **kw):
            return {}

        def get_chat_context(self, **kw):
            chat_started.set()
            emotion_started.wait(2.0)
            return (
                [
                    {"role": "user", "content": "今天早上的课好早啊"},
                    {"role": "assistant", "content": "是呀，记得吃点东西再出门"},
                ],
                "用户今天有早课。",
            )

    def _analyze(message, recent):
        emotion_started.set()
        chat_started.wait(2.0)
        observed["overlap"] = chat_started.is_set()
        return SimpleNamespace(affinity=0)

    class _Rag:
        def retrieve(self, query, character_id=None):
            return {}

    def _build_system_prompt(**kwargs):
        seen.update(kwargs)
        return "sys"

    orch = OptimizedOrchestrator()
    orch.components = {
        "persona_extractor": None,
        "emotion": SimpleNamespace(analyze=_analyze),
        "memory": _Memory(),
        "rag": _Rag(),
        "persona": SimpleNamespace(build_system_prompt=_build_system_prompt),
        "world_info": None,
        "llm": None,
    }

    out = await orch._prepare_context("在吗", "N:parallel-chat", "test-character")

    assert observed["overlap"] is True, "chat context 与 emotion 未并行起跑"
    assert len(out["chat_history"]) >= 2
    assert seen.get("chat_summary") == "用户今天有早课。"
