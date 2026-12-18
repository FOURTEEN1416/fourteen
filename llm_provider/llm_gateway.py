from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from observability.logging_setup import get_logger
from observability.metrics import record_chat_duration, record_error, record_token_usage
from utils.reply_sanitizer import ReasoningFilter, clean_reasoning

logger = get_logger("llm_gateway")
DEFAULT_API_BASE = "https://api.deepseek.com/v1"
class ProviderError(RuntimeError):
    pass
@dataclass
class ModelEntry:
    name: str
    priority: int
    retry_count: int = 0
    cooldown_until: float = 0.0
    max_retries: int = 1
    cooldown_seconds: float = 10.0
    def is_available(self) -> bool:
        return time.time() >= self.cooldown_until
    def mark_failed(self):
        self.retry_count += 1
        if self.retry_count >= self.max_retries:
            self.cooldown_until = time.time() + self.cooldown_seconds
            self.retry_count = 0
            logger.warning(
                f"Model {self.name} entering cooldown for {self.cooldown_seconds:.0f}s"
            )
    def mark_success(self):
        self.retry_count = 0
class ModelRegistry:
    def __init__(self, models: list[dict[str, Any]] | None = None):
        default_models = [
            {"name": "deepseek-chat", "priority": 1},
            {"name": "deepseek-reasoner", "priority": 2},
        ]
        model_list = models or default_models
        self._models: list[ModelEntry] = [
            ModelEntry(name=m["name"], priority=m["priority"])  # type: ignore[arg-type]
            for m in model_list
        ]
        self._models.sort(key=lambda m: m.priority)
    def get_available(self) -> ModelEntry | None:
        for m in self._models:
            if m.is_available():
                return m
        return None
    def get_by_name(self, name: str) -> ModelEntry | None:
        for m in self._models:
            if m.name == name:
                return m
        return None
    @property
    def all_models(self) -> list[ModelEntry]:
        return self._models
class LLMGatewayV2:
    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        model: str | None = None,
        models_config: list[dict] | None = None,
        request_timeout: float | None = None,
    ):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        self.api_base = (api_base or os.environ.get("DEEPSEEK_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        self.model = model or os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat"
        self.registry = ModelRegistry(models_config)
        self._chat_url = f"{self.api_base}/chat/completions"
        self._headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        self._pool_limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
        self.request_timeout = float(request_timeout or 60.0)
        self._clients: dict[int, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
        if self.api_key:
            logger.info("LLMGatewayV2 ready, primary model=%s", self.model)
        else:
            logger.warning("LLMGatewayV2: no API key, using mock replies")
    @property
    def _async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        entry = self._clients.get(id(loop))
        if entry is not None and entry[0] is loop:
            return entry[1]
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.request_timeout),
            limits=self._pool_limits,
            headers=self._headers,
        )
        self._clients[id(loop)] = (loop, client)
        self._reap_stale_clients(loop)
        return client
    def _reap_stale_clients(self, current: asyncio.AbstractEventLoop) -> None:
        for key, (loop, client) in list(self._clients.items()):
            if loop is current or loop.is_running():
                continue
            try:
                if not loop.is_closed():
                    loop.run_until_complete(client.aclose())
            except Exception as e:  # noqa: BLE001
                logger.debug("回收旧事件循环上的 LLM client 失败: %s", e)
            finally:
                self._clients.pop(key, None)
    async def chat(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 1024,
        tools: list | None = None,
        model: str | None = None,
        attachments: list | None = None,
        timeout: float | None = None,
    ) -> str:
        if not self.api_key:
            return self._mock_reply(query)
        built_messages = self._build_messages(
            query, system_prompt, history, messages, attachments
        )
        model_name = model or self.model
        payload = {
            "model": model_name,
            "messages": built_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        start = time.perf_counter()
        try:
            post_kwargs: dict = {}
            if timeout:
                post_kwargs["timeout"] = httpx.Timeout(float(timeout), connect=10.0)
            resp = await self._async_client.post(self._chat_url, json=payload, **post_kwargs)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            record_chat_duration(model_name, time.perf_counter() - start)
            if usage:
                record_token_usage(model_name, "prompt", usage.get("prompt_tokens", 0))
                record_token_usage(model_name, "completion", usage.get("completion_tokens", 0))
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_success()
            return clean_reasoning(content)  # type: ignore[no-any-return]
        except Exception as e:  # noqa: BLE001
            record_error("llm", type(e).__name__)
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_failed()
            fallback_content = await self._try_fallback_async(built_messages, temperature, max_tokens, tools)
            if fallback_content:
                return fallback_content
            raise RuntimeError("模型请求失败，未生成角色回复") from e
    async def chat_with_tools(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderError(self._mock_reply(query))
        built_messages = self._build_messages(query, system_prompt, history, messages)
        payload = {
            "model": self.model,
            "messages": built_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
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
            record_error("llm", type(e).__name__)
            raise ProviderError(self._handle_error(e)) from e
    def chat_sync(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 1024,
        tools: list | None = None,
        model: str | None = None,
    ) -> str:
        from utils.async_utils import get_shared_loop, run_on_shared_loop
        def _call() -> str:
            return self.chat(
                query=query, system_prompt=system_prompt, history=history,
                messages=messages, temperature=temperature, max_tokens=max_tokens,
                tools=tools, model=model,
            )
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            return run_on_shared_loop(_call())
        if running is get_shared_loop():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, _call()).result()
        return run_on_shared_loop(_call())
    async def chat_stream(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
    ) -> AsyncIterator[str]:
        if not self.api_key:
            yield self._mock_reply(query)
            return
        built_messages = self._build_messages(query, system_prompt, history, messages)
        model_name = self.model
        payload = {
            "model": model_name,
            "messages": built_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
        start = time.perf_counter()
        emitted = False
        flt = ReasoningFilter()
        try:
            async with self._async_client.stream("POST", self._chat_url, json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str.strip() == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0]["delta"]
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                    # reasoning_content / reasoning 内部思考字段整段丢弃。
                    piece = delta.get("content")
                    if piece:
                        safe = flt.feed(str(piece))
                        if safe:
                            if not emitted:
                                emitted = True
                                first = time.perf_counter() - start
                                if first > 3.0:
                                    logger.warning("首 token 延迟 %.1fs（模型 %s）", first, model_name)
                            yield safe
                tail = flt.finish()
                if tail:
                    emitted = True
                    yield tail
        except Exception as e:  # noqa: BLE001
            record_error("llm_stream", type(e).__name__)
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_failed()
            logger.warning(
                "LLM 流式失败（已下发 %s）: %s", "部分内容" if emitted else "零内容", e
            )
            raise
        else:
            entry = self.registry.get_by_name(model_name)
            if entry:
                entry.mark_success()
    def switch_model(self, model_name: str) -> bool:
        entry = self.registry.get_by_name(model_name)
        if entry:
            self.model = model_name
            logger.info("Switched to model: %s", model_name)
            return True
        return False
    def _build_messages(self, query: str, system_prompt: str,
                        history: list | None, messages: list | None,
                        attachments: list | None = None) -> list:
        if messages:
            return messages
        result = []
        if system_prompt:
            result.append({"role": "system", "content": system_prompt})
        if history:
            result.extend(history)
        if query or attachments:
            content: list | str = query or ""
            if attachments:
                parts: list = [{"type": "text", "text": query}] if query else []
                parts.extend(attachments)
                content = parts
            result.append({"role": "user", "content": content})
        return result
    async def _try_fallback_async(self, messages: list, temperature: float,
                      max_tokens: int, tools: list | None) -> str | None:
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
            try:
                resp = await self._async_client.post(self._chat_url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                entry.mark_success()
                logger.info("Fallback to %s succeeded", entry.name)
                return clean_reasoning(content)  # type: ignore[no-any-return]
            except Exception:  # noqa: BLE001
                entry.mark_failed()
        return None
    async def close(self):
        loop = asyncio.get_running_loop()
        entry = self._clients.pop(id(loop), None)
        if entry is not None and entry[0] is loop:
            await entry[1].aclose()
        self._reap_stale_clients(loop)
        if not self._clients:
            logger.info("LLMGatewayV2 connection pool closed")
    def _handle_error(self, e: Exception) -> str:
        if isinstance(e, httpx.HTTPStatusError):
            sanitized = self._sanitize_log(e.response.text[:200])
            logger.error("LLM API HTTP %d: %s", e.response.status_code, sanitized)
            return f"（API 请求失败，错误代码 {e.response.status_code}）"
        if isinstance(e, httpx.RequestError):
            logger.error("LLM API 请求失败: %s", e)
            return "（网络请求失败，请检查网络连接）"
        logger.error("LLM API 异常: %s", e)
        return "（生成回复时出现异常）"
    @staticmethod
    def _sanitize_log(text: str) -> str:
        import re
        text = re.sub(r'(Bearer\s+)sk-\S+', r'\1sk-****', text)
        text = re.sub(r'(?i)(Authorization["\s:]+)\S+', r'\1****', text)
        return text
    def _mock_reply(self, query: str) -> str:
        q = query.lower()
        if "你好" in query or "hi" in q or "hello" in q:
            return "笨蛋，你终于来啦～我等你很久了知道吗"
        if "天气" in query:
            return "今天天气怎么样？我猜你肯定又没看天气预报就出门了吧"
        if "喜欢" in query:
            return "哼，这种问题也要问…当然喜欢啦"
        if "睡" in query:
            return "这么晚还不睡？要我陪你聊会儿？"
        if "吃" in query:
            return "又吃？你上辈子是猪吧…不过我也有点饿了"
        if "工作" in query or "忙" in query:
            return "在忙什么呀？再忙也要记得回我消息"
        return f"{query}？嗯…我在听呢，继续说呀"
    def health_check(self) -> dict:
        return {
            "configured": bool(self.api_key),
            "model": self.model,
            "available_models": [
                {"name": m.name, "priority": m.priority, "available": m.is_available()}
                for m in self.registry.all_models
            ],
        }
