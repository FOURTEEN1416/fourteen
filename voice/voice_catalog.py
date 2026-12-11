from __future__ import annotations

import logging
import threading
from typing import Any

from utils.project_paths import project_path, resolve_project_path

logger = logging.getLogger("voice.voice_catalog")
_DEFAULT_PATH = project_path("data", "voice_catalog.json")
_PRESET_VOICES: list[dict[str, str]] = [
    {"name": "mimo_default", "description": "MiMo 默认音色"},
    {"name": "冰糖", "description": "清甜女声"},
    {"name": "茉莉", "description": "清新女声"},
    {"name": "苏打", "description": "元气女声"},
    {"name": "白桦", "description": "沉稳男声"},
    {"name": "Mia", "description": "英文女声 Mia"},
    {"name": "Chloe", "description": "英文女声 Chloe"},
    {"name": "Milo", "description": "英文男声 Milo"},
    {"name": "Dean", "description": "英文男声 Dean"},
]
_singleton: VoiceCatalog | None  # noqa: E305 — 前向声明（定义见下）
_singleton = None
_singleton_lock = threading.Lock()
def preset_names() -> list[str]:
    return [v["name"] for v in _PRESET_VOICES]
def presets() -> list[dict[str, str]]:
    return [dict(v) for v in _PRESET_VOICES]
class VoiceCatalog:
    def __init__(self, config_path: str | None = None):
        self._config_path = resolve_project_path(config_path) if config_path else _DEFAULT_PATH
        self._entries: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._load()
    def _load(self) -> None:
        if not self._config_path.exists():
            return
        try:
            import json
            with open(self._config_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._entries = data
                logger.info("音色 catalog 已加载: %d 个音色", len(self._entries))
        except Exception as e:  # noqa: BLE001
            logger.error("加载音色 catalog 失败: %s", e)
            self._entries = {}
    def _save(self) -> None:
        import json
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._config_path, "w", encoding="utf-8") as f:
            json.dump(self._entries, f, ensure_ascii=False, indent=2)
    def register(
        self,
        voice_id: str,
        name: str,
        kind: str,
        model: str,
        description: str = "",
        gender: str = "",
        age_group: str = "",
        owner: str = "",
        sample_path: str = "",
    ) -> dict[str, Any]:
        if not voice_id:
            raise ValueError("voice_id 不能为空")
        entry: dict[str, Any] = {
            "voice_id": voice_id,
            "name": name,
            "kind": kind,
            "model": model,
            "description": description,
        }
        if gender:
            entry["gender"] = gender
        if age_group:
            entry["age_group"] = age_group
        if owner:
            entry["owner"] = owner
        if sample_path:
            entry["sample_path"] = sample_path
        with self._lock:
            self._entries[voice_id] = entry
            self._save()
        logger.info("音色已登记: %s (%s, %s)", voice_id, name, kind)
        return dict(entry)
    def get(self, voice_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(voice_id)
        return dict(entry) if entry else None
    def remove(self, voice_id: str) -> bool:
        with self._lock:
            if voice_id not in self._entries:
                return False
            del self._entries[voice_id]
            self._save()
        return True
    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._entries.values()]
    def is_known(self, voice_id: str) -> bool:
        return bool(voice_id) and (
            voice_id in preset_names() or self.get(voice_id) is not None
        )
def get_voice_catalog() -> VoiceCatalog:
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = VoiceCatalog()
    return _singleton
VOICE_OWNER_DENIED = "无权使用他人克隆音色"
def denied_voice_owner(
    voice_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    catalog: VoiceCatalog | None = None,
) -> bool:
    if not voice_id or is_admin:
        return False
    cat = catalog if catalog is not None else get_voice_catalog()
    entry = cat.get(voice_id)
    owner = str((entry or {}).get("owner") or "")
    return bool(owner) and owner != str(user_id)
