from __future__ import annotations

import os
import re

from utils.runtime_env import is_explicit_dev, is_production

__all__ = [
    "is_production",
    "is_explicit_dev",
    "resolve_api_key_enabled",
    "get_database_url",
    "PLACEHOLDER_API_KEY",
    "UNSAFE_API_KEYS",
]
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})
def resolve_api_key_enabled() -> bool:
    raw = os.environ.get("API_KEY_ENABLED", "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    return is_production()
PLACEHOLDER_API_KEY = "CHANGE_ME_TO_STRONG_RANDOM_KEY_32_CHARS_MIN"
UNSAFE_API_KEYS = frozenset({
    "",
    "changeme",
    "change_me",
    "change-me",
    "default",
    "test",
    "api_key",
    "your-api-key",
    "your-api-key-for-frontend",
    PLACEHOLDER_API_KEY,
    "REPLACE_ME_WITH_RANDOM_32_PLUS_CHAR_SECRET",
})
_DRIVER_MAP = {
    "postgresql://": "postgresql+asyncpg://",
    "postgres://": "postgresql+asyncpg://",
    "mysql://": "mysql+aiomysql://",
    "sqlite:///": "sqlite+aiosqlite:///",
}
_SCHEME_RE = re.compile(r"^([a-z]+)://")
def _convert_to_async(url: str) -> str:
    for sync_prefix, async_prefix in _DRIVER_MAP.items():
        if url.startswith(sync_prefix) and not url.startswith(async_prefix):
            return async_prefix + url[len(sync_prefix):]
    m = _SCHEME_RE.match(url)
    if m and "+" in m.group(1):
        return url
    return url
def get_database_url() -> str:
    url = os.environ.get("APP_DATABASE_URL", "").strip()
    if not url:
        url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return "sqlite+aiosqlite:///data/users.db"
    return _convert_to_async(url)
