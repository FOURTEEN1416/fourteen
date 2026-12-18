"""知识库 BFF（1.7.0）：列表 / 粘贴入库 / URL 抓取 / 删除 / 搜索 / 对话检索接线。

不联网：URL 抓取用本地替身返回标题正文；私网 / 非 http(s) 地址在入口拒绝。
索引落到临时目录，复用真实 `CharacterKnowledgeService` 与 `SourceStore`。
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
from shisi.core.models.character_aggregate import CharacterAggregate
from shisi.core.services.prompt_builder import _get_knowledge_context
from shisi.knowledge.character_knowledge_service import CharacterKnowledgeService


async def _client(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> httpx.AsyncClient:
    await init_db()
    svc = CharacterKnowledgeService(index_dir=str(tmp_path / "knowledge"))
    monkeypatch.setattr(routes_knowledge, "get_knowledge_service", lambda: svc)
    # 对话侧 prompt_builder 也读同一个服务 / 索引，保证入库即进检索。
    monkeypatch.setattr(
        "shisi.core.services.prompt_builder.get_knowledge_service", lambda: svc
    )
    app = create_api_app()
    app.include_router(routes_knowledge.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"), svc


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"kn_{tag}@example.com"
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"kn_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"kn_{tag}",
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


def test_empty_knowledge_lists_no_sources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.get(
                f"{API_PREFIX}/knowledge?character_id=default", headers=headers
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["character_id"] == "default"
            assert body["total_chunks"] == 0
            assert body["sources"] == []

    asyncio.run(_run())


def test_document_upsert_list_and_search(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            content = "她最喜欢的星轨学院位于海边，假期常去那里看日落。"
            r = await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={"character_id": "default", "title": "设定", "content": content},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["ok"] is True
            source = body["source"]
            assert source["source_id"].startswith("doc:")
            assert source["count"] >= 1
            assert body["total_chunks"] >= 1

            # 列表能看到来源与块数
            r2 = await c.get(
                f"{API_PREFIX}/knowledge?character_id=default", headers=headers
            )
            sources = r2.json()["sources"]
            assert len(sources) == 1
            assert sources[0]["source_id"] == source["source_id"]
            assert sources[0]["title"] == "设定"
            assert sources[0]["count"] == source["count"]
            assert sources[0]["preview"]

            # 真实检索命中入库内容
            r3 = await c.post(
                f"{API_PREFIX}/knowledge/search",
                headers=headers,
                json={"character_id": "default", "query": "星轨学院", "top_k": 5},
            )
            hits = r3.json()["hits"]
            assert hits, r3.text
            assert "星轨学院" in hits[0]["text"]
            assert hits[0]["source_id"].startswith("doc:")

            # 同一服务 / 索引：对话侧上下文注入命中
            agg = CharacterAggregate(id="default", name="测试")
            ctx = _get_knowledge_context(agg, "星轨学院", True)
            assert "星轨学院" in ctx

    asyncio.run(_run())


def test_crawl_url_stores_real_page_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        async def _fake_fetch(url: str) -> tuple[str, str]:
            return "星轨学院官网", "学院创立于海边，主打天文观测与帆船训练。"

        monkeypatch.setattr(routes_knowledge, "_fetch_page", _fake_fetch)
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/knowledge/crawl",
                headers=headers,
                json={"character_id": "default", "url": "https://example.com/school"},
            )
            assert r.status_code == 200, r.text
            source = r.json()["source"]
            assert source["source_id"].startswith("url:")
            assert source["url"] == "https://example.com/school"
            assert "天文观测" in source["preview"]

            r2 = await c.post(
                f"{API_PREFIX}/knowledge/search",
                headers=headers,
                json={"character_id": "default", "query": "帆船训练"},
            )
            assert r2.json()["hits"], r2.text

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


def test_delete_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={
                    "character_id": "default",
                    "title": "待删",
                    "content": "一段会被删掉的知识内容。",
                },
            )
            source_id = r.json()["source"]["source_id"]

            d = await c.delete(
                f"{API_PREFIX}/knowledge/sources/{source_id}",
                headers=headers,
                params={"character_id": "default"},
            )
            assert d.status_code == 200, d.text
            body = d.json()
            assert body["deleted"] is True
            assert body["total_chunks"] == 0

            r2 = await c.get(
                f"{API_PREFIX}/knowledge?character_id=default", headers=headers
            )
            assert r2.json()["sources"] == []

    asyncio.run(_run())


def test_unknown_character_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.get(
                f"{API_PREFIX}/knowledge?character_id=nobody-character-xyz",
                headers=headers,
            )
            assert r.status_code == 404, r.text
            assert r.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())


def test_empty_document_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    async def _run() -> None:
        client, _svc = await _client(tmp_path, monkeypatch)
        async with client as c:
            headers, _uid = await _register(c)
            r = await c.post(
                f"{API_PREFIX}/knowledge/documents",
                headers=headers,
                json={"character_id": "default", "title": "", "content": ""},
            )
            assert r.status_code == 400, r.text
            assert r.json()["error_code"] == "APP_INVALID_INPUT"

    asyncio.run(_run())
