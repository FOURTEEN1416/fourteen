"""已有画像时人格检测不得阻塞本轮回复。"""

from __future__ import annotations

import asyncio
import time

import pytest

from persona_extractor.fusion import PersonaExtractor


@pytest.mark.asyncio
async def test_existing_profile_detection_runs_in_background(tmp_path):
    extractor = PersonaExtractor(
        llm_gateway=None,
        db_path=str(tmp_path / "persona.db"),
        detect_frequency=1,
        enable_mental_health=False,
        non_blocking=True,
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_detect(*args, **kwargs):
        started.set()
        await release.wait()

    extractor._detect_and_update = slow_detect  # type: ignore[method-assign]
    extractor.bank.get_persona = lambda user_id: object()  # type: ignore[assignment]
    extractor.bank.is_stable = lambda user_id: True  # type: ignore[assignment]
    extractor._get_enhancement = lambda user_id=None: "prior-profile"  # type: ignore[assignment]

    began = time.perf_counter()
    result = await extractor.process_message("今天有点累", user_id="u1")
    elapsed = time.perf_counter() - began

    assert result == "prior-profile"
    assert elapsed < 0.1
    await asyncio.wait_for(started.wait(), timeout=0.5)
    release.set()
    await asyncio.sleep(0.01)
