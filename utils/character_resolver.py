from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from utils.project_paths import project_path

logger = logging.getLogger("utils.character_resolver")
BUILTIN_CHARACTER_ID = "default"
_CHARACTERS_DIR = project_path("config", "characters")
_PERSONA_YAML = project_path("config", "persona.yaml")
_name_cache: dict[str, tuple[float, str]] = {}
def is_builtin(character_id: str | None) -> bool:
    return str(character_id or "").strip() in ("", BUILTIN_CHARACTER_ID)
def resolve_character_id(session_key: str, user_manager: Any = None) -> str:
    key = str(session_key or "").strip()
    if not key:
        return BUILTIN_CHARACTER_ID
    if user_manager is not None:
        getter = getattr(user_manager, "get_user_character", None)
        if callable(getter):
            try:
                value = str(getter(key) or "").strip()
                if value:
                    return value
            except Exception as e:  # noqa: BLE001
                logger.debug("get_user_character 解析失败 session=%s: %s", key, e)
    return BUILTIN_CHARACTER_ID
def display_name(character_id: str | None) -> str:
    cid = str(character_id or "").strip() or BUILTIN_CHARACTER_ID
    if cid == BUILTIN_CHARACTER_ID:
        return _persona_yaml_name() or cid
    card_path = _CHARACTERS_DIR / f"{cid}.json"
    try:
        if not card_path.exists():
            return cid
        mtime = card_path.stat().st_mtime
        cached = _name_cache.get(cid)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        data = json.loads(card_path.read_text(encoding="utf-8"))
        name = str((data or {}).get("name") or "").strip() or cid
        _name_cache[cid] = (mtime, name)
        return name
    except Exception as e:  # noqa: BLE001
        logger.debug("读取角色卡展示名失败 id=%s: %s", cid, e)
        return cid
def _persona_yaml_name() -> str:
    try:
        if not _PERSONA_YAML.exists():
            return ""
        for line in _PERSONA_YAML.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("name:"):
                value = stripped[len("name:"):].strip().strip("'\"")
                return value
    except Exception as e:  # noqa: BLE001
        logger.debug("读取 persona.yaml 名称失败: %s", e)
    return ""
def clear_cache() -> None:
    _name_cache.clear()
def characters_dir() -> Path:
    return _CHARACTERS_DIR
