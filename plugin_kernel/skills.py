"""SKILL.md 技能目录扫描器（Agent Skills 规范，不改格式）。

读取 ``config/skills/<skill-name>/SKILL.md`` 的 YAML frontmatter（``name`` /
``description``），把真实技能条目登记进内核扩展点；目录缺失时返回空列表，不报错。
渐进披露：启动只登记 name/description，全文由 handler 按需读取。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from plugin_kernel.extension_points import ExtensionRegistry
from utils.project_paths import project_path

logger = logging.getLogger("plugin_kernel.skills")

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.S)


def _parse_frontmatter(text: str) -> dict[str, Any]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    try:
        import yaml

        loaded = yaml.safe_load(match.group(1))
        return dict(loaded) if isinstance(loaded, dict) else {}
    except yaml.YAMLError:
        return {}


def scan_skills(registry: ExtensionRegistry, skills_dir: Path | None = None) -> list[dict[str, Any]]:
    """扫描技能目录并登记 skill 扩展点；返回本次登记的条目清单。"""
    root = skills_dir or project_path("config", "skills")
    registered: list[dict[str, Any]] = []
    if not root.is_dir():
        return registered

    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith(("_", ".")):
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            text = skill_md.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("读取 SKILL.md 失败 %s: %s", child.name, exc)
            continue
        meta = _parse_frontmatter(text)
        name = str(meta.get("name") or child.name).strip()
        description = str(meta.get("description") or "").strip()
        entry_id = child.name

        def _read_full(path: Path = skill_md) -> dict[str, Any]:
            try:
                return {"text": path.read_text(encoding="utf-8")}
            except OSError as exc:
                return {"error": str(exc)}

        registry.register(
            "skill",
            entry_id,
            name=name,
            description=description,
            handler=_read_full,
            enabled=True,
            meta={"path": str(child), "source": "skill_dir"},
        )
        registered.append({"kind": "skill", "id": entry_id, "name": name, "description": description})
    return registered
