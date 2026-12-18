"""设置页插件 / 能力开关（1.7.0）契约 + 真实门控测试。

覆盖：
- GET /settings/plugins 列出全部真实接线能力，字段齐全、默认开启；
- PATCH 开关按用户持久化、跨用户隔离；未知 id → 404 信封；
- 关闭模块后 `/modules/actions/{id}/run` 真实拒绝；
- 工具门控：关闭的工具不进工具表、调度侧直接拒绝（plugin_disabled）。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_modules, routes_settings
from api.database import init_db
from orchestrator import tool_gate


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_settings.router, prefix=API_PREFIX)
    app.include_router(routes_modules.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"set_{tag}@example.com"
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"set_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"set_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(reg.json()["user"]["id"])


def test_list_plugins_catalog_complete() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/settings/plugins", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            items = body["items"]
            assert len(items) == 12
            ids = {item["id"] for item in items}
            assert {
                "weather", "search", "calendar", "reminder", "voice",
                "storyline", "proactive",
                "module_call", "module_note", "module_open_app",
                "module_reminder", "module_share",
            } <= ids
            for item in items:
                assert set(item) >= {
                    "id", "name", "description", "icon", "category",
                    "enabled", "configurable", "config",
                }
                assert isinstance(item["enabled"], bool)
                assert item["enabled"] is True
                assert item["configurable"] is False
                assert isinstance(item["config"], dict)
            assert isinstance(body["updated_at"], int)

    asyncio.run(_run())


def test_patch_persists_and_isolated_by_user() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers_a, uid_a = await _register(c)
            headers_b, uid_b = await _register(c)

            resp = await c.patch(
                f"{API_PREFIX}/settings/plugins/weather",
                headers=headers_a,
                json={"enabled": False},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["item"]["enabled"] is False

            # A 读回：关闭生效
            r_a = await c.get(f"{API_PREFIX}/settings/plugins", headers=headers_a)
            a_by_id = {i["id"]: i for i in r_a.json()["items"]}
            assert a_by_id["weather"]["enabled"] is False
            # B 不受影响：默认开启
            r_b = await c.get(f"{API_PREFIX}/settings/plugins", headers=headers_b)
            b_by_id = {i["id"]: i for i in r_b.json()["items"]}
            assert b_by_id["weather"]["enabled"] is True

            # 门控助手：A 的会话拦截 weather，B 的不拦截
            blocked_a = tool_gate.disabled_tool_names(f"{uid_a}:app")
            blocked_b = tool_gate.disabled_tool_names(f"{uid_b}:app")
            assert "weather" in blocked_a
            assert "weather" not in blocked_b

    asyncio.run(_run())


def test_patch_unknown_plugin_returns_404() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.patch(
                f"{API_PREFIX}/settings/plugins/nope_not_real",
                headers=headers,
                json={"enabled": False},
            )
            assert resp.status_code == 404, resp.text
            envelope = resp.json()
            assert envelope["error_code"] == "APP_MODULE_NOT_FOUND"

    asyncio.run(_run())


def test_disabled_module_run_is_rejected() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            await c.patch(
                f"{API_PREFIX}/settings/plugins/module_note",
                headers=headers,
                json={"enabled": False},
            )
            resp = await c.post(
                f"{API_PREFIX}/modules/actions/act_note_1/run",
                headers=headers,
                json={
                    "module_id": "note",
                    "character_id": "default",
                    "action": "note.add",
                    "params": {"text": "测试"},
                },
            )
            assert resp.status_code == 403, resp.text
            assert resp.json()["error_code"] == "APP_MODULE_NOT_FOUND"

            # 审计落库为 failed，未执行服务端动作
            from agent_modules import audit

            record = audit.get_action("act_note_1", user_id=uid)
            assert record is not None
            assert record["status"] == "failed"

    asyncio.run(_run())


def test_dispatch_rejects_disabled_tool() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            await c.patch(
                f"{API_PREFIX}/settings/plugins/weather",
                headers=headers,
                json={"enabled": False},
            )

            from orchestrator.optimized_orchestrator import OptimizedOrchestrator

            orch = OptimizedOrchestrator.__new__(OptimizedOrchestrator)
            orch.components = {}
            result = await orch._dispatch_tool_call(
                {"function": {"name": "weather", "arguments": "{}"}},
                tools=None,
                session_key=f"{uid}:app",
            )
            assert result["success"] is False
            assert result["result"]["error"] == "plugin_disabled"

            # 工具表过滤：被关闭的 weather 不露出
            schemas = [
                {"function": {"name": "weather"}},
                {"function": {"name": "search"}},
            ]
            kept = tool_gate.filter_tool_defs(f"{uid}:app", schemas)
            assert [s["function"]["name"] for s in kept] == ["search"]

    asyncio.run(_run())


def test_search_plugin_blocks_its_tools() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            await c.patch(
                f"{API_PREFIX}/settings/plugins/search",
                headers=headers,
                json={"enabled": False},
            )
            blocked = tool_gate.disabled_tool_names(f"{uid}:app")
            assert {"search", "web_summary", "character_card"} <= blocked

    asyncio.run(_run())
