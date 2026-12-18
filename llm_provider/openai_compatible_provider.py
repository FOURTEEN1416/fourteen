from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import time
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from utils.reply_sanitizer import ReasoningFilter, clean_reasoning

from .llm_gateway import ModelRegistry, ProviderError

try:
    from observability.metrics import record_chat_duration, record_error, record_token_usage
    HAS_METRICS = True
except ImportError:
    HAS_METRICS = False
logger = logging.getLogger("llm_provider.openai_compatible")
_OAUTH_RETRY_COOLDOWN = 300.0
def _mask_proxy(proxy: str | None) -> str:
    if not proxy:
        return "direct"
    if "@" in proxy:
        head, tail = proxy.rsplit("@", 1)
        scheme = head.split("//", 1)[0] if "//" in head else ""
        return f"{scheme}//***@{tail}"
    return proxy
_RETRY_AFTER_HINT_TTL = 300.0
RETRY_AFTER_HINT_MAX_SECONDS = 300.0
def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        pass
    else:
        if not math.isfinite(seconds):
            return None
        return min(max(0.0, seconds), RETRY_AFTER_HINT_MAX_SECONDS)
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if parsed is None:  # pragma: no cover —— 解析失败时 parsedate_to_datetime 抛异常
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    delta = (parsed - datetime.now(timezone.utc)).total_seconds()
    return min(max(0.0, delta), RETRY_AFTER_HINT_MAX_SECONDS)
PROVIDER_CALL_LOG_MARK = "[provider_call]"
class OpenAICompatibleProvider:
    def __init__(
        self,
        provider_name: str = "custom",
        api_key: str = "",
        api_base: str = "",
        model: str = "",
        auth_mode: str = "bearer",
        models_config: list[dict] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.85,
        stream_enabled: bool = False,
        extra_payload: dict[str, Any] | None = None,
        request_timeout: float | None = None,
        proxy: str | None = None,
        connect_timeout: float | None = None,
        **kwargs: Any,
    ):
        self.provider_name = provider_name
        self.api_key = api_key
        self.api_base = api_base.rstrip("/")
        self.model = model
        self.auth_mode = auth_mode
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.stream_enabled = bool(stream_enabled)
        self.extra_payload = extra_payload or {}
        default_models = [{"name": model, "priority": 1}]
        self.registry = ModelRegistry(models_config or default_models)
        if self.api_base and not self.api_base.endswith("/chat/completions"):
            self._chat_url = f"{self.api_base}/chat/completions"
        else:
            self._chat_url = self.api_base
        self._headers: dict[str, str] = {"Content-Type": "application/json"}
        if auth_mode == "bearer" and api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"
        elif auth_mode == "oauth":
            self._headers["Authorization"] = f"Bearer {api_key}"
            self._app_id = kwargs.get("app_id", "")
            self._api_secret = kwargs.get("api_secret", "")
        self._oauth_token: str = ""
        self._oauth_expires_at: float = 0.0
        self._oauth_warned_no_secret: bool = False
        self._retry_after_hint_seconds: float | None = None
        self._retry_after_hint_at: float = 0.0
        self._pool_limits = httpx.Limits(max_keepalive_connections=10, max_connections=50)
        self._clients: dict[int, tuple[Any, httpx.AsyncClient]] = {}
        self._sync_client: httpx.Client | None = None
        env_proxy = os.environ.get(f"{provider_name.upper()}_PROXY", "") if provider_name else ""
        self._proxy = str(proxy or env_proxy or os.environ.get("LLM_PROXY", "")).strip() or None
        _ct_raw = connect_timeout if connect_timeout is not None else os.environ.get("LLM_CONNECT_TIMEOUT")
        try:
            _ct = float(_ct_raw) if _ct_raw not in (None, "") else 3.0
        except (TypeError, ValueError):
            _ct = 3.0
        self._connect_timeout = max(0.5, min(_ct, 30.0))
        self._request_timeout = httpx.Timeout(
            float(request_timeout) if request_timeout else 25.0,
            connect=self._connect_timeout,
        )
        logger.info(
            "OpenAICompatibleProvider [%s]: api_base=%s, model=%s, auth=%s, proxy=%s, connect=%ss",
            provider_name, self.api_base, self.model, auth_mode,
            _mask_proxy(self._proxy), self._connect_timeout,
        )
    def _log_call_outcome(
        self,
        *,
        model_name: str,
        stream: bool,
        ok: bool,
        elapsed_s: float,
        empty: bool = False,
        error: str = "",
        ttft_s: float | None = None,
        partial: bool = False,
    ) -> None:
        parts = [
            PROVIDER_CALL_LOG_MARK,
            f"provider={self.provider_name}",
            f"model={model_name}",
            f"stream={stream}",
            f"ok={ok}",
            f"elapsed_ms={int(max(0.0, float(elapsed_s)) * 1000)}",
        ]
        if ttft_s is not None:
            parts.append(f"ttft_ms={int(max(0.0, float(ttft_s)) * 1000)}")
        parts.append(f"empty={bool(empty)}")
        if not ok:
            parts.append(f"error={error or 'Unknown'}")
        if partial:
            parts.append("partial=True")
        logger.info(" ".join(parts))
    @property
    def _async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
        entry = self._clients.get(loop_id)
        if entry is not None:
            owner, client = entry
            if owner is loop and not owner.is_closed():
                return client
            del self._clients[loop_id]
        client = httpx.AsyncClient(
            timeout=self._request_timeout,
            limits=self._pool_limits,
            headers=self._headers,
            proxy=self._proxy,
        )
        self._clients[loop_id] = (loop, client)
        return client
    def _refresh_client_headers(self) -> None:
        for loop, client in list(self._clients.values()):
            try:
                if not loop.is_closed():
                    client.headers.update(self._headers)
            except Exception:  # noqa: BLE001
                pass
        if self._sync_client is not None:
            with contextlib.suppress(Exception):
                self._sync_client.headers.update(self._headers)
    @property
    def _sync(self) -> httpx.Client:
        if self._sync_client is None:
            self._sync_client = httpx.Client(
                timeout=httpx.Timeout(60.0, connect=self._connect_timeout),
                limits=self._pool_limits,
                headers=self._headers,
                proxy=self._proxy,
            )
        return self._sync_client
    async def chat(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list | None = None,
        model: str | None = None,
        attachments: list | None = None,
        timeout: float | None = None,
    ) -> str:
        from typing import cast as _cast

        from .multi_provider_gateway import _merge_attachments
        messages, query = _merge_attachments(query, system_prompt, history, messages, attachments)
        if self.stream_enabled:
            return await self._chat_aggregated(
                query=query, system_prompt=system_prompt, history=history,
                messages=messages, temperature=temperature, max_tokens=max_tokens,
                tools=tools, model=model, timeout=timeout,
            )
        result = await self._chat(
            query=query, system_prompt=system_prompt, history=history,
            messages=messages, temperature=temperature, max_tokens=max_tokens,
            tools=tools, model=model, stream=False, timeout=timeout,
        )
        return _cast(str, result)
    async def _chat_aggregated(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> str:
        model_name = model or self.model
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens or self.max_tokens
        start = time.perf_counter()
        parts: list[str] = []
        entry = self.registry.get_by_name(model_name)
        err: Exception | None = None
        try:
            result = await self._chat(
                query=query, system_prompt=system_prompt, history=history,
                messages=messages, temperature=temperature, max_tokens=max_tokens,
                tools=tools, model=model_name, stream=True, timeout=timeout,
            )
            if isinstance(result, str):
                return result
            async for token in result:
                if token:
                    parts.append(token)
            if not "".join(parts).strip():
                raise RuntimeError(
                    f"[{self.provider_name}/{model_name}] 流式响应无内容（聚合为空）"
                )
        except Exception as e:  # noqa: BLE001
            err = e
        if err is None:
            if HAS_METRICS:
                record_chat_duration(
                    f"{self.provider_name}/{model_name}", time.perf_counter() - start,
                )
            if entry:
                entry.mark_success()
            return clean_reasoning("".join(parts))
        if HAS_METRICS:
            record_error("llm", type(err).__name__)
        if entry:
            entry.mark_failed()
        logger.warning(
            "[%s/%s] 流式聚合失败: %s: %s",
            self.provider_name, model_name, type(err).__name__, err,
        )
        built = self._build_messages(query, system_prompt, history, messages)
        fallback = await self._try_fallback(built, temp, mt, tools)
        if fallback:
            return fallback
        raise RuntimeError("模型请求失败，未生成角色回复") from err
    async def chat_stream(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list | None = None,
    ) -> AsyncIterator[str]:
        result = await self._chat(
            query=query, system_prompt=system_prompt, history=history,
            messages=messages, temperature=temperature, max_tokens=max_tokens,
            tools=tools, stream=True,
        )
        if isinstance(result, str):
            yield result
        else:
            async for token in result:
                yield token
    async def chat_with_tools(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list | None = None,
    ) -> dict[str, Any]:
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens or self.max_tokens
        built = self._build_messages(query, system_prompt, history, messages)
        payload = {
            "model": self.model,
            "messages": built,
            "temperature": temp,
            "max_tokens": mt,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if self.extra_payload:
            payload.update(self.extra_payload)
        await self._refresh_oauth_if_needed()
        try:
            resp = await self._async_client.post(self._chat_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            message = data["choices"][0]["message"]
            return {
                "content": clean_reasoning(message.get("content", "")),
                "tool_calls": message.get("tool_calls"),
            }
        except Exception as e:  # noqa: BLE001
            self._capture_retry_after_hint(e)
            if HAS_METRICS:
                record_error("llm", type(e).__name__)
            raise ProviderError(self._handle_error(e)) from e
    def switch_model(self, model_name: str) -> bool:
        entry = self.registry.get_by_name(model_name)
        if entry:
            self.model = model_name
            logger.info("[%s] Switched to model: %s", self.provider_name, model_name)
            return True
        return False
    def health_check(self) -> dict:
        return {
            "configured": bool(self.api_key),
            "provider": self.provider_name,
            "model": self.model,
            "api_base": self.api_base,
            "available_models": [
                {"name": m.name, "priority": m.priority, "available": m.is_available()}
                for m in self.registry.all_models
            ],
        }
    async def _chat(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list | None = None,
        model: str | None = None,
        stream: bool = False,
        timeout: float | None = None,
    ) -> str | AsyncIterator[str]:
        if not self.api_key:
            return self._mock_reply(query)
        if not self.api_base:
            return "（未配置 API 地址）"
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens or self.max_tokens
        model_name = model or self.model
        built = self._build_messages(query, system_prompt, history, messages)
        payload = {
            "model": model_name,
            "messages": built,
            "temperature": temp,
            "max_tokens": mt,
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
        if self.extra_payload:
            payload.update(self.extra_payload)
        await self._refresh_oauth_if_needed()
        if stream:
            return self._stream_chat(payload, model_name, timeout=timeout)
        start = time.perf_counter()
        resp = None
        empty_content = False
        try:
            post_kwargs: dict[str, Any] = {}
            if timeout:
                post_kwargs["timeout"] = httpx.Timeout(float(timeout), connect=10.0)
            resp = await self._async_client.post(self._chat_url, json=payload, **post_kwargs)
            resp.raise_for_status()
            data = resp.json()
            message = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                empty_content = True
                raise RuntimeError(
                    f"[{self.provider_name}/{model_name}] 空内容响应: "
                    f"choices={len(data.get('choices') or [])} "
                    f"reasoning_only={bool(message.get('reasoning_content'))} "
                    f"message_keys={sorted(message)}"
                )
            usage = data.get("usage", {})
            if HAS_METRICS:
                record_chat_duration(f"{self.provider_name}/{model_name}", time.perf_counter() - start)
                if usage:
                    record_token_usage(f"{self.provider_name}/{model_name}", "prompt", usage.get("prompt_tokens", 0))
                    record_token_usage(f"{self.provider_name}/{model_name}", "completion", usage.get("completion_tokens", 0))
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_success()
            self._log_call_outcome(
                model_name=model_name, stream=False, ok=True,
                elapsed_s=time.perf_counter() - start,
            )
            return clean_reasoning(content)
        except Exception as e:  # noqa: BLE001
            self._capture_retry_after_hint(e)
            if HAS_METRICS:
                record_error("llm", type(e).__name__)
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_failed()
            body_prefix = ""
            try:
                if resp is not None:
                    body_prefix = str(resp.text)[:300]
            except Exception:  # noqa: BLE001
                pass
            self._log_call_outcome(
                model_name=model_name, stream=False, ok=False,
                elapsed_s=time.perf_counter() - start,
                empty=empty_content, error=type(e).__name__,
            )
            logger.warning(
                "[%s/%s] 请求失败: %s: %s | body=%s",
                self.provider_name, model_name, type(e).__name__, e, body_prefix,
            )
            fallback = await self._try_fallback(built, temp, mt, tools)
            if fallback:
                return fallback
            raise RuntimeError("模型请求失败，未生成角色回复") from e
    async def _stream_chat(
        self, payload: dict, model_name: str, timeout: float | None = None,
    ) -> AsyncIterator[str]:
        first_token_time = None
        emitted = False
        start = time.perf_counter()
        flt = ReasoningFilter()
        stream_kwargs: dict[str, Any] = {}
        if timeout:
            stream_kwargs["timeout"] = httpx.Timeout(float(timeout), connect=10.0)
        try:
            async with self._async_client.stream(
                "POST", self._chat_url, json=payload, **stream_kwargs,
            ) as resp:
                resp.raise_for_status()
                async with asyncio.timeout(60):  # type: ignore[attr-defined]
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(chunk, dict) and chunk.get("error"):
                            raise RuntimeError(
                                f"[{self.provider_name}] SSE error 帧: {str(chunk['error'])[:200]}"
                            )
                        try:
                            delta = chunk["choices"][0]["delta"]
                            # reasoning_content / reasoning 是模型内部思考字段，整段丢弃。
                            if "content" in delta and delta["content"]:
                                safe = flt.feed(str(delta["content"]))
                                if safe:
                                    if first_token_time is None:
                                        first_token_time = time.perf_counter()
                                        if first_token_time - start > 3.0:
                                            logger.warning("[%s] Stream first token timeout (>3s)", self.provider_name)
                                    emitted = True
                                    yield safe
                        except (KeyError, IndexError):
                            continue
                tail = flt.finish()
                if tail:
                    emitted = True
                    yield tail
            self._log_call_outcome(
                model_name=model_name, stream=True, ok=True,
                elapsed_s=time.perf_counter() - start,
                ttft_s=(first_token_time - start) if first_token_time else None,
            )
        except asyncio.TimeoutError as e:
            logger.warning("[%s] Stream timeout (60s)", self.provider_name)
            self._log_call_outcome(
                model_name=model_name, stream=True, ok=False,
                elapsed_s=time.perf_counter() - start,
                ttft_s=(first_token_time - start) if first_token_time else None,
                error="TimeoutError", partial=bool(emitted),
            )
            if emitted:
                return
            raise RuntimeError(f"[{self.provider_name}] 流式生成超时") from e
        except Exception as e:  # noqa: BLE001
            self._capture_retry_after_hint(e)
            if HAS_METRICS:
                record_error("llm_stream", type(e).__name__)
            self._log_call_outcome(
                model_name=model_name, stream=True, ok=False,
                elapsed_s=time.perf_counter() - start,
                ttft_s=(first_token_time - start) if first_token_time else None,
                error=type(e).__name__, partial=bool(emitted),
            )
            if emitted:
                logger.warning("[%s] Stream 中断（已部分内容下发，不重放）: %s", self.provider_name, e)
                return
            raise
    async def _try_fallback(
        self, messages: list, temperature: float,
        max_tokens: int, tools: list | None,
    ) -> str | None:
        for entry in self.registry.all_models:
            if entry.name == self.model or not entry.is_available():
                continue
            payload = {
                "model": entry.name,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
            }
            if tools:
                payload["tools"] = tools
            if self.extra_payload:
                payload.update(self.extra_payload)
            try:
                resp = await self._async_client.post(self._chat_url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                message = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise RuntimeError(
                        f"空内容响应: choices={len(data.get('choices') or [])} "
                        f"message_keys={sorted(message)}"
                    )
                entry.mark_success()
                logger.info("[%s] Fallback: %s → %s succeeded", self.provider_name, self.model, entry.name)
                return clean_reasoning(content)
            except Exception as e:  # noqa: BLE001
                entry.mark_failed()
                logger.warning(
                    "[%s] Fallback %s → %s failed: %s: %s",
                    self.provider_name, self.model, entry.name, type(e).__name__, e,
                )
        return None
    def _capture_retry_after_hint(self, e: Exception) -> None:
        resp = getattr(e, "response", None) if isinstance(e, httpx.HTTPStatusError) else None
        if resp is None or getattr(resp, "status_code", None) != 429:
            self._retry_after_hint_seconds = None
            self._retry_after_hint_at = 0.0
            return
        raw = resp.headers.get("retry-after")
        hint = parse_retry_after(raw)
        if hint is None:
            self._retry_after_hint_seconds = None
            self._retry_after_hint_at = 0.0
            return
        self._retry_after_hint_seconds = hint
        self._retry_after_hint_at = time.time()
        logger.warning(
            "[%s] 收到 429 限流，Retry-After=%r（折算 %.1fs），熔断时长将取 max(默认, 提示+缓冲)",
            self.provider_name, raw, hint,
        )
    def consume_retry_after_hint(self) -> float | None:
        hint = self._retry_after_hint_seconds
        at = self._retry_after_hint_at
        self._retry_after_hint_seconds = None
        self._retry_after_hint_at = 0.0
        if hint is None or hint <= 0:
            return None
        if time.time() - at > _RETRY_AFTER_HINT_TTL:
            return None
        return hint
    async def _refresh_oauth_if_needed(self) -> None:
        if self.auth_mode != "oauth":
            return
        now = time.time()
        if now < self._oauth_expires_at - 60:
            return
        if not self._api_secret:
            if not self._oauth_warned_no_secret:
                logger.error(
                    "[%s] OAuth 模式缺少 api_secret，token 永远换不到——"
                    "请在配置中补 BAIDU/对应 provider 的 api_secret 或改用 bearer",
                    self.provider_name,
                )
                self._oauth_warned_no_secret = True
            self._oauth_expires_at = now + _OAUTH_RETRY_COOLDOWN
            return
        try:
            token_url = "https://aip.baidubce.com/oauth/2.0/token"
            params = {
                "grant_type": "client_credentials",
                "client_id": self.api_key,
                "client_secret": self._api_secret,
            }
            resp = await self._async_client.post(token_url, params=params, timeout=10.0)
            resp.raise_for_status()
            data = resp.json()
            self._oauth_token = data.get("access_token", "")
            if not self._oauth_token:
                raise RuntimeError(f"token 响应无 access_token: {str(data)[:200]}")
            expires_in = data.get("expires_in", 2592000)
            self._oauth_expires_at = time.time() + expires_in
            self._headers["Authorization"] = f"Bearer {self._oauth_token}"
            self._refresh_client_headers()
            logger.info("[%s] OAuth token refreshed, expires in %ds", self.provider_name, expires_in)
        except Exception as e:  # noqa: BLE001
            self._oauth_expires_at = now + _OAUTH_RETRY_COOLDOWN
            logger.warning(
                "[%s] OAuth refresh failed（%.0f 分钟冷却后重试）: %s",
                self.provider_name, _OAUTH_RETRY_COOLDOWN / 60, e,
            )
    def _build_messages(
        self, query: str, system_prompt: str,
        history: list | None, messages: list | None,
    ) -> list:
        if messages:
            return messages
        result = []
        if system_prompt:
            result.append({"role": "system", "content": system_prompt})
        if history:
            result.extend(history)
        if query:
            result.append({"role": "user", "content": query})
        return result
    def _handle_error(self, e: Exception) -> str:
        if isinstance(e, httpx.HTTPStatusError):
            logger.error("[%s] API HTTP %d: %s", self.provider_name, e.response.status_code, e.response.text[:200])
            return f"（{self.provider_name} API 请求失败，错误代码 {e.response.status_code}）"
        if isinstance(e, httpx.RequestError):
            logger.error("[%s] API 请求失败: %s", self.provider_name, e)
            return f"（{self.provider_name} 网络请求失败）"
        logger.error("[%s] API 异常: %s", self.provider_name, e)
        return "（当前服务暂时不可用）"
    def _mock_reply(self, query: str) -> str:
        return f"（{self.provider_name} 未配置 API Key，无法生成回复）"
    async def close(self) -> None:
        clients = list(self._clients.values())
        self._clients.clear()
        me = id(asyncio.get_running_loop())
        for loop, client in clients:
            with contextlib.suppress(Exception):
                if id(loop) == me:
                    await client.aclose()
        if self._sync_client is not None:
            self._sync_client.close()
            self._sync_client = None
