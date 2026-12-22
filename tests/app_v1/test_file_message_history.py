"""文件产物历史持久化回归（Part C）。

覆盖：
- 本轮 files 落独立 assistant file 历史行，meta 挂 media_id/mime/filename；
- 历史 reload 能读到 ``message_type=file`` 文件卡片；
- 幂等：重复落库不产生重复行；
- 归属隔离：跨用户读不到文件消息与媒体；
- 媒体可按本人下载，非本人 404。

链路：真实路由 + 真实 sqlite；假编排器只挂结构化记忆句柄，不跑 LLM。
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, deps, routes_chat, threads
from api.database import init_db
from shisi.memory.legacy.structured_memory import StructuredMemory


class _Memory:
    def __init__(self, sm: StructuredMemory) -> None:
        self.structured_memory = sm


class _Orch:
    def __init__(self, sm: StructuredMemory) -> None:
        self.components: dict[str, Any] = {"memory": _Memory(sm)}


def _stub_orch(monkeypatch: pytest.MonkeyPatch, sm: StructuredMemory) -> None:
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", _Orch(sm))


def _stub_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deps, "character_card", lambda cid: {"id": cid, "name": "十四"})


async def _client() -> httpx.AsyncClient:
    await init_db()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_api_app()), base_url="http://test"
    )


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    from api.consent import CURRENT_AGREEMENT_VERSION

    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"fh_{tag}@example.com",
            "username": f"fh_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"fh_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    return headers, int(reg.json()["user"]["id"])


def _file_payload(media: dict[str, Any]) -> dict[str, Any]:
    return {
        "media_id": media["media_id"],
        "filename": media["filename"],
        "mime": media["mime"],
        "size": int(media["size"]),
        "kind": "file",
    }


def test_file_history_persists_reloads_and_is_isolated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sm = StructuredMemory(str(tmp_path / "file.sqlite3"))

    async def _run() -> None:
        async with await _client() as c:
            _stub_orch(monkeypatch, sm)
            _stub_cards(monkeypatch)
            headers_a, uid_a = await _register(c)
            headers_b, uid_b = await _register(c)

            session_a = deps.ensure_session(uid_a, "", "default")
            body = b"hello file"
            media = threads.save_media(
                uid_a, "file", "text/plain", body, filename="notes.txt"
            )
            files = [_file_payload(media)]

            # 落库两次，幂等不应产生重复行。
            routes_chat._persist_file_history(uid_a, "default", session_a, files)
            routes_chat._persist_file_history(uid_a, "default", session_a, files)

            with sm.get_connection() as conn:
                rows = conn.execute(
                    "SELECT id FROM chat_history WHERE character_id=? AND channel='app-file'",
                    ("default",),
                ).fetchall()
            assert len(rows) == 1

            # 历史 reload：A 能读到文件卡片。
            thread = await c.get(f"{API_PREFIX}/chat/default/thread", headers=headers_a)
            assert thread.status_code == 200, thread.text
            messages = thread.json()["messages"]
            file_msgs = [m for m in messages if m["message_type"] == "file"]
            assert len(file_msgs) == 1
            fmsg = file_msgs[0]
            assert fmsg["media_id"] == media["media_id"]
            assert fmsg["media_filename"] == "notes.txt"
            assert fmsg["media_mime"] == "text/plain"
            assert fmsg["sender"]["kind"] == "character"

            # 媒体本人可下载，非本人 404。
            ok = await c.get(f"{API_PREFIX}/media/{media['media_id']}", headers=headers_a)
            assert ok.status_code == 200, ok.text
            denied = await c.get(
                f"{API_PREFIX}/media/{media['media_id']}", headers=headers_b
            )
            assert denied.status_code == 404, denied.text
            assert threads.get_media(uid_b, media["media_id"]) is None

            # B 的线程里看不到 A 的文件消息。
            thread_b = await c.get(f"{API_PREFIX}/chat/default/thread", headers=headers_b)
            assert thread_b.status_code == 200, thread_b.text
            assert all(m["message_type"] != "file" for m in thread_b.json()["messages"])

    asyncio.run(_run())
