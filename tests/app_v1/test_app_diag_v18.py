"""1.8.0 设置进阶 BFF 测试（P1-10、P2-6）。

覆盖：
- LLM 配置掩码：响应不回显明文 key，只给 has_key；BYOK 只写本地 overlay；
- 连通测试失败路径如实返回 ok=False，不伪成功；
- 日志脱敏：key / token / 手机号不泄露；
- 反馈落库与回执；
- 版本与健康探活结构；语音供应商状态。

外部 HTTP 调用全部替身；v18 存储与本地 overlay 重定向到 tmp 路径。
"""

from __future__ import annotations

import asyncio
import logging
import uuid

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_diag_v18, store_v18_feedback
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import init_db
from api.routers import llm_providers_routes as lp

SECRET = "sk-test-secret-abcdef123456"


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("AGF_APP_V18_DB", str(tmp_path / "v18.sqlite3"))
    monkeypatch.setattr(
        lp, "_local_secrets_path", lambda: tmp_path / "llm_providers.local.json"
    )


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_diag_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"diag_{tag}@example.com",
            "username": f"diag_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"diag_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(reg.json()["user"]["id"])


def test_llm_settings_masks_key_and_persists_per_user() -> None:
    async def _run() -> None:
        from api.database import User, _async_session

        async with await _client() as c:
            headers, uid = await _register(c)

            get = await c.get(f"{API_PREFIX}/settings/llm", headers=headers)
            assert get.status_code == 200, get.text
            providers = get.json()["providers"]
            assert providers
            for p in providers:
                assert p["api_key"] == ""
                assert "has_key" in p

            put = await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={
                    "provider": "deepseek",
                    "api_key": SECRET,
                    "base_url": "https://api.example.com/v1",
                    "model": "test-model",
                },
            )
            assert put.status_code == 200, put.text
            entry = put.json()["provider"]
            assert entry["has_key"] is True
            assert entry["api_key"] == ""
            assert SECRET not in put.text

            # 落库到当前用户的 llm_config（密钥明文只在库内，不进响应）。
            async with _async_session() as db:
                user = await db.get(User, uid)
                cfg = user.llm_config
            assert cfg["provider"] == "deepseek"
            assert cfg["provider_key"] == "deepseek"
            assert cfg["api_key"] == SECRET
            assert cfg["api_base"] == "https://api.example.com/v1"
            assert cfg["model"] == "test-model"

            get2 = await c.get(f"{API_PREFIX}/settings/llm", headers=headers)
            assert SECRET not in get2.text
            masked = next(p for p in get2.json()["providers"] if p["key"] == "deepseek")
            assert masked["has_key"] is True
            assert masked["api_key"] == ""
            assert masked["api_base"] == "https://api.example.com/v1"

            # 第二个用户看不到别人的密钥 / 自定义地址。
            headers_b, _ = await _register(c)
            get_b = await c.get(f"{API_PREFIX}/settings/llm", headers=headers_b)
            assert SECRET not in get_b.text
            other = next(p for p in get_b.json()["providers"] if p["key"] == "deepseek")
            assert other["has_key"] is False
            assert other["api_base"] != "https://api.example.com/v1"

            # 全局 overlay 文件不得被写入明文密钥。
            overlay = lp._local_secrets_path()
            if overlay.exists():
                assert SECRET not in overlay.read_text(encoding="utf-8")

    asyncio.run(_run())


def test_llm_test_failure_path(monkeypatch) -> None:
    class _FakeResp:
        status_code = 500

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *args) -> bool:
            return False

        async def get(self, url: str, headers=None) -> _FakeResp:
            return _FakeResp()

    monkeypatch.setattr(routes_diag_v18, "_probe_client", lambda timeout: _FakeClient())

    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={"provider": "deepseek", "api_key": SECRET},
            )
            resp = await c.post(
                f"{API_PREFIX}/settings/llm/test",
                headers=headers,
                json={"provider": "deepseek"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["ok"] is False
            assert body["error"]
            assert body["provider"] == "deepseek"

            # 未保存配置的供应商：测试拒绝（4xx），不伪成功。
            resp2 = await c.post(
                f"{API_PREFIX}/settings/llm/test",
                headers=headers,
                json={"provider": "openai"},
            )
            assert 400 <= resp2.status_code < 500

    asyncio.run(_run())


def test_logs_redact_sensitive() -> None:
    async def _run() -> None:
        from observability.logging_setup import ring_buffer

        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=1,
            msg=f"key {SECRET} token=secret123 phone 13800138000",
            args=(),
            exc_info=None,
        )
        ring_buffer.emit(record)

        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/settings/logs?lines=50", headers=headers)
            assert resp.status_code == 200, resp.text
            items = resp.json()["items"]
            assert items
            joined = "\n".join(x["msg"] for x in items)
            assert SECRET not in joined
            assert "secret123" not in joined
            assert "13800138000" not in joined
            assert "sk-****" in joined
            redacted = next(x for x in items if "sk-****" in x["msg"])
            assert redacted["time"] != redacted["msg"]
            assert len(redacted["time"]) == 19 and redacted["time"][4] == "-"

    asyncio.run(_run())


def test_feedback_persisted() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _register(c)
            resp = await c.post(
                f"{API_PREFIX}/support/feedback",
                headers=headers,
                json={"kind": "bug", "content": "反馈内容", "contact": "x@example.com"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["receipt_id"]
            assert body["status"] == "received"

            records = store_v18_feedback.list_feedback(uid)
            assert len(records) == 1
            assert records[0]["content"] == "反馈内容"
            assert records[0]["contact"] == "x@example.com"

    asyncio.run(_run())


def test_version_health_structure() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/version", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["version"]
            assert isinstance(body["server_time"], int)
            assert {"db", "llm", "voice"} <= set(body["health"])
            for key in ("db", "llm", "voice"):
                assert isinstance(body["health"][key], bool)

    asyncio.run(_run())


def test_voice_provider_status_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("api.deps.deps.orch", None)

    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            resp = await c.get(f"{API_PREFIX}/settings/voice-provider", headers=headers)
            assert resp.status_code == 200, resp.text
            voice = resp.json()["voice"]
            assert voice["enabled"] is False
            assert voice["available_engines"] == []

    asyncio.run(_run())
