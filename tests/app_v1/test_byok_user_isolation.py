"""用户级 BYOK：隔离、掩码、选路与校验的回归测试。

不联网、不打真实模型；网关选路只在配置规范化与回退 / 拒绝层面断言。
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX  # noqa: E402
from api.byok_providers import (  # noqa: E402
    PRESET_PROVIDERS,
    build_user_config,
    provider_by_key,
)
from api.database import init_db  # noqa: E402
from llm_provider import get_user_llm, select_request_llm  # noqa: E402

SECRET = "sk-test-secret-abcdef123456"


# ── 规范化：provider / model / base_url 映射 ──────────────────


def test_build_user_config_maps_preset_backend_and_defaults() -> None:
    preset = provider_by_key("kimi")
    assert preset is not None
    cfg = build_user_config(preset, api_key=SECRET, base_url=None, model=None, existing=None)
    assert cfg["provider"] == "custom"
    assert cfg["provider_key"] == "kimi"
    assert cfg["api_key"] == SECRET
    assert cfg["api_base"] == preset["default_base_url"]
    assert cfg["model"] == preset["default_model"]


def test_build_user_config_preserves_existing_key_when_blank() -> None:
    preset = provider_by_key("deepseek")
    existing = {"api_key": "old-secret-123456", "api_base": "https://old.example.com/v1", "model": "old-model"}
    cfg = build_user_config(preset, api_key="", base_url="", model="", existing=existing)
    assert cfg["api_key"] == "old-secret-123456"
    assert cfg["api_base"] == "https://old.example.com/v1"
    assert cfg["model"] == "old-model"


def test_preset_directory_keys_unique_and_openai_compatible_present() -> None:
    keys = [p["key"] for p in PRESET_PROVIDERS]
    assert len(keys) == len(set(keys))
    for required in ("deepseek", "zhipu", "openai", "openrouter", "kimi", "qwen", "minimax", "siliconflow"):
        assert required in keys


# ── 选路：无配置回落默认；非法配置拒绝 ─────────────────────────


def test_select_request_llm_falls_back_without_config() -> None:
    default = object()
    assert select_request_llm(default, 42, None) is default
    assert select_request_llm(default, 42, {}) is default


def test_select_request_llm_rejects_config_without_key() -> None:
    with pytest.raises(ValueError):
        get_user_llm(9001, {"provider": "custom", "api_key": "", "api_base": "https://x.test/v1", "model": "m"})


# ── 端点校验：未知供应商 / 短密钥 / 非法 base_url ──────────────


async def _client() -> httpx.AsyncClient:
    await init_db()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_api_app()), base_url="http://test"
    )


async def _register(c: httpx.AsyncClient) -> dict[str, str]:
    from api.consent import CURRENT_AGREEMENT_VERSION

    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"byok_{tag}@example.com",
            "username": f"byok_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"byok_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    return headers


def test_endpoint_rejects_unknown_provider() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _register(c)
            res = await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={"provider": "definitely-not-a-provider", "api_key": SECRET},
            )
            assert 400 <= res.status_code < 500, res.text

    asyncio.run(_run())


def test_endpoint_rejects_short_key_and_bad_base_url() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _register(c)
            short = await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={"provider": "deepseek", "api_key": "short"},
            )
            assert 400 <= short.status_code < 500, short.text

            bad_url = await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={"provider": "deepseek", "api_key": SECRET, "base_url": "ftp://bad"},
            )
            assert 400 <= bad_url.status_code < 500, bad_url.text

    asyncio.run(_run())


def test_endpoint_does_not_echo_secret_in_get_or_put() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers = await _register(c)
            put = await c.put(
                f"{API_PREFIX}/settings/llm",
                headers=headers,
                json={"provider": "kimi", "api_key": SECRET, "model": "moonshot-v1-8k"},
            )
            assert put.status_code == 200, put.text
            assert SECRET not in put.text
            assert put.json()["provider"]["api_key"] == ""
            assert put.json()["provider"]["has_key"] is True

            get = await c.get(f"{API_PREFIX}/settings/llm", headers=headers)
            assert SECRET not in get.text
            entry = next(p for p in get.json()["providers"] if p["key"] == "kimi")
            assert entry["api_key"] == ""
            assert entry["has_key"] is True

    asyncio.run(_run())
