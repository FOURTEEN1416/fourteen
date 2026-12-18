"""1.8.0 知识库增强 BFF 测试（P1-4）。

覆盖：角色列表 / 来源编辑重建后检索命中新文本 / 抓取任务状态流转与取消 /
chunks 分页 / 检索命中定位字段 / 私网与非 http(s) 拒绝。

不联网：URL 抓取用本地替身；索引落到临时目录，复用真实
`CharacterKnowledgeService` 与 `SourceStore`。
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_knowledge
from api.database import init_db
from shisi.knowledge.character_knowledge_service import CharacterKnowledgeService


async def _client(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[httpx.AsyncClient, CharacterKnowledgeService]:
    await init_db()
    svc = CharacterKnowledgeService(index_dir=str(tmp_path / "knowledge"))
    monkeypatch.setattr(routes_knowledge, "get_knowledge_service", lambda: svc)
    app = create_api_app()
    app.include_router(routes_knowledge.router, prefix=API_PREFIX)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ), svc


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"kn18_{tag}@example.com"
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"kn18_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"kn18_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(body["user"]["id"])


def test_characters_list_shows_indexed_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.get(f"{API_PREFIX}/knowledge/characters", headers=headers)
            assert r.status_code == 200, r.text
            chars = r.json()["characters"]
            assert any(ch["id"] == "default" for ch in chars)
            default = next(ch for ch in chars if ch["id"] == "default")
            assert default["indexed"] is False
            assert default["chunk_count"] == 0

            await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={
                    "character_id": "default",
                    "title": "设定",
                    "content": "她住在临海的星轨学院，周末常去码头看船。",
                },
            )
            r2 = await c.get(f"{API_PREFIX}/knowledge/characters", headers=headers)
            default2 = next(
                ch for ch in r2.json()["characters"] if ch["id"] == "default"
            )
            assert default2["indexed"] is True
            assert default2["chunk_count"] >= 1

    asyncio.run(_run())


def test_edit_source_rebuild_hits_new_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            add = await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={
                    "character_id": "default",
                    "title": "旧设定",
                    "content": "旧版本里她喜欢雪山徒步。",
                },
            )
            source_id = add.json()["source"]["source_id"]

            edit = await c.put(
                f"{API_PREFIX}/knowledge/sources/{source_id}",
                headers=headers,
                json={
                    "character_id": "default",
                    "title": "新设定",
                    "content": "新版本里她改去热带雨林观察雨林鸟类。",
                },
            )
            assert edit.status_code == 200, edit.text
            body = edit.json()
            assert body["source"]["title"] == "新设定"
            assert body["total_chunks"] >= 1

            hit = await c.post(
                f"{API_PREFIX}/knowledge/search",
                headers=headers,
                json={"character_id": "default", "query": "热带雨林", "top_k": 5},
            )
            hits = hit.json()["hits"]
            assert hits, hit.text
            assert "雨林鸟类" in hits[0]["text"]
            assert "雪山徒步" not in hits[0]["text"]

            # 旧正文已不在该源块里
            chunks = await c.get(
                f"{API_PREFIX}/knowledge/sources/{source_id}/chunks",
                headers=headers,
                params={"character_id": "default"},
            )
            joined = " ".join(ch["content"] for ch in chunks.json()["chunks"])
            assert "雪山徒步" not in joined

    asyncio.run(_run())


def test_crawl_task_async_flow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _fake_fetch(url: str) -> tuple[str, str]:
        return "星轨学院官网", "学院靠海，主打帆船训练与天文观测。"

    monkeypatch.setattr(routes_knowledge, "_fetch_page", _fake_fetch)

    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            post = await c.post(
                f"{API_PREFIX}/knowledge/crawl",
                headers=headers,
                json={
                    "character_id": "default",
                    "url": "https://example.com/school",
                    "async": True,
                },
            )
            assert post.status_code == 200, post.text
            task_id = post.json()["task_id"]
            assert post.json()["status"] == "running"

            info: dict[str, Any] | None = None
            for _ in range(100):
                r = await c.get(
                    f"{API_PREFIX}/knowledge/tasks/{task_id}", headers=headers
                )
                info = r.json()
                if info["status"] in ("done", "failed", "canceled"):
                    break
                await asyncio.sleep(0.02)
            assert info is not None and info["status"] == "done", info
            assert info["source_id"].startswith("url:")
            assert info["progress"] == 100

            hit = await c.post(
                f"{API_PREFIX}/knowledge/search",
                headers=headers,
                json={"character_id": "default", "query": "帆船训练"},
            )
            assert hit.json()["hits"], hit.text

    asyncio.run(_run())


def test_crawl_task_cancel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    release = asyncio.Event()

    async def _slow_fetch(url: str) -> tuple[str, str]:
        await release.wait()
        return "被取消的页面", "这段正文不会被索引。"

    monkeypatch.setattr(routes_knowledge, "_fetch_page", _slow_fetch)

    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            post = await c.post(
                f"{API_PREFIX}/knowledge/crawl",
                headers=headers,
                json={
                    "character_id": "default",
                    "url": "https://example.com/slow",
                    "async": True,
                },
            )
            task_id = post.json()["task_id"]

            cancel = await c.post(
                f"{API_PREFIX}/knowledge/tasks/{task_id}/cancel", headers=headers
            )
            assert cancel.status_code == 200, cancel.text
            assert cancel.json()["canceled"] is True

            release.set()
            info: dict[str, Any] | None = None
            for _ in range(100):
                r = await c.get(
                    f"{API_PREFIX}/knowledge/tasks/{task_id}", headers=headers
                )
                info = r.json()
                if info["status"] in ("done", "failed", "canceled"):
                    break
                await asyncio.sleep(0.02)
            assert info is not None and info["status"] == "canceled", info

    asyncio.run(_run())


def test_source_chunks_pagination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            sentences = "她每天清晨去海边看船。" * 200
            add = await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={"character_id": "default", "title": "长文", "content": sentences},
            )
            source_id = add.json()["source"]["source_id"]

            r = await c.get(
                f"{API_PREFIX}/knowledge/sources/{source_id}/chunks",
                headers=headers,
                params={"character_id": "default", "offset": 1, "limit": 2},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["total"] >= 3
            assert len(body["chunks"]) == 2
            assert body["chunks"][0]["chunk_index"] == 1
            assert body["chunks"][1]["chunk_index"] == 2
            assert body["chunks"][0]["offset"] >= 0
            assert body["chunks"][0]["content"]

    asyncio.run(_run())


def test_search_hit_carries_location_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={
                    "character_id": "default",
                    "title": "定位",
                    "content": "星轨天文台建在岬角尽头，夜里可以看清海平线。",
                },
            )
            r = await c.post(
                f"{API_PREFIX}/knowledge/search",
                headers=headers,
                json={"character_id": "default", "query": "天文台"},
            )
            hits = r.json()["hits"]
            assert hits, r.text
            hit = hits[0]
            assert hit["source_id"].startswith("doc:")
            assert isinstance(hit["chunk_index"], int)
            assert isinstance(hit["offset"], int)
            assert hit["snippet"]

    asyncio.run(_run())


def test_crawl_rejects_private_and_non_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            for bad in [
                "http://localhost:8080",
                "http://127.0.0.1:3000",
                "http://192.168.1.10",
                "http://10.0.0.5",
                "ftp://example.com",
            ]:
                r = await c.post(
                    f"{API_PREFIX}/knowledge/crawl",
                    headers=headers,
                    json={"character_id": "default", "url": bad},
                )
                assert r.status_code == 400, (bad, r.text)
                assert r.json()["error_code"] == "APP_INVALID_INPUT"

    asyncio.run(_run())
