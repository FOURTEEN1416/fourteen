"""出口代理接线（2026-12-10）：agnes 在国内被 SNI 阻断，必须经代理出口。

覆盖点：
1. 代理地址优先级（构造参数 > <PROVIDER>_PROXY > LLM_PROXY）；
2. 日志脱敏（不得回显账号密码）；
3. connect 超时从写死 10s 降到 3s；
4. AsyncClient 真的带上 proxy（否则配置是死配置）。
"""

from __future__ import annotations

import httpx

from llm_provider.openai_compatible_provider import (
    OpenAICompatibleProvider,
    _mask_proxy,
)


def _make(**kwargs) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        provider_name="agnes",
        api_key="sk-test",
        api_base="https://apihub.agnes-ai.com/v1",
        model="agnes-3.0-flash",
        **kwargs,
    )


def test_mask_proxy_hides_credentials():
    assert _mask_proxy(None) == "direct"
    assert _mask_proxy("http://127.0.0.1:7890") == "http://127.0.0.1:7890"
    assert _mask_proxy("http://user:pass@10.0.0.1:8080") == "http://***@10.0.0.1:8080"


def test_connect_timeout_defaults_to_three_seconds():
    p = _make()
    assert p._request_timeout.connect == 3.0
    assert p._proxy is None


def test_connect_timeout_is_configurable():
    p = _make(connect_timeout=1.5)
    assert p._request_timeout.connect == 1.5


def test_proxy_priority_param_over_env(monkeypatch):
    monkeypatch.setenv("AGNES_PROXY", "http://env-proxy:7890")
    p = _make(proxy="http://param-proxy:7890")
    assert p._proxy == "http://param-proxy:7890"


def test_proxy_falls_back_to_provider_env(monkeypatch):
    monkeypatch.setenv("AGNES_PROXY", "socks5://127.0.0.1:1080")
    p = _make()
    assert p._proxy == "socks5://127.0.0.1:1080"


def test_proxy_falls_back_to_global_env(monkeypatch):
    monkeypatch.delenv("AGNES_PROXY", raising=False)
    monkeypatch.setenv("LLM_PROXY", "http://global-proxy:3128")
    p = _make()
    assert p._proxy == "http://global-proxy:3128"


async def test_async_client_receives_proxy(monkeypatch):
    captured: dict = {}
    real_client = httpx.AsyncClient

    def _spy(*args, **kwargs):
        captured.update(kwargs)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _spy)
    p = _make(proxy="http://127.0.0.1:7890")
    client = p._async_client
    try:
        assert captured.get("proxy") == "http://127.0.0.1:7890"
        assert captured["timeout"].connect == 3.0
    finally:
        await client.aclose()


async def test_async_client_without_proxy_passes_none(monkeypatch):
    captured: dict = {}
    real_client = httpx.AsyncClient

    def _spy(*args, **kwargs):
        captured.update(kwargs)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _spy)
    monkeypatch.delenv("AGNES_PROXY", raising=False)
    monkeypatch.delenv("LLM_PROXY", raising=False)
    p = _make()
    client = p._async_client
    try:
        assert captured.get("proxy") is None
    finally:
        await client.aclose()
