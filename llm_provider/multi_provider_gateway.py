from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import random
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

from utils.reply_sanitizer import clean_reasoning

from .llm_gateway import LLMGatewayV2, ProviderError
from .openai_compatible_provider import OpenAICompatibleProvider


def _get_sync_loop() -> asyncio.AbstractEventLoop:
    from utils.async_utils import get_shared_loop
    return get_shared_loop()
logger = logging.getLogger("llm_provider.multi_gateway")
try:
    from observability.metrics import record_provider_fallback as _record_fallback
except ImportError:  # pragma: no cover
    def _record_fallback(provider: str, status: str) -> Any:
        return None
def _merge_attachments(
    query: str,
    system_prompt: str,
    history: list | None,
    messages: list | None,
    attachments: list | None,
) -> tuple[list | None, str]:
    if not attachments or messages:
        return messages, query
    built: list = []
    if system_prompt:
        built.append({"role": "system", "content": system_prompt})
    if history:
        built.extend(history)
    parts: list = [{"type": "text", "text": query}] if query else []
    parts.extend(attachments)
    built.append({"role": "user", "content": parts})
    return built, ""
DEFAULT_FALLBACK_CHAIN = ["agnes", "zhipu", "xunfei", "baidu"]
BREAKER_COOLDOWN_MAX_SECONDS = 600.0
_LOCAL_OVERLAY_FIELDS = ("api_key", "api_base", "model")
def _apply_local_overlay(
    file_providers: dict[str, Any], local_providers: dict[str, Any]
) -> None:
    for key, secret_cfg in (local_providers or {}).items():
        if not isinstance(secret_cfg, dict):
            continue
        incoming = {
            "api_key": secret_cfg.get("api_key", ""),
            "api_base": secret_cfg.get("api_base") or secret_cfg.get("base_url", ""),
            "model": secret_cfg.get("model", ""),
        }
        incoming = {field: value for field, value in incoming.items() if value}
        if not incoming:
            continue
        target = file_providers.get(key)
        if not isinstance(target, dict):
            target = {}
            file_providers[key] = target
        for field in _LOCAL_OVERLAY_FIELDS:
            value = incoming.get(field)
            if value and not target.get(field):
                target[field] = value
_ERROR_SENTINELS: tuple[str, ...] = (
    "API 请求失败",
    "网络请求失败",
    "服务暂时不可用",
    "生成回复时出现异常",
    "生成已超时",
    "未配置 API",
    "所有 LLM 提供商均不可用",
)
def _is_error_reply(text: str) -> bool:
    if not text:
        return True
    stripped = text.strip()
    if not (stripped.startswith("（") and stripped.endswith("）")):
        return False
    return any(sentinel in stripped for sentinel in _ERROR_SENTINELS)
_BILLING_ERROR_MARKERS = (
    "insufficient_credits",
    "insufficient credit",
    "insufficient_quota",
    "exceeded your current quota",
    "http 402",
    "status 402",
    "402 payment required",
    "余额不足",
    "欠费",
    "额度不足",
)
def _is_billing_error(error: object) -> bool:
    text = str(error or "").lower()
    return any(marker.lower() in text for marker in _BILLING_ERROR_MARKERS)
DEFAULT_PROVIDER_CONFIG: dict[str, dict[str, Any]] = {
    "zhipu": {
        "name": "智谱AI",
        "model": "glm-4.5-flash",
        "api_base": "https://open.bigmodel.cn/api/paas/v4",
        "auth_mode": "bearer",
        "max_tokens": 2048,
        "temperature": 0.85,
        "extra_payload": {"thinking": {"type": "disabled"}},
        "description": "GLM-4.5-Flash 免费档（thinking=disabled），链上第 2 位降级选项",
    },
    "xunfei": {
        "name": "讯飞星火",
        "model": "spark-lite",
        "api_base": "https://spark-api-open.xf-yun.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 2048,
        "temperature": 0.85,
        "description": "Spark Lite 永久免费，无限 Token，并发 5",
    },
    "baidu": {
        "name": "百度千帆",
        "model": "ernie-speed-128k",
        "api_base": "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat",
        "auth_mode": "oauth",
        "max_tokens": 2048,
        "temperature": 0.85,
        "description": "ERNIE-Speed-128k 每月 50 万 Token 免费，128K 上下文",
    },
    "deepseek": {
        "name": "DeepSeek",
        "model": "deepseek-chat",
        "api_base": "https://api.deepseek.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 4096,
        "temperature": 0.85,
        "description": "DeepSeek-V3（deepseek-chat）高质量模型，需自行申请 API Key",
    },
    "agnes": {
        "name": "Agnes AI",
        "model": "agnes-3.0-flash",
        "api_base": "https://apihub.agnes-ai.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 8192,
        "temperature": 0.85,
        "request_timeout": 20.0,
        "description": "Agnes agnes-3.0-flash（OpenAI 兼容），首选供应商",
    },
}
def _load_providers_config() -> dict[str, Any]:
    from utils.project_paths import project_path
    config_path = project_path("config", "llm_providers.json")
    data: dict[str, Any] = {}
    if config_path.exists():
        try:
            with open(config_path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to load llm_providers.json: %s", e)
            return {}
    local_path = config_path.with_name(config_path.stem + ".local.json")
    if local_path.exists():
        try:
            with open(local_path, encoding="utf-8-sig") as f:
                local = json.load(f)
            _apply_local_overlay(
                data.setdefault("providers", {}), (local or {}).get("providers", {})
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to load %s: %s", local_path, e)
    return data
def _resolve_env_override(provider_key: str, config: dict[str, Any]) -> dict[str, Any]:
    env_map = {
        "zhipu": {"key": "ZHIPU_API_KEY", "base": "ZHIPU_API_BASE", "model": "ZHIPU_MODEL"},
        "xunfei": {"key": "XUNFEI_API_KEY", "base": "XUNFEI_API_BASE", "model": "XUNFEI_MODEL"},
        "baidu": {"key": "BAIDU_API_KEY", "base": "BAIDU_API_BASE", "model": "BAIDU_MODEL",
                  "secret": "BAIDU_API_SECRET"},
        "deepseek": {"key": "DEEPSEEK_API_KEY", "base": "DEEPSEEK_API_BASE", "model": "DEEPSEEK_MODEL"},
        "agnes": {"key": "AGNES_API_KEY", "base": "AGNES_API_BASE", "model": "AGNES_MODEL"},
    }
    mapping = env_map.get(provider_key)
    if not mapping:
        return config
    cfg = config.copy()
    env_key = os.environ.get(mapping["key"], "")
    if env_key:
        cfg["api_key"] = env_key
    env_base = os.environ.get(mapping["base"], "")
    if env_base:
        cfg["api_base"] = env_base
    env_model = os.environ.get(mapping["model"], "")
    if env_model:
        cfg["model"] = env_model
    secret_key = mapping.get("secret", "")
    if secret_key:
        env_secret = os.environ.get(secret_key, "")
        if env_secret:
            cfg["api_secret"] = env_secret
    return cfg
class MultiProviderGateway:
    _BREAKER_THRESHOLD = 2
    _BREAKER_COOLDOWN = 120.0
    _BILLING_COOLDOWN = 3600.0
    _RETRY_AFTER_BUFFER = 5.0
    _BREAKER_JITTER_MAX = 30.0
    def __init__(
        self,
        fallback_chain: list[str] | None = None,
        providers_config: dict[str, dict[str, Any]] | None = None,
        *, inherit_platform: bool = True,
    ):
        file_config = _load_providers_config() if inherit_platform else {}
        self._chain = fallback_chain or file_config.get("fallback_chain", DEFAULT_FALLBACK_CHAIN)
        provider_configs = providers_config or file_config.get("providers", {})
        self._providers: dict[str, Any] = {}
        self._current_index: int = 0
        self._breaker_failures: dict[str, int] = {}
        self._breaker_open_until: dict[str, float] = {}
        for key in self._chain:
            if key == "deepseek":
                ds_cfg = provider_configs.get("deepseek") or DEFAULT_PROVIDER_CONFIG.get("deepseek", {})
                if inherit_platform:
                    ds_cfg = _resolve_env_override("deepseek", ds_cfg)
                if ds_cfg.get("enabled") is False:
                    logger.info("[MultiGateway] deepseek 已停用（enabled=false），跳过")
                    continue
                ds_key = ds_cfg.get("api_key") or (os.environ.get("DEEPSEEK_API_KEY", "") if inherit_platform else "")
                if not ds_key:
                    logger.info("[MultiGateway] deepseek 未配置 API Key，跳过（避免 mock 入链）")
                    continue
                self._providers[key] = LLMGatewayV2(
                    api_key=ds_key,
                    api_base=ds_cfg.get("api_base") or DEFAULT_PROVIDER_CONFIG["deepseek"]["api_base"],
                    model=ds_cfg.get("model") or DEFAULT_PROVIDER_CONFIG["deepseek"]["model"],
                    request_timeout=ds_cfg.get("request_timeout"),
                )
                continue
            cfg = provider_configs.get(key, {})
            if not cfg:
                cfg = DEFAULT_PROVIDER_CONFIG.get(key, {})
            if inherit_platform:
                cfg = _resolve_env_override(key, cfg)
            if cfg.get("enabled") is False:
                logger.info("[MultiGateway] %s 已停用（enabled=false），跳过", key)
                continue
            if not cfg.get("api_key"):
                logger.info("[MultiGateway] %s 未配置 API Key，跳过", key)
                continue
            api_base = cfg.get("api_base") or DEFAULT_PROVIDER_CONFIG.get(key, {}).get(
                "api_base", ""
            )
            if not api_base:
                logger.info("[MultiGateway] %s 未配置 API Base，跳过", key)
                continue
            self._providers[key] = OpenAICompatibleProvider(
                provider_name=key,
                api_key=cfg.get("api_key", ""),
                api_base=api_base,
                model=cfg.get("model", ""),
                auth_mode=cfg.get("auth_mode", "bearer"),
                max_tokens=cfg.get("max_tokens", 2048),
                temperature=cfg.get("temperature", 0.85),
                extra_payload=cfg.get("extra_payload"),
                app_id=cfg.get("app_id", ""),
                api_secret=cfg.get("api_secret", ""),
                request_timeout=cfg.get("request_timeout"),
            )
        logger.info(
            "MultiProviderGateway ready: chain=%s, active_providers=%s",
            list(self._providers.keys()),
            len(self._providers),
        )
        self._response_cache: Any | None = None
    def _get_response_cache(self):
        if self._response_cache is None:
            from cache.llm_cache import get_llm_cache
            self._response_cache = get_llm_cache()
        return self._response_cache
    @property
    def current_provider_key(self) -> str:
        keys = list(self._providers.keys())
        if not keys:
            return ""
        idx = min(self._current_index, len(keys) - 1)
        return keys[idx]
    @property
    def current_provider(self) -> Any:
        key = self.current_provider_key
        return self._providers.get(key)
    @property
    def provider_keys(self) -> list[str]:
        return list(self._providers.keys())
    @property
    def all_providers(self) -> dict[str, Any]:
        return self._providers
    def _breaker_open(self, key: str) -> bool:
        until = self._breaker_open_until.get(key, 0.0)
        if until <= 0:
            return False
        if time.time() >= until:
            self._breaker_open_until.pop(key, None)
            self._breaker_failures.pop(key, None)
            return False
        return True
    def _breaker_cooldown_for(self, key: str) -> float:
        base = float(self._BREAKER_COOLDOWN)
        provider = self._providers.get(key)
        consume = getattr(provider, "consume_retry_after_hint", None)
        if callable(consume):
            hint = consume()
            if hint and hint > 0:
                base = max(base, float(hint) + self._RETRY_AFTER_BUFFER)
        cooldown = base + random.uniform(0.0, self._BREAKER_JITTER_MAX)
        return min(cooldown, BREAKER_COOLDOWN_MAX_SECONDS)
    def _mark_provider_result(self, key: str, ok: bool, *, immediate: bool = False) -> None:
        if ok:
            self._breaker_failures.pop(key, None)
            self._breaker_open_until.pop(key, None)
            return
        n = self._breaker_failures.get(key, 0) + 1
        self._breaker_failures[key] = n
        if n >= 1 and (immediate or n >= self._BREAKER_THRESHOLD):
            cooldown = self._breaker_cooldown_for(key)
            self._breaker_open_until[key] = time.time() + cooldown
            logger.warning(
                "[MultiGateway] provider %s 连续失败 %d 次，熔断 %.1fs（含 Retry-After/抖动）",
                key, n, cooldown,
            )
    def _mark_billing_suspended(self, key: str, error: object) -> None:
        self._breaker_failures[key] = max(
            self._breaker_failures.get(key, 0), self._BREAKER_THRESHOLD
        )
        self._breaker_open_until[key] = time.time() + self._BILLING_COOLDOWN
        logger.error(
            "[MultiGateway] provider %s 欠费/额度不足，暂停 %ss：%s",
            key, int(self._BILLING_COOLDOWN), str(error)[:200],
        )
    def _chain_keys(self, start_key: str = "") -> list[str]:
        keys = list(self._providers.keys())
        if start_key and start_key in keys:
            keys = [start_key] + [k for k in keys if k != start_key]
        available = [k for k in keys if not self._breaker_open(k)]
        return available or keys
    def primary_provider_status(self) -> tuple[str, bool]:
        keys = list(self._providers.keys())
        if not keys:
            return ("", False)
        first = keys[0]
        return (first, not self._breaker_open(first))
    async def chat(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        model: str | None = None,
        attachments: list | None = None,
        allow_fallback: bool = True,
        timeout: float | None = None,
        cacheable: bool = False,
    ) -> str:
        last_error = ""
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )
        cache = self._get_response_cache() if cacheable else None
        cache_messages: list[dict] | None = None
        if cache is not None and cache.enabled and not tools and not attachments:
            if messages is not None:
                cache_messages = list(messages)
            else:
                cache_messages = []
                if system_prompt:
                    cache_messages.append({"role": "system", "content": system_prompt})
                if history:
                    cache_messages.extend(history)
            if query:
                cache_messages.append({"role": "user", "content": query})
            if not cache_messages:
                cache_messages = None
        if cache_messages is not None:
            hit = cache.get(
                cache_messages, model or "auto", temperature, max_tokens
            )
            cached_payload = (hit or {}).get("response") if isinstance(hit, dict) else None
            cached_reply = (
                cached_payload.get("content")
                if isinstance(cached_payload, dict)
                else cached_payload
            )
            if isinstance(cached_reply, str) and cached_reply and not _is_error_reply(cached_reply):
                logger.debug("[MultiGateway] llm cache hit")
                return clean_reasoning(cached_reply)
        keys = self._chain_keys()
        if not allow_fallback:
            keys = keys[:1]
        for key in keys:
            provider = self._providers[key]
            try:
                provider_kwargs: dict[str, Any] = {}
                if timeout is not None and "timeout" in inspect.signature(
                    provider.chat
                ).parameters:
                    provider_kwargs["timeout"] = timeout
                result = await provider.chat(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools, model=model, **provider_kwargs,
                )
                if result and not _is_error_reply(result):
                    result = clean_reasoning(result)
                    _record_fallback(key, "success")
                    self._mark_provider_result(key, True)
                    self._publish_current(key)
                    if cache_messages is not None:
                        cache.set(
                            cache_messages,
                            {"content": result},
                            model or "auto",
                            temperature,
                            max_tokens,
                        )
                    if key != keys[0]:
                        logger.warning(
                            "[MultiGateway] quality_degraded: 本轮由降级供应商 %s 生成"
                            "（链首 %s 不可用），回复质量可能低于角色基线",
                            key, keys[0],
                        )
                    return result
                last_error = result
                _record_fallback(key, "fallback")
                if _is_billing_error(result):
                    self._mark_billing_suspended(key, result)
                else:
                    self._mark_provider_result(key, False, immediate=not allow_fallback)
                logger.warning("[MultiGateway] %s returned: %s", key, result)
            except Exception as e:  # noqa: BLE001
                last_error = str(e)
                _record_fallback(key, "error")
                if _is_billing_error(e):
                    self._mark_billing_suspended(key, e)
                else:
                    self._mark_provider_result(key, False, immediate=not allow_fallback)
                logger.warning("[MultiGateway] %s failed: %s", key, e)
        if not allow_fallback:
            head = keys[0] if keys else "chain-head"
            raise ProviderError(
                f"[MultiGateway] primary_only: provider {head} failed: {last_error}"
            )
        logger.error("[MultiGateway] All providers failed, last_error=%s", last_error)
        return f"（所有 LLM 提供商均不可用，请检查配置。最后错误: {last_error}）"
    def _publish_current(self, key: str) -> None:
        keys = list(self._providers.keys())
        if key in keys:
            self._current_index = keys.index(key)
    def chat_sync(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        model: str | None = None,
        allow_fallback: bool = True,
        timeout: float | None = None,
        cacheable: bool = False,
    ) -> str:
        def _run() -> str:
            return asyncio.run_coroutine_threadsafe(
                self.chat(
                    query=query, system_prompt=system_prompt, history=history,
                    messages=messages, temperature=temperature,
                    max_tokens=max_tokens, tools=tools, model=model,
                    allow_fallback=allow_fallback, timeout=timeout,
                    cacheable=cacheable,
                ),
                _get_sync_loop(),
            ).result()
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return _run()
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_run).result()
    async def chat_stream(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        attachments: list | None = None,
    ) -> AsyncIterator[str]:
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )
        keys = self._chain_keys(self.current_provider_key)
        if not keys:
            yield "（没有可用的 LLM 提供商）"
            return
        last_exc: Exception | None = None
        for key in keys:
            provider = self._providers[key]
            emitted = False
            try:
                async for token in provider.chat_stream(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools,
                ):
                    emitted = True
                    yield token
            except Exception as e:  # noqa: BLE001
                if emitted:
                    raise
                last_exc = e
                self._mark_provider_result(key, False)
                _record_fallback(key, "error")
                logger.warning("[MultiGateway] %s 流式失败，降级下一个: %s", key, e)
                continue
            if emitted:
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return
            self._mark_provider_result(key, False)
            _record_fallback(key, "fallback")
            logger.warning("[MultiGateway] %s 流式空回复，降级下一个", key)
        if last_exc:
            raise RuntimeError(f"所有 LLM 提供商流式均不可用: {last_exc}") from last_exc
    async def chat_with_tools(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        attachments: list | None = None,
    ) -> dict[str, Any]:
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )
        last_error = ""
        for key in self._chain_keys(self.current_provider_key):
            provider = self._providers[key]
            try:
                result = await provider.chat_with_tools(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools,
                )
            except Exception as e:  # noqa: BLE001
                last_error = str(e)
                self._mark_provider_result(key, False)
                _record_fallback(key, "error")
                logger.warning("[MultiGateway] %s 工具调用失败，降级下一个: %s", key, e)
                continue
            if isinstance(result, dict) and result.get("tool_calls"):
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return result
            if isinstance(result, dict) and _is_error_reply(str(result.get("content") or "")):
                last_error = f"{key} 返回错误文案: {str(result.get('content'))[:120]}"
                self._mark_provider_result(key, False)
                _record_fallback(key, "fallback")
                logger.warning("[MultiGateway] %s %s", key, last_error)
                continue
            if isinstance(result, dict):
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return result
            last_error = f"{key} 返回非字典工具结果: {type(result).__name__}"
            self._mark_provider_result(key, False)
            logger.warning("[MultiGateway] %s %s", key, last_error)
        raise ProviderError(f"所有 LLM 提供商工具调用均不可用: {last_error}")
    def switch_provider(self, provider_key: str) -> bool:
        if provider_key in self._providers:
            keys = list(self._providers.keys())
            self._current_index = keys.index(provider_key)
            logger.info("[MultiGateway] Switched to provider: %s", provider_key)
            return True
        logger.warning("[MultiGateway] Provider not found: %s", provider_key)
        return False
    def switch_model(self, model_name: str) -> bool:
        provider = self.current_provider
        if provider and hasattr(provider, "switch_model"):
            return provider.switch_model(model_name)
        return False
    def health_check(self) -> dict[str, Any]:
        providers_status = {}
        for key, provider in self._providers.items():
            try:
                if hasattr(provider, "health_check"):
                    providers_status[key] = provider.health_check()
                else:
                    providers_status[key] = {"configured": True}
            except Exception as e:  # noqa: BLE001
                providers_status[key] = {"configured": True, "error": str(e)}
        return {
            "current_provider": self.current_provider_key,
            "fallback_chain": list(self._providers.keys()),
            "providers": providers_status,
        }
    async def close(self) -> None:
        for provider in self._providers.values():
            if hasattr(provider, "close"):
                with suppress(Exception):
                    await provider.close()
