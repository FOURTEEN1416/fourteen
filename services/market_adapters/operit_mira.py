"""Operit / Mira 市场协议适配器（指南 §4.2 / §5.3）。

兼容 Mira ``market/v2`` 静态条目：
- Skill 包（ZIP，内含 ``SKILL.md``）→ ``kind=skill``，``install.type=skill_zip``；
- ToolPkg 清单（``toolpkg_id / version / api_version / requires / author / main /
  display_name / description / logo``）→ ``kind=tool``，``install.type=bundle``。

远端不可达时回落内嵌 fixture；解析失败返回 ``[]``。
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_ID = "operit_mira"
DEFAULT_URL = "config/market/operit_mira.json"
DEFAULT_KIND = "skill"

_FIXTURE: dict[str, Any] = {
    "skills": [
        {
            "name": "mira-focus-timer",
            "description": "专注计时技能：番茄钟 + 复盘要点（离线 fixture）",
            "version": "1.0.0",
            "author": "mira",
        }
    ],
    "toolpkgs": [
        {
            "toolpkg_id": "operit-sample-automation",
            "display_name": "示例自动化脚本",
            "description": "ToolPkg QuickJS 脚本插件（离线 fixture）",
            "version": "0.2.0",
            "author": "operit",
            "logo": "",
        }
    ],
}

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _slug(name: str) -> str:
    slug = _SLUG_RE.sub("_", name.strip().lower())
    return slug.strip("_") or "operit_pkg"


def _normalize_skill(skill: dict[str, Any]) -> dict[str, Any] | None:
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


def _normalize_toolpkg(pkg: dict[str, Any]) -> dict[str, Any] | None:
    pkg_id = str(pkg.get("toolpkg_id") or "").strip()
    if not pkg_id:
        return None
    return {
        "id": _slug(pkg_id),
        "kind": "tool",
        "title": {"zh": str(pkg.get("display_name") or pkg_id)},
        "summary": {"zh": str(pkg.get("description") or "")},
        "icon": str(pkg.get("logo") or ""),
        "author": str(pkg.get("author") or ""),
        "homepage": "",
        "repository": {},
        "version": str(pkg.get("version") or ""),
        "license": "",
        "install": {"type": "bundle", "source": "operit", "package": pkg_id},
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
    for skill in raw.get("skills") or []:
        normalized = _normalize_skill(skill)
        if normalized is not None:
            out.append(normalized)
    for pkg in raw.get("toolpkgs") or []:
        normalized = _normalize_toolpkg(pkg)
        if normalized is not None:
            out.append(normalized)
    return out
