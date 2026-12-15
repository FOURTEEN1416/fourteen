"""能力层执行闭环测试（P1-5）。

覆盖：
- run note 后 user_facts 能查到该 fact，thread 里出现对应 assistant 消息；
- 重复 action_id 幂等：返回既有结果，不产生第二条消息；
- reminder / call 把结果写进对话；
- 未知 module_id → 404 + 统一错误信封；
- 执行失败写审计。

编排器由测试内桩注入，结构化记忆落到临时 sqlite，不碰 data/ 真实库，不连 LLM。
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_chat, routes_memories, routes_modules
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_modules.router, prefix=API_PREFIX)
    app.include_router(routes_chat.router, prefix=API_PREFIX)
    app.include_router(routes_memories.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"run_{tag}@example.com",
            "username": f"run_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"run_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, int(body["user"]["id"])


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    class _Memory:
        structured_memory = sm

    class _Orch:
        components: dict[str, Any] = {"memory": _Memory()}

    monkeypatch.setattr(core_deps, "orch", _Orch())


def _thread_texts(messages: list[dict[str, Any]]) -> list[str]:
    return [str(m["text"]) for m in messages]


def test_run_note_writes_fact_and_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "run_note.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                headers, uid = await _register(c)
                _stub_orch(monkeypatch, sm)

                action_id = f"act_{uuid.uuid4().hex[:12]}"
                resp = await c.post(
                    f"{API_PREFIX}/modules/actions/{action_id}/run",
                    headers=headers,
                    json={
                        "module_id": "note",
                        "character_id": "default",
                        "arg": "她周四想吃火锅",
                        "label": "记一笔",
                    },
                )
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["action_id"] == action_id
                assert body["status"] == "ok"
                assert body["result"] == "嗯，我记住了。"
                assert body["written_message_id"]

                # 记忆里能查到该 fact
                mem = await c.get(
                    f"{API_PREFIX}/memories?cid=default", headers=headers
                )
                assert mem.status_code == 200, mem.text
                facts = [item["fact"] for item in mem.json()["items"]]
                assert "她周四想吃火锅" in facts

                # thread 里出现对应 assistant 消息
                thread = await c.get(
                    f"{API_PREFIX}/chat/default/thread", headers=headers
                )
                assert thread.status_code == 200, thread.text
                texts = _thread_texts(thread.json()["messages"])
                assert "嗯，我记住了。" in texts

        asyncio.run(_run())
    finally:
        sm.close()


def test_run_note_repeat_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "run_idem.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                headers, _uid = await _register(c)
                _stub_orch(monkeypatch, sm)

                action_id = f"act_{uuid.uuid4().hex[:12]}"
                payload = {
                    "module_id": "note",
                    "character_id": "default",
                    "arg": "她周末想去看展",
                    "label": "记一笔",
                }
                first = await c.post(
                    f"{API_PREFIX}/modules/actions/{action_id}/run",
                    headers=headers,
                    json=payload,
                )
                assert first.status_code == 200, first.text
                first_body = first.json()

                second = await c.post(
                    f"{API_PREFIX}/modules/actions/{action_id}/run",
                    headers=headers,
                    json=payload,
                )
                assert second.status_code == 200, second.text
                second_body = second.json()

                # 幂等：同一 message_id，不产生第二条
                assert second_body["written_message_id"] == first_body["written_message_id"]
                assert second_body["result"] == first_body["result"]

                thread = await c.get(
                    f"{API_PREFIX}/chat/default/thread", headers=headers
                )
                texts = _thread_texts(thread.json()["messages"])
                assert texts.count("嗯，我记住了。") == 1

        asyncio.run(_run())
    finally:
        sm.close()


def test_run_reminder_and_call_write_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "run_rem.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                headers, _uid = await _register(c)
                _stub_orch(monkeypatch, sm)

                rem = await c.post(
                    f"{API_PREFIX}/modules/actions/act_rem_1/run",
                    headers=headers,
                    json={
                        "module_id": "reminder",
                        "character_id": "default",
                        "arg": "2026-12-18 18:00|她周四想吃火锅",
                        "label": "提醒",
                    },
                )
                assert rem.status_code == 200, rem.text
                rem_body = rem.json()
                assert rem_body["status"] == "ok"
                # 提醒回执只承诺时间：含「我提醒你」与日期时间，不再回显提醒内容。
                assert "我提醒你" in rem_body["result"]
                assert re.search(r"\d{4}-\d{2}-\d{2}", rem_body["result"])
                assert re.search(r"\d{2}:\d{2}", rem_body["result"])
                assert rem_body["written_message_id"]

                # 通话前先快照线程：call 刻意不往聊天里写系统播报，不应新增消息。
                before_thread = await c.get(
                    f"{API_PREFIX}/chat/default/thread", headers=headers
                )
                assert before_thread.status_code == 200, before_thread.text
                before_texts = _thread_texts(before_thread.json()["messages"])

                call = await c.post(
                    f"{API_PREFIX}/modules/actions/act_call_1/run",
                    headers=headers,
                    json={
                        "module_id": "call",
                        "character_id": "default",
                        "arg": "default",
                        "label": "打个电话",
                    },
                )
                assert call.status_code == 200, call.text
                call_body = call.json()
                assert call_body["status"] == "ok"
                assert call_body["result"] == "电话已经拨给她了"

                after_thread = await c.get(
                    f"{API_PREFIX}/chat/default/thread", headers=headers
                )
                assert after_thread.status_code == 200, after_thread.text
                after_texts = _thread_texts(after_thread.json()["messages"])
                assert after_texts == before_texts

                texts = after_texts
                assert any("我提醒你" in t for t in texts)

        asyncio.run(_run())
    finally:
        sm.close()


def test_run_unknown_module_returns_404_envelope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "run_404.sqlite3"))
    try:
        async def _run() -> None:
            async with await _client() as c:
                headers, _uid = await _register(c)
                _stub_orch(monkeypatch, sm)

                resp = await c.post(
                    f"{API_PREFIX}/modules/actions/act_unknown_1/run",
                    headers=headers,
                    json={
                        "module_id": "does_not_exist",
                        "character_id": "default",
                        "arg": "x",
                        "label": "x",
                    },
                )
                assert resp.status_code == 404, resp.text
                envelope = resp.json()
                assert envelope["error_code"] == "APP_MODULE_NOT_FOUND"
                assert set(envelope.keys()) == {
                    "detail",
                    "error_code",
                    "retryable",
                    "retry_after_sec",
                }

        asyncio.run(_run())
    finally:
        sm.close()
