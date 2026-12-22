"""Agent Skills 源适配器（指南 §4.2 / §3.2）。

仓库 / 包条目：``SKILL.md`` frontmatter 的 ``name / description``（可选 scripts），
归一为 ``kind=skill``，``install.type=skill_zip``，入口为技能名。

远端不可达时回落内嵌 fixture；解析失败返回 ``[]``。
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_ID = "agentskills"
DEFAULT_URL = "config/market/agentskills.json"
DEFAULT_KIND = "skill"

_FIXTURE: list[dict[str, Any]] = [
    {
        "name": "arxiv-literature-search",
        "description": "arXiv 文献检索与综述要点提炼（离线 fixture）",
        "version": "1.0.0",
        "author": "agentskills",
    }
]

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _slug(name: str) -> str:
    slug = _SLUG_RE.sub("_", name.strip().lower())
    return slug.strip("_") or "agent_skill"


def _normalize(skill: dict[str, Any]) -> dict[str, Any] | None:
    name = str(skill.get("name") or "").strip()
    if not name:
        return None
    return {
        "id": _slug(name),
        "kind": "skill",
        "title": {"zh": str(skill.get("description") or name).split("：")[0]},
        "summary": {"zh": str(skill.get("description") or "")},
        "icon": "",
        "author": str(skill.get("author") or ""),
        "homepage": "",
        "repository": {},
        "version": str(skill.get("version") or ""),
        "license": "",
        "install": {"type": "skill_zip", "entry": name},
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
    out: list[dict[str, Any]] = []
    for skill in raw or []:
        normalized = _normalize(skill)
        if normalized is not None:
            out.append(normalized)
    return out
