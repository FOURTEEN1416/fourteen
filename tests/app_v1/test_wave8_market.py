"""Wave8 市场聚合契约测试（指南 §4.2 / §9.2）。

覆盖：
- 官方源 + DSH / Operit-Mira / Agent Skills / MCP 五个联邦源聚合为 ``aiy.market/1``；
- q / kind / source 过滤；
- 各 adapter 归一字段（kind / install.type / 来源 / 工具面）；
- 官方条目清单：测试 app_link、学术技能包、3 个角色包、两个 MCP、arXiv 技能；
- 不含图程 / dscript 条目；
- TTL 缓存命中与强制刷新。

离线可跑：联邦源默认回落内嵌 fixture，不连真实 LLM / 远端。
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX, routes_market  # noqa: E402
from api.database import init_db  # noqa: E402
from services.market import aggregate, get_index  # noqa: E402
from services.market_adapters import known_sources  # noqa: E402


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_market.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    email = f"wave8_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave8_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave8_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    login = await client.post(
        "/api/auth/login",
        json={"login": email, "password": "Passw0rd!123"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _item(payload: dict[str, Any], item_id: str) -> dict[str, Any]:
    match = next((i for i in payload["items"] if i["id"] == item_id), None)
    assert match is not None, f"市场缺少条目 {item_id}"
    return match


def test_market_index_aggregates_all_sources() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers = await _login(client)
            resp = await client.get(f"{API_PREFIX}/market/index", headers=headers)
            assert resp.status_code == 200, resp.text
            payload = resp.json()

            assert payload["schema"] == "aiy.market/1"
            source_ids = {s["id"] for s in payload["sources"]}
            assert source_ids == set(known_sources())
            assert payload["items"], "聚合后条目不应为空"

            test_app = _item(payload, "aiy_test_app")
            assert test_app["kind"] == "app_link"
            assert test_app["install"]["type"] == "deep_link"
            assert test_app["install"]["scheme"] == "aiy_test"
            assert test_app["install"]["host"] == "open"
            assert test_app["install"]["package"] == "com.aiy.testapp"
            assert test_app["permissions"] == ["linking"]
            assert len(test_app["expose"]["tools"]) == 3

    asyncio.run(_run())


def test_market_filters_by_q_kind_source() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers = await _login(client)
            base = f"{API_PREFIX}/market/index"

            q_resp = await client.get(base, params={"q": "学术导师"}, headers=headers)
            q_payload = q_resp.json()
            q_ids = {i["id"] for i in q_payload["items"]}
            assert "persona_academic_mentor" in q_ids
            assert "persona_companion" not in q_ids

            kind_resp = await client.get(base, params={"kind": "mcp"}, headers=headers)
            for item in kind_resp.json()["items"]:
                assert item["kind"] == "mcp"

            source_resp = await client.get(base, params={"source": "official"}, headers=headers)
            for item in source_resp.json()["items"]:
                assert item["source"] == "official"

    asyncio.run(_run())


def test_adapters_normalize_expected_fields() -> None:
    from services.market_adapters import agentskills, dsh_index, mcp, operit_mira

    dsh_items = dsh_index.fetch(None)
    assert dsh_items, "DSH fixture 不应为空"
    dsh = dsh_items[0]
    assert dsh["kind"] == "tool"
    assert dsh["install"]["type"] == "bundle"
    assert dsh["install"]["package"]
    assert dsh["source"] == "dsh"

    mira_items = operit_mira.fetch(None)
    mira_skills = [i for i in mira_items if i["kind"] == "skill"]
    mira_tools = [i for i in mira_items if i["kind"] == "tool"]
    assert mira_skills and mira_tools
    assert mira_skills[0]["install"]["type"] == "skill_zip"
    assert mira_tools[0]["install"]["type"] == "bundle"

    skill_items = agentskills.fetch(None)
    assert skill_items and skill_items[0]["kind"] == "skill"
    assert skill_items[0]["install"]["type"] == "skill_zip"

    mcp_items = mcp.fetch(None)
    assert mcp_items and mcp_items[0]["kind"] == "mcp"
    assert mcp_items[0]["install"]["type"] == "http_mcp"
    assert mcp_items[0]["install"]["url"]
    assert mcp_items[0]["expose"]["tools"]


def test_official_entries_present_with_aligned_install() -> None:
    payload = aggregate(force_refresh=True)
    expected = {
        "academic_workflow_pack": ("skill", "builtin"),
        "persona_academic_mentor": ("persona_pack", "persona_card"),
        "persona_study_reminder": ("persona_pack", "persona_card"),
        "persona_companion": ("persona_pack", "persona_card"),
        "xuexitong_mcp": ("mcp", "http_mcp"),
        "bohrium_mcp": ("mcp", "http_mcp"),
        "arxiv_skill": ("skill", "skill_zip"),
    }
    for item_id, (kind, install_type) in expected.items():
        item = _item(payload, item_id)
        assert item["kind"] == kind, item_id
        assert item["install"]["type"] == install_type, item_id


def test_no_dscript_or_drawing_entries() -> None:
    payload = aggregate(force_refresh=True)
    banned = ("dscript", "图程", "制图", "工程制图")
    for item in payload["items"]:
        haystack = " ".join(
            [item["id"], item["title"].get("zh", ""), item["summary"].get("zh", "")]
        ).lower()
        for word in banned:
            assert word.lower() not in haystack, f"条目 {item['id']} 含禁用词 {word}"


def test_cache_hit_and_force_refresh() -> None:
    first = aggregate(force_refresh=True)
    second = aggregate()
    assert second is first, "TTL 内第二次聚合应命中缓存"
    refreshed = aggregate(force_refresh=True)
    assert refreshed["schema"] == "aiy.market/1"
    filtered = get_index(kind="mcp", source="official")
    for item in filtered["items"]:
        assert item["kind"] == "mcp" and item["source"] == "official"
