"""2026-12-10 LLM 缓存真正接线批的回归测试。

覆盖三件事（对应生产报障「LLM 缓存没地方设置 / 未接线」）：
1. ``cacheable=True`` 的网关调用第二次命中缓存，不再打供应商；
2. ``cacheable=False``（角色主回复）永不命中，避免复读；
3. 无 Redis 时自动回落进程内 LRU，TTL / 清理 / 统计真实可用。
"""

from __future__ import annotations

import asyncio
import time

import cache.llm_cache as llm_cache_module
from cache.llm_cache import LLMCache, get_llm_cache
from llm_provider.multi_provider_gateway import MultiProviderGateway


class _FakeRedis:
    enabled = True

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value: str, expire: int | None = None) -> bool:
        self.store[key] = value
        return True

    def keys(self, pattern: str) -> list[str]:
        import fnmatch

        return [k for k in self.store if fnmatch.fnmatchcase(k, pattern)]

    def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                deleted += 1
        return deleted

    def health_check(self) -> dict:
        return {"status": "ok", "backend": "fake"}


class _CountingProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, **kwargs) -> str:
        self.calls += 1
        return "缓存摘要结果"


def _gateway_with(provider, cache: LLMCache) -> MultiProviderGateway:
    gw = MultiProviderGateway(inherit_platform=False)
    gw._providers = {"fake": provider}
    gw._chain = ["fake"]
    gw._current_index = 0
    gw._response_cache = cache
    return gw


def test_cacheable_gateway_call_hits_cache_second_time():
    provider = _CountingProvider()
    cache = LLMCache(redis_client=_FakeRedis(), ttl=300, enabled=True)
    gw = _gateway_with(provider, cache)

    first = asyncio.run(gw.chat("总结一下", system_prompt="system", cacheable=True))
    second = asyncio.run(gw.chat("总结一下", system_prompt="system", cacheable=True))

    assert first == second == "缓存摘要结果"
    assert provider.calls == 1
    assert cache.stats.hits >= 1
    assert cache.stats.misses >= 1


def test_character_reply_is_never_cached():
    provider = _CountingProvider()
    cache = LLMCache(redis_client=_FakeRedis(), ttl=300, enabled=True)
    gw = _gateway_with(provider, cache)

    asyncio.run(gw.chat("在吗", cacheable=False))
    asyncio.run(gw.chat("在吗", cacheable=False))

    assert provider.calls == 2
    assert cache.stats.hits == 0


def test_memory_backend_works_without_redis(monkeypatch):
    monkeypatch.setattr(llm_cache_module, "get_redis_client", lambda: _FakeRedis())
    # 用一个 enabled=False 的假 redis 逼出内存后端
    class _DisabledRedis(_FakeRedis):
        enabled = False

    cache = LLMCache(redis_client=_DisabledRedis(), ttl=3600, enabled=True)
    assert cache.backend == "memory"

    messages = [{"role": "user", "content": "hello"}]
    assert cache.get(messages, "m", 0.1, 64) is None
    cache.set(messages, {"content": "world"}, "m", 0.1, 64)

    hit = cache.get(messages, "m", 0.1, 64)
    assert hit is not None and hit["response"]["content"] == "world"
    assert cache.get_stats()["cached_keys"] == 1

    assert cache.invalidate("*") == 1
    assert cache.get(messages, "m", 0.1, 64) is None


def test_memory_backend_ttl_expires():
    class _DisabledRedis(_FakeRedis):
        enabled = False

    cache = LLMCache(redis_client=_DisabledRedis(), ttl=1, enabled=True)
    messages = [{"role": "user", "content": "ttl"}]
    cache.set(messages, {"response": "short"}, "m", 0.1, 64)
    time.sleep(1.1)
    assert cache.get(messages, "m", 0.1, 64) is None


def test_singleton_is_shared_and_refreshable(monkeypatch):
    monkeypatch.setattr(llm_cache_module, "_INSTANCE", None)
    monkeypatch.setattr(llm_cache_module, "_read_cache_settings", lambda: (True, 7200))

    first = get_llm_cache()
    second = get_llm_cache()
    assert first is second
    assert first.ttl == 7200

    from cache.llm_cache import refresh_llm_cache

    refresh_llm_cache(enabled=False, ttl=60)
    assert first.enabled is False
    assert first.ttl == 60
    monkeypatch.setattr(llm_cache_module, "_INSTANCE", None)
