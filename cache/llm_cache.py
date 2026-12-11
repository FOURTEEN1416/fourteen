from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar, cast

from .redis_client import RedisClient, get_redis_client

logger = logging.getLogger("cache.llm")
T = TypeVar("T")
class CacheStats:
    def __init__(self):
        self.hits = 0
        self.misses = 0
        self.errors = 0
        self.saved_tokens = 0
        self.saved_cost = 0.0
        self._start_time = time.time()
    @property
    def total_requests(self) -> int:
        return self.hits + self.misses  # type: ignore[no-any-return]
    @property
    def hit_rate(self) -> float:
        total = self.total_requests
        return self.hits / total if total > 0 else 0.0
    @property
    def uptime_seconds(self) -> float:
        return time.time() - self._start_time  # type: ignore[no-any-return]
    def to_dict(self) -> dict:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "errors": self.errors,
            "hit_rate": round(self.hit_rate, 4),
            "total_requests": self.total_requests,
            "saved_tokens": self.saved_tokens,
            "saved_cost": round(self.saved_cost, 4),
            "uptime_seconds": round(self.uptime_seconds, 2),
        }
class LLMCache:
    DEFAULT_TTL = 3600 * 24 * 7
    KEY_PREFIX = "llm:cache:v1"
    STATS_KEY = "llm:cache:stats"
    def __init__(
        self,
        redis_client: RedisClient | None = None,
        ttl: int = DEFAULT_TTL,
        enabled: bool = True,
    ):
        self.redis = redis_client or get_redis_client()
        self.ttl = int(ttl)
        self.enabled = bool(enabled)
        self.backend = "redis" if getattr(self.redis, "enabled", False) else "memory"
        try:
            self._memory_max = max(16, int(os.environ.get("LLM_CACHE_MAX_ENTRIES", "2048") or 2048))
        except ValueError:
            self._memory_max = 2048
        self._memory: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._memory_lock = threading.Lock()
        self.stats = CacheStats()
        self._local_stats: dict[str, Any] = {}
        if not self.enabled:
            logger.info("LLM缓存已禁用")
        else:
            logger.info("LLM缓存已启用，backend=%s，TTL=%s秒", self.backend, ttl)
    def configure(self, *, enabled: bool | None = None, ttl: int | None = None) -> None:
        if enabled is not None:
            self.enabled = bool(enabled)
        if ttl is not None:
            self.ttl = max(1, int(ttl))
        if not self.enabled:
            with self._memory_lock:
                self._memory.clear()
    def _memory_get(self, key: str) -> str | None:
        now = time.time()
        with self._memory_lock:
            item = self._memory.get(key)
            if item is None:
                return None
            expires_at, value = item
            if expires_at <= now:
                self._memory.pop(key, None)
                return None
            self._memory.move_to_end(key)
            return value
    def _memory_set(self, key: str, value: str, expire: int) -> bool:
        with self._memory_lock:
            self._memory[key] = (time.time() + expire, value)
            self._memory.move_to_end(key)
            while len(self._memory) > self._memory_max:
                self._memory.popitem(last=False)
        return True
    def _generate_key(
        self,
        messages: list[dict],
        model: str,
        temperature: float,
        max_tokens: int | None = None,
        **kwargs,
    ) -> str:
        cache_content = {
            "messages": messages,
            "model": model,
            "temperature": round(temperature, 2),
            "max_tokens": max_tokens,
        }
        for key in ["top_p", "presence_penalty", "frequency_penalty"]:
            if key in kwargs:
                cache_content[key] = kwargs[key]
        content_str = json.dumps(cache_content, sort_keys=True, ensure_ascii=False)
        hash_value = hashlib.sha256(content_str.encode()).hexdigest()[:32]
        return f"{self.KEY_PREFIX}:{hash_value}"
    def get(
        self,
        messages: list[dict],
        model: str,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs,
    ) -> dict | None:
        if not self.enabled:
            return None
        key = self._generate_key(messages, model, temperature, max_tokens, **kwargs)
        try:
            cached = (
                self.redis.get(key)
                if self.backend == "redis"
                else self._memory_get(key)
            )
            if cached:
                data = json.loads(cached)
                self.stats.hits += 1
                response_data = data.get("response", {})
                usage_data = response_data.get("usage", {})
                tokens = usage_data.get("total_tokens", 0)
                self.stats.saved_tokens += tokens
                self.stats.saved_cost += tokens * 0.000002
                logger.debug("缓存命中: %s", key[:16])
                return data  # type: ignore[no-any-return]
            self.stats.misses += 1
            logger.debug("缓存未命中: %s", key[:16])
            return None
        except Exception as e:  # noqa: BLE001
            self.stats.errors += 1
            logger.warning("缓存读取失败: %s", e)
            return None
    def set(
        self,
        messages: list[dict],
        response: dict,
        model: str,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        ttl: int | None = None,
        **kwargs,
    ) -> bool:
        if not self.enabled:
            return False
        if response.get("error"):
            return False
        key = self._generate_key(messages, model, temperature, max_tokens, **kwargs)
        try:
            cache_data = {
                "response": response,
                "cached_at": time.time(),
                "model": model,
            }
            expire = ttl or self.ttl
            if self.backend == "redis":
                success = self.redis.set(key, json.dumps(cache_data), expire=expire)
            else:
                success = self._memory_set(key, json.dumps(cache_data), expire)
            if success:
                logger.debug("缓存已设置: %s (TTL=%s)", key[:16], expire)
            return success
        except Exception as e:  # noqa: BLE001
            self.stats.errors += 1
            logger.warning("缓存写入失败: %s", e)
            return False
    def invalidate(
        self,
        pattern: str = "*",
    ) -> int:
        if not self.enabled:
            return 0
        try:
            prefix = f"{self.KEY_PREFIX}:"
            if self.backend == "redis":
                keys = self.redis.keys(f"{prefix}{pattern}")
                for key in keys:
                    self.redis.delete(key)
            else:
                matcher = fnmatch.fnmatchcase
                with self._memory_lock:
                    keys = [
                        key for key in self._memory
                        if matcher(key[len(prefix):] if key.startswith(prefix) else key, pattern)
                    ]
                    for key in keys:
                        self._memory.pop(key, None)
            logger.info("缓存已清理: %s 个键", len(keys))
            return len(keys)
        except Exception as e:  # noqa: BLE001
            logger.error("缓存清理失败: %s", e)
            return 0
    def get_stats(self) -> dict:
        stats = self.stats.to_dict()
        stats["backend"] = self.backend
        if self.enabled:
            try:
                if self.backend == "redis":
                    stats["cached_keys"] = len(self.redis.keys(f"{self.KEY_PREFIX}:*"))
                else:
                    with self._memory_lock:
                        stats["cached_keys"] = len(self._memory)
            except Exception:  # noqa: BLE001
                stats["cached_keys"] = 0
        else:
            stats["cached_keys"] = 0
        return stats
    def health_check(self) -> dict:
        redis_health = self.redis.health_check()
        return {
            "enabled": self.enabled,
            "backend": self.backend,
            "redis": redis_health,
            "ttl": self.ttl,
            "stats": self.get_stats(),
        }
_INSTANCE: LLMCache | None = None
_INSTANCE_LOCK = threading.Lock()
def _read_cache_settings() -> tuple[bool, int]:
    enabled, ttl = True, LLMCache.DEFAULT_TTL
    try:
        from observability.config_manager import ConfigManager
        raw = ConfigManager("config").get_config_dict(resolve_env=True)
        cache_cfg = ((raw.get("llm") or {}).get("cache") or {})
        enabled = cache_cfg.get("enabled", True) is not False
        ttl = int(cache_cfg.get("ttl", LLMCache.DEFAULT_TTL) or LLMCache.DEFAULT_TTL)
    except Exception as e:  # noqa: BLE001
        logger.debug("读取 llm.cache 配置失败，使用默认值: %s", e)
    if os.environ.get("LLM_CACHE_ENABLED", "").strip().lower() in {"0", "false", "no", "off"}:
        enabled = False
    with contextlib.suppress(ValueError):
        ttl = int(os.environ.get("LLM_CACHE_TTL", str(ttl)) or ttl)
    return enabled, max(1, ttl)
def get_llm_cache() -> LLMCache:
    global _INSTANCE
    if _INSTANCE is None:
        with _INSTANCE_LOCK:
            if _INSTANCE is None:
                enabled, ttl = _read_cache_settings()
                _INSTANCE = LLMCache(ttl=ttl, enabled=enabled)
    return _INSTANCE
def refresh_llm_cache(*, enabled: bool | None = None, ttl: int | None = None) -> LLMCache:
    cache = get_llm_cache()
    cache.configure(enabled=enabled, ttl=ttl)
    return cache
def cached_chat(
    cache: LLMCache | None = None,
    ttl: int | None = None,
    key_func: Callable[..., str] | None = None,
):
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        _cache = cache or LLMCache()
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            if not _cache.enabled:
                return await func(*args, **kwargs)
            messages = kwargs.get("messages") or (args[0] if args else [])
            model = kwargs.get("model") or (args[1] if len(args) > 1 else "unknown")
            temperature = kwargs.get("temperature", 0.7)
            max_tokens = kwargs.get("max_tokens")
            cached = _cache.get(messages, model, temperature, max_tokens, **kwargs)
            if cached:
                return cached.get("response")
            response = await func(*args, **kwargs)
            _cache.set(messages, response, model, temperature, max_tokens, ttl=ttl, **kwargs)
            return response
        @wraps(func)
        def sync_wrapper(*args, **kwargs):
            if not _cache.enabled:
                return func(*args, **kwargs)
            messages = kwargs.get("messages") or (args[0] if args else [])
            model = kwargs.get("model") or (args[1] if len(args) > 1 else "unknown")
            temperature = kwargs.get("temperature", 0.7)
            max_tokens = kwargs.get("max_tokens")
            cached = _cache.get(messages, model, temperature, max_tokens, **kwargs)
            if cached:
                return cached.get("response")
            response = func(*args, **kwargs)
            _cache.set(messages, response, model, temperature, max_tokens, ttl=ttl, **kwargs)
            return response
        import asyncio
        if asyncio.iscoroutinefunction(func):
            return cast("Callable[..., T]", async_wrapper)
        return cast("Callable[..., T]", sync_wrapper)
    return decorator
