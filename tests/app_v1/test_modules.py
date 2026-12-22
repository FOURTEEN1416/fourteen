"""能力层契约测试（H6）。

覆盖：
- GET /modules 返回 5 个内置模块，每条 instructions.pattern 可编译；
- phone_control 只出现在 capabilities，不进 items；
- POST /modules/actions/{action_id}/result 写库可查；
- 非法 status 返回 400 + 统一错误信封；
- 未登录访问被拒（APP_AUTH_REQUIRED）。

不连真实 LLM；审计表由 conftest.isolated_stores 落到独立 sqlite。
"""

from __future__ import annotations

import asyncio
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from agent_modules import audit  # noqa: E402
from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX, routes_modules  # noqa: E402
from api.database import init_db  # noqa: E402

EXPECTED_IDS = {"reminder", "open_app", "share", "call", "note"}


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    # 主控挂载前先在测试应用上挂上本路由；正式挂载后重复 include 不冲突。
    app.include_router(routes_modules.router, prefix=API_PREFIX)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


async def _login(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"modules_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"modules_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"modules_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    login = await client.post(
        "/api/auth/login",
        json={"login": email, "password": "Passw0rd!123"},
    )
    assert login.status_code == 200, login.text
    body = login.json()
    token = body["access_token"]
    return {"Authorization": f"Bearer {token}"}, int(body["user"]["id"])


def test_get_modules_returns_four_compilable_patterns() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, _uid = await _login(client)
            resp = await client.get(f"{API_PREFIX}/modules", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()

            items = body["items"]
            assert {item["id"] for item in items} >= EXPECTED_IDS
            # 旧 5 条必须有完整字段；v2 插件（config/plugins）可追加但不影响旧契约
            old_items = [item for item in items if item["id"] in EXPECTED_IDS]
            assert len(old_items) == len(EXPECTED_IDS)

            for item in items:
                assert item["name"].strip()
                assert item["description"].strip()
                assert isinstance(item["permissions"], list)
                for ins in item["instructions"]:
                    # pattern 必须是能编译的正则
                    re.compile(ins["pattern"])
                    assert ins["description"].strip()

            # phone_control 只在 capabilities，不进 items
            capability_ids = {cap["id"] for cap in body["capabilities"]}
            assert "phone_control" in capability_ids
            assert "phone_control" not in {item["id"] for item in items}
            phone = next(cap for cap in body["capabilities"] if cap["id"] == "phone_control")
            assert phone["status"] == "planned"

    asyncio.run(_run())


def test_post_result_writes_audit_record_queryable() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            action_id = f"act_{uuid.uuid4().hex[:12]}"
            resp = await client.post(
                f"{API_PREFIX}/modules/actions/{action_id}/result",
                headers=headers,
                json={
                    "status": "ok",
                    "detail": "提醒已送达",
                    "module_id": "reminder",
                    "character_id": "default",
                },
            )
            assert resp.status_code == 200, resp.text
            assert resp.json() == {"ok": True}

            record = audit.get_action(action_id, user_id=uid)
            assert record is not None
            assert record["status"] == "ok"
            assert record["detail"] == "提醒已送达"
            assert record["module_id"] == "reminder"
            assert record["character_id"] == "default"
            assert record["created_at"] > 0

    asyncio.run(_run())


def test_post_result_rejects_invalid_status_with_envelope() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            action_id = f"act_{uuid.uuid4().hex[:12]}"
            resp = await client.post(
                f"{API_PREFIX}/modules/actions/{action_id}/result",
                headers=headers,
                json={"status": "maybe", "detail": ""},
            )
            assert resp.status_code == 400, resp.text
            envelope = resp.json()
            assert set(envelope.keys()) == {
                "detail",
                "error_code",
                "retryable",
                "retry_after_sec",
            }
            assert envelope["error_code"] == "APP_INVALID_INPUT"
            assert envelope["retryable"] is False
            # 非法回执不入库
            assert audit.get_action(action_id, user_id=uid) is None

    asyncio.run(_run())


def test_get_modules_requires_auth() -> None:
    async def _run() -> None:
        async with await _client() as client:
            resp = await client.get(f"{API_PREFIX}/modules")
            assert resp.status_code == 401, resp.text
            envelope = resp.json()
            assert envelope["error_code"] == "APP_AUTH_REQUIRED"

    asyncio.run(_run())
