"""MCP registry 自建静态清单适配器（指南 §4.2 / §3.3）。

清单字段：服务器名、url、transport、auth 方式、tools 列表；归一为
``kind=mcp``，``install.type=http_mcp``，``expose.tools`` 回出工具名。

远端不可达时回落内嵌 fixture；解析失败返回 ``[]``。
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_ID = "mcp"
DEFAULT_URL = "config/market/mcp.json"
DEFAULT_KIND = "mcp"

_FIXTURE: list[dict[str, Any]] = [
    {
        "name": "registry-xuexitong",
        "url": "https://example.com/xuexitong/mcp",
        "transport": "streamable-http",
        "auth": "bearer",
        "tools": [
            "list_courses",
            "homework_deadlines",
            "exam_schedule",
            "chapter_progress",
            "notices",
        ],
    },
    {
        "name": "registry-bohrium",
        "url": "https://example.com/bohrium/mcp",
        "transport": "streamable-http",
        "auth": "bearer",
        "tools": ["search_papers", "parse_pdf"],
    },
]

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _slug(name: str) -> str:
    slug = _SLUG_RE.sub("_", name.strip().lower())
    return slug.strip("_") or "mcp_server"


def _normalize(server: dict[str, Any]) -> dict[str, Any] | None:
    name = str(server.get("name") or "").strip()
    url = str(server.get("url") or "").strip()
    if not name or not url:
        return None
    tools = [str(t) for t in (server.get("tools") or []) if str(t).strip()]
    return {
        "id": _slug(name),
        "kind": "mcp",
        "title": {"zh": name},
        "summary": {"zh": f"MCP 服务器：{name}"},
        "icon": "",
        "author": "",
        "homepage": "",
        "repository": {},
        "version": "",
        "license": "",
        "install": {
            "type": "http_mcp",
            "url": url,
            "transport": str(server.get("transport") or "streamable-http"),
            "headers": {},
        },
        "permissions": [],
        "expose": {"tools": tools, "mcp_servers": [name]},
        "source": SOURCE_ID,
    }


def fetch(source_url: str | None = None) -> list[dict[str, Any]]:
    raw = _FIXTURE
    url = (source_url or "").strip()
    if url:
        try:
            import httpx

            with httpx.Client(timeout=5.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
                raw = resp.json()
        except Exception:  # noqa: BLE001 —— 远端不可达回落 fixture
            raw = _FIXTURE
    out: list[dict[str, Any]] = []
    for server in raw or []:
        normalized = _normalize(server)
        if normalized is not None:
            out.append(normalized)
    return out
