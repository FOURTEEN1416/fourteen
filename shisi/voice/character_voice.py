from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from utils.project_paths import project_path, resolve_project_path

logger = logging.getLogger("shisi.voice.character_voice")
_DEFAULT_CONFIG_PATH = project_path("data", "character_voices.json")
def _ratio(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None
def effective_voice_ids(binding: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("voice_id", "speaker_name"):
        value = binding.get(key)
        if isinstance(value, str) and value:
            found.append(value)
    extra = binding.get("extra_params")
    if isinstance(extra, dict):
        for key in ("voice_id", "speaker_name"):
            value = extra.get(key)
            if isinstance(value, str) and value:
                found.append(value)
    return found
def audit_voice_owner_mismatches(
    bindings: dict[str, dict[str, Any]],
    card_owner_of: Callable[[str], str],
    catalog: Any = None,
) -> list[dict[str, Any]]:
    if catalog is None:
        from voice.voice_catalog import get_voice_catalog
        catalog = get_voice_catalog()
    rows: list[dict[str, Any]] = []
    for character_id, binding in (bindings or {}).items():
        if not isinstance(binding, dict):
            continue
        card_owner = str(card_owner_of(character_id) or "").strip()
        if not card_owner or card_owner in ("default", "system"):
            continue
        for voice_id in effective_voice_ids(binding):
            entry = catalog.get(voice_id)
            voice_owner = str((entry or {}).get("owner") or "").strip()
            if voice_owner and voice_owner != card_owner:
                rows.append(
                    {
                        "character_id": character_id,
                        "voice_id": voice_id,
                        "voice_owner": voice_owner,
                        "card_owner": card_owner,
                    }
                )
    return rows
@dataclass(frozen=True)
class CharacterVoiceSpec:
    engine: str = "mimo-tts"
    mimo_model: str = ""
    voice_id: str = ""
    speaker_name: str = ""
    speed: float | None = None
    pitch: float | None = None
    def synth_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if self.mimo_model:
            kwargs["model"] = self.mimo_model
        voice = self.voice_id or self.speaker_name
        if voice:
            kwargs["voice_id"] = voice
        if self.speed is not None:
            kwargs["speed"] = self.speed
        if self.pitch is not None:
            kwargs["pitch"] = self.pitch
        return kwargs
class CharacterVoiceManager:
    def __init__(
        self,
        config_path: str | None = None,
        affinity_provider: Callable[[str, str], float | None] | None = None,
    ):
        self._config_path = (
            resolve_project_path(config_path) if config_path else _DEFAULT_CONFIG_PATH
        )
        self._bindings: dict[str, dict[str, Any]] = {}
        self._affinity_provider = affinity_provider
        self._load()
    def _load(self) -> None:
        if self._config_path.exists():
            try:
                with open(self._config_path, encoding="utf-8") as f:
                    self._bindings = json.load(f)
                logger.info("角色音色配置已加载: %d 个角色", len(self._bindings))
            except Exception as e:  # noqa: BLE001
                logger.error("加载角色音色配置失败: %s", e)
                self._bindings = {}
    def _save(self) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._config_path, "w", encoding="utf-8") as f:
            json.dump(self._bindings, f, ensure_ascii=False, indent=2)
    def bind_voice(self, character_id: str, engine: str, speaker_name: str = "", **kwargs: Any) -> None:
        self._bindings[character_id] = {
            "engine": engine,
            "speaker_name": speaker_name,
            **kwargs,
        }
        self._save()
        logger.info("角色音色绑定: %s → %s (%s)", character_id, engine, speaker_name)
    def unbind_voice(self, character_id: str) -> bool:
        if character_id in self._bindings:
            del self._bindings[character_id]
            self._save()
            logger.info("角色音色解绑: %s", character_id)
            return True
        return False
    def get_voice_config(self, character_id: str) -> dict[str, Any] | None:
        return self._bindings.get(character_id)
    def list_bindings(self) -> dict[str, dict[str, Any]]:
        return self._bindings.copy()
    def resolve_voice_spec(
        self, character_id: str, user_id: str = ""
    ) -> CharacterVoiceSpec | None:
        cfg = self.get_voice_config(character_id)
        if not cfg:
            return None
        if user_id and not self._voice_unlocked_for(character_id, user_id):
            logger.info(
                "角色 %s 专属语音未解锁（好感未达阈值），用户 %s 回落默认音色",
                character_id, user_id,
            )
            return None
        extra = cfg.get("extra_params")
        extra = extra if isinstance(extra, dict) else {}
        def _pick(key: str) -> Any:
            value = cfg.get(key)
            return extra.get(key) if value is None else value
        return CharacterVoiceSpec(
            engine=str(cfg.get("engine") or "mimo-tts"),
            mimo_model=str(_pick("mimo_model") or ""),
            voice_id=str(_pick("voice_id") or ""),
            speaker_name=str(cfg.get("speaker_name") or ""),
            speed=_ratio(_pick("speed")),
            pitch=_ratio(_pick("pitch")),
        )
    def _voice_unlocked_for(self, character_id: str, user_id: str) -> bool:
        from shisi.affinity.unlock_manager import voice_unlock_threshold
        threshold = voice_unlock_threshold()
        if threshold is None:
            return True
        affinity: float | None
        if self._affinity_provider is not None:
            try:
                affinity = self._affinity_provider(character_id, user_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("专属语音亲和读取失败（门禁跳过）: %s", e)
                return True
        else:
            from shisi.affinity.unlock_manager import read_user_affinity
            affinity = read_user_affinity(character_id, user_id)
        if affinity is None:
            return True
        return float(affinity) >= threshold
