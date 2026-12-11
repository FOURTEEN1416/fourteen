from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

request_message_id: ContextVar[str] = ContextVar("request_message_id", default="")
def current_message_id() -> str:
    return str(request_message_id.get() or "")
@contextmanager
def bind_message_id(message_id: str) -> Iterator[str]:
    value = str(message_id or "").strip()
    token = request_message_id.set(value)
    try:
        yield value
    finally:
        request_message_id.reset(token)
