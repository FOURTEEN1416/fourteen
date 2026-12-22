"""DSH 插件索引适配器（指南 §4.2 / §5.2-4）。

读取 DSH 插件索引 ``plugins[]``：``name / title / description / icon / author /
homepage / repository``，归一为 ``kind=tool``；安装方式 = 经引擎跑
``dsh plugin add <name>``（``install.type=bundle``）。

远端不可达 / 解析失败时回落内嵌 fixture，返回 ``[]`` 之外的样例条目。
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_ID = "dsh"
DEFAULT_URL = "config/market/dsh_index.json"
DEFAULT_KIND = "tool"

_FIXTURE: dict[str, Any] = {
    "plugins": [
        {
            "name": "dsh-sample-notes",
            "title": {"zh": "示例笔记插件"},
            "description": {"zh": "DSH 引擎内的示例笔记工具包（离线 fixture）"},
            "icon": "",
            "author": "dsh community",
            "homepage": "https://example.com/dsh-sample-notes",
            "repository": {
                "url": "https://example.com/dsh-sample-notes",
                "directory": "plugins/notes",
            },
            "version": "0.3.1",
            "license": "MIT",
        },
        {
            "name": "dsh-sample-shell",
            "title": {"zh": "示例终端片段"},
            "description": {"zh": "DSH 引擎终端片段工具（离线 fixture）"},
            "icon": "",
            "author": "dsh community",
            "homepage": "https://example.com/dsh-sample-shell",
            "repository": {"url": "https://example.com/dsh-sample-shell", "directory": "plugins/shell"},
            "version": "0.1.2",
            "license": "MIT",
        },
    ]
}

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _slug(name: str) -> str:
    slug = _SLUG_RE.sub("_", name.strip().lower())
    return slug.strip("_") or "dsh_plugin"


def _normalize(plugin: dict[str, Any]) -> dict[str, Any] | None:
    name = str(plugin.get("name") or "").strip()
    if not name:
        return None
    return {
        "id": _slug(name),
        "kind": "tool",
        "title": plugin.get("title"),
        "summary": plugin.get("description"),
        "icon": str(plugin.get("icon") or ""),
        "author": str(plugin.get("author") or ""),
        "homepage": str(plugin.get("homepage") or ""),
        "repository": plugin.get("repository") or {},
        "version": str(plugin.get("version") or ""),
        "license": str(plugin.get("license") or ""),
        "install": {"type": "bundle", "source": "dsh", "package": name},
        "permissions": [],
        "expose": {"tools": []},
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
    plugins = raw.get("plugins") or []
    out: list[dict[str, Any]] = []
    for plugin in plugins:
        normalized = _normalize(plugin)
        if normalized is not None:
            out.append(normalized)
    return out
