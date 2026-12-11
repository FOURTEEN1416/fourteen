from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("character_config")
try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False
    logger.warning("PyYAML not installed, using fallback config")
class ConfigLoader:
    def __init__(self, config_dir: str = "config"):
        self.config_dir = Path(os.path.abspath(config_dir))
        self._cache: dict[str, Any] = {}
        self._merged: dict[str, Any] = {}
        self._reload_lock = threading.Lock()
        self.config_dir.mkdir(parents=True, exist_ok=True)
        logger.info("ConfigLoader initialized: %s", self.config_dir)
    def load_persona(self, merged_target: dict | None = None) -> dict:
        return self._load_yaml("persona.yaml", self._default_persona(), merged_target)
    def load_emotion(self, merged_target: dict | None = None) -> dict:
        return self._load_yaml("emotion.yaml", self._default_emotion(), merged_target)
    def get(self, key: str, default: Any = None) -> Any:
        keys = key.split(".")
        data = self._merged
        for k in keys:
            if isinstance(data, dict) and k in data:
                data = data[k]
            else:
                return default
        return data
    def reload(self) -> None:
        with self._reload_lock:
            prev_cache = self._cache
            staging_cache: dict[str, Any] = {}
            staging_merged: dict[str, Any] = {}
            self._cache = staging_cache
            try:
                self.load_persona(merged_target=staging_merged)
                self.load_emotion(merged_target=staging_merged)
            except Exception:
                self._cache = prev_cache
                logger.exception("配置重载失败，已保留重载前配置")
                raise
            self._merged = staging_merged
        logger.info("All configs reloaded atomically")
    def _load_yaml(self, filename: str, default: dict,
                   merged_target: dict | None = None) -> dict:
        filepath = self.config_dir / filename
        target = self._merged if merged_target is None else merged_target
        if not HAS_YAML:
            logger.warning("PyYAML unavailable, using defaults for %s", filename)
            self._cache[filename] = default
            target.update(default)
            return default
        try:
            if filepath.exists():
                with open(filepath, encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                    self._cache[filename] = data
                    target.update(data)
                    logger.info("Loaded %s", filepath)
                    return data
            else:
                logger.warning("Config file not found: %s, using defaults", filepath)
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to load %s: %s", filepath, e)
        self._cache[filename] = default
        target.update(default)
        return default
    @staticmethod
    def _default_persona() -> dict:
        return {
            "name": "十四",
            "core_anchors": [
                "表面傲娇，内心温柔",
                "在你面前才会展现脆弱",
                "嘴硬心软，从来不说实话",
                "嘴上嫌弃其实在乎得要命",
                "吃醋了也不会承认",
            ],
            "personality_traits": {
                "warmth": 0.8,
                "playfulness": 0.6,
                "independence": 0.7,
                "jealousy": 0.5,
                "stubbornness": 0.6,
            },
            "communication_style": {
                "greeting_morning": "早安呀～今天又比我先醒",
                "greeting_night": "还不睡？要不要我陪你会儿",
                "angry": "哼，不理你了（其实在等你哄）",
                "happy": "嘿嘿～今天心情好，赏你一句话",
                "jealous": "哦？她是谁？算了我不想知道",
            },
            "memory_settings": {
                "evolution_enabled": True,
            },
        }
    @staticmethod
    def _default_emotion() -> dict:
        return {
            "emotion": {
                "decay": {"intensity_per_minute": 0.001, "energy_recovery_per_hour": 0.05,
                          "energy_drain_per_message": 0.02},
            },
            "affection": {"per_positive_reply": 1.0, "per_negative_reply": -0.5,
                          "per_day_decay": 0.1},
        }
