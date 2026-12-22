"""官方自有源：读取 ``config/market/official.json``。

URL 可被环境变量 ``MARKET_URL_OFFICIAL`` 覆盖为一个 HTTP 索引；默认离线读本地文件。
本地文件缺失 / 解析失败时返回 ``[]``，不抛 500。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SOURCE_ID = "official"
DEFAULT_URL = "config/market/official.json"
DEFAULT_KIND = "app_link"

_ROOT = Path(__file__).resolve().parents[2]
_OFFICIAL_FILE = _ROOT / "config" / "market" / "official.json"


def _loopback(url: str) -> bool:
    return any(host in url for host in ("127.0.0.1", "localhost", "[::1]"))


def _fetch_remote(url: str) -> list[dict[str, Any]]:
    if not url.startswith("https://") and not _loopback(url):
        return []
    import httpx

    with httpx.Client(timeout=5.0) as client:
        resp = client.get(url)
        resp.raise_for_status()
        data = resp.json()
    return list(data.get("items") or [])


def _local_items() -> list[dict[str, Any]]:
    try:
        data = json.loads(_OFFICIAL_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return list(data.get("items") or [])


def fetch(source_url: str | None = None) -> list[dict[str, Any]]:
    url = (source_url or "").strip()
    if url.startswith("http://") or url.startswith("https://"):
        try:
            return _fetch_remote(url)
        except Exception:  # noqa: BLE001 —— 远端失败回落空列表
            return []
    return _local_items()
