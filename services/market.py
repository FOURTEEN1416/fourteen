"""市场索引聚合：官方静态源 + 联邦 adapter，归一为 ``aiy.market/1`` 信封。

设计要点（指南 §4.2）：
- 服务端定时 / 按需拉取 + TTL 缓存 + 字段校验；客户端只认 ``/market/index``；
- 远端失败降级：保留上次缓存或空列表，不向上抛 500；
- 各源 URL 可由环境变量覆盖（``MARKET_URL_<SOURCE>``），默认走本地静态 / 内嵌 fixture，
  测试完全离线可跑；
- 支持 ``q / kind / source`` 过滤。
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agent_modules import manifest
from services.market_adapters import get_adapter, known_sources

SCHEMA = "aiy.market/1"
MARKET_ROOT = Path(__file__).resolve().parents[1]
OFFICIAL_FILE = MARKET_ROOT / "config" / "market" / "official.json"

ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")

# kind / install.type 闭集与 agent_modules.manifest 保持一致。
VALID_KINDS = manifest.VALID_KINDS_V2
VALID_INSTALL_TYPES = manifest.VALID_INSTALL_TYPES

_TITLE_LIMIT = 80
_SUMMARY_LIMIT = 200
_DESC_LIMIT = 1000

_CACHE_TTL = float(os.environ.get("MARKET_CACHE_TTL", "300"))
_cache: dict[str, Any] = {"ts": 0.0, "payload": None}

_CN_TZ = timezone(timedelta(hours=8))


def _trim(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _localized(raw: Any, fallback: str) -> dict[str, str]:
    if isinstance(raw, dict):
        zh = _trim(raw.get("zh") or raw.get("en") or fallback, _TITLE_LIMIT)
        return {"zh": zh}
    return {"zh": _trim(raw if raw else fallback, _TITLE_LIMIT)}


def _normalize_install(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"type": "builtin"}
    install = dict(raw)
    if install.get("type") not in VALID_INSTALL_TYPES:
        install["type"] = "builtin"
    return install


def _normalize_expose(raw: Any) -> dict[str, list[str]]:
    expose = raw if isinstance(raw, dict) else {}
    tools = [str(t) for t in (expose.get("tools") or []) if str(t).strip()]
    mcp_servers = [str(t) for t in (expose.get("mcp_servers") or []) if str(t).strip()]
    return {"tools": tools[:64], "mcp_servers": mcp_servers[:16]}


def _normalize_permissions(raw: Any) -> list[str]:
    from agent_modules.manifest import KNOWN_PERMISSIONS

    perms = [str(p) for p in (raw or []) if str(p).strip()]
    return [p for p in perms if p in KNOWN_PERMISSIONS][:8]


def normalize_item(raw: Any, source_id: str) -> dict[str, Any] | None:
    """把各源原始条目归一为市场条目；不合规返回 ``None``。"""
    if not isinstance(raw, dict):
        return None
    item_id = _trim(raw.get("id"), 32)
    if not ID_RE.match(item_id):
        return None

    kind = str(raw.get("kind") or "tool").strip()
    if kind not in VALID_KINDS:
        kind = "tool"

    repository = raw.get("repository") if isinstance(raw.get("repository"), dict) else {}
    homepage = _trim(raw.get("homepage"), 300)
    author = _trim(raw.get("author"), 80)

    summary = _localized(raw.get("summary") or raw.get("description"), "")
    summary["zh"] = summary["zh"][:_SUMMARY_LIMIT]

    item: dict[str, Any] = {
        "id": item_id,
        "kind": kind,
        "title": _localized(raw.get("title"), item_id),
        "summary": summary,
        "icon": _trim(raw.get("icon"), 300),
        "author": author,
        "homepage": homepage,
        "repository": {
            "url": _trim(repository.get("url"), 300),
            "directory": _trim(repository.get("directory"), 128),
        },
        "version": _trim(raw.get("version"), 32),
        "license": _trim(raw.get("license"), 64),
        "source": source_id,
        "install": _normalize_install(raw.get("install")),
        "permissions": _normalize_permissions(raw.get("permissions")),
        "expose": _normalize_expose(raw.get("expose")),
    }
    description = _trim(raw.get("description"), _DESC_LIMIT)
    if description:
        item["description"] = description
    return item


def _source_url(source_id: str) -> str:
    env_key = f"MARKET_URL_{source_id.upper()}"
    return os.environ.get(env_key, "").strip()


def _fetch_source(source_id: str) -> tuple[list[dict[str, Any]], str, str]:
    """拉取单个源；返回 (归一后条目, 实际 URL, 状态 ok/error)。"""
    adapter = get_adapter(source_id)
    url = _source_url(source_id) or getattr(adapter, "DEFAULT_URL", "")
    try:
        raw_items = adapter.fetch(url or None)
        items = [
            normalized
            for raw in (raw_items or [])
            if (normalized := normalize_item(raw, source_id)) is not None
        ]
        return items, url, "ok"
    except Exception:  # noqa: BLE001 —— 联邦源失败不拖垮市场
        return [], url, "error"


def aggregate(force_refresh: bool = False) -> dict[str, Any]:
    """聚合全部源，返回 ``aiy.market/1`` 信封；带 TTL 缓存。"""
    now = time.time()
    if (
        not force_refresh
        and _cache["payload"] is not None
        and now - float(_cache["ts"]) < _CACHE_TTL
    ):
        return _cache["payload"]

    items: list[dict[str, Any]] = []
    sources_meta: list[dict[str, str]] = []
    seen: set[str] = set()

    for source_id in known_sources():
        source_items, url, status = _fetch_source(source_id)
        sources_meta.append(
            {
                "id": source_id,
                "url": url,
                "kind": str(getattr(get_adapter(source_id), "DEFAULT_KIND", "tool")),
                "status": status,
            }
        )
        for item in source_items:
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            items.append(item)

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
        "sources": sources_meta,
        "items": items,
    }
    _cache["ts"] = now
    _cache["payload"] = payload
    return payload


def _match_q(item: dict[str, Any], q: str) -> bool:
    if not q:
        return True
    haystack = " ".join(
        [
            item["id"],
            item["title"].get("zh", ""),
            item["summary"].get("zh", ""),
            item["author"],
            item["kind"],
            item["source"],
        ]
    ).lower()
    return q.lower() in haystack


def get_index(
    q: str = "",
    kind: str = "",
    source: str = "",
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """聚合后按 q / kind / source 过滤。"""
    payload = aggregate(force_refresh=force_refresh)
    kind_norm = kind.strip()
    source_norm = source.strip()
    q_norm = q.strip()
    items = [
        item
        for item in payload["items"]
        if _match_q(item, q_norm)
        and (not kind_norm or item["kind"] == kind_norm)
        and (not source_norm or item["source"] == source_norm)
    ]
    return {**payload, "items": items}
