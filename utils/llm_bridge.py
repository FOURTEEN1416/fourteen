from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from inspect import isasyncgenfunction, iscoroutinefunction, signature
from typing import Any

logger = logging.getLogger("utils.llm_bridge")
request_llm: ContextVar[Any] = ContextVar("request_llm", default=None)
def current_llm(default: Any = None) -> Any:
    selected = request_llm.get()
    return selected if selected is not None else default
def request_scoped_llm(method):
    params = signature(method)
    def bind(self, args, kwargs):
        from llm_provider import select_request_llm
        bound = params.bind(self, *args, **kwargs)
        selected = select_request_llm(
            self.components.get("llm"), bound.arguments.get("user_id"),
            bound.arguments.get("user_llm_config"),
        )
        return selected
    if isasyncgenfunction(method):
        @wraps(method)
        async def stream(self, *args, **kwargs):
            selected = bind(self, args, kwargs)
            gen = method(self, *args, **kwargs)
            try:
                while True:
                    token = request_llm.set(selected)
                    try:
                        event = await anext(gen)
                    except StopAsyncIteration:
                        break
                    finally:
                        request_llm.reset(token)
                    yield event
            finally:
                token = request_llm.set(selected)
                try:
                    await gen.aclose()
                finally:
                    request_llm.reset(token)
        return stream
    @wraps(method)
    async def call(self, *args, **kwargs):
        token = request_llm.set(bind(self, args, kwargs))
        try:
            return await method(self, *args, **kwargs)
        finally:
            request_llm.reset(token)
    return call
def to_sync_callable(
    llm: Any,
    *,
    max_tokens: int = 512,
    temperature: float = 0.3,
    cacheable: bool = False,
) -> Callable[[str], str] | None:
    if llm is None:
        return None
    if hasattr(llm, "chat_sync"):
        try:
            _params = signature(llm.chat_sync).parameters
            _accepts_cacheable = "cacheable" in _params or any(
                p.kind == p.VAR_KEYWORD for p in _params.values()
            )
        except (TypeError, ValueError):
            _accepts_cacheable = False
        def _call_via_gateway(prompt: str) -> str:
            try:
                kwargs: dict[str, Any] = {
                    "query": prompt,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                }
                if _accepts_cacheable:
                    kwargs["cacheable"] = cacheable
                result = current_llm(llm).chat_sync(**kwargs)
                return str(result or "")
            except Exception as e:  # noqa: BLE001
                logger.warning("LLM 同步调用失败（按空结果处理）: %s", e)
                return ""
        return _call_via_gateway
    chat_method = getattr(llm, "chat", None)
    if callable(chat_method) and iscoroutinefunction(chat_method):
        def _call_via_async_bridge(prompt: str) -> str:
            from utils.async_utils import call_coro_blocking
            target = current_llm(llm)
            try:
                result = call_coro_blocking(
                    target.chat(query=prompt, max_tokens=max_tokens, temperature=temperature),
                )
                return str(result or "")
            except Exception as e:  # noqa: BLE001
                logger.warning("LLM 异步桥调用失败（按空结果处理）: %s", e)
                return ""
        return _call_via_async_bridge
    if callable(llm):
        def _call_direct(prompt: str) -> str:
            try:
                return str(llm(prompt) or "")
            except Exception as e:  # noqa: BLE001
                logger.warning("LLM 可调用对象执行失败（按空结果处理）: %s", e)
                return ""
        return _call_direct
    return None
