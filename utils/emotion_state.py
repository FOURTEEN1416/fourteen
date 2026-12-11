from __future__ import annotations

import logging
from typing import Any

from shisi.core.conversation_turn import isolation_key
from utils import json_state
from utils.project_paths import project_path

logger = logging.getLogger("utils.emotion_state")
_PATH = project_path("data", "emotion_state.json")
def _key(session_key: str, character_id: str) -> str:
    return isolation_key(session_key, character_id)
def load_emotion_state(session_key: str, character_id: str) -> dict[str, Any]:
    data = json_state.read_json(_PATH, default={})
    entry = data.get(_key(session_key, character_id))
    return dict(entry) if isinstance(entry, dict) else {}
def save_emotion_state(session_key: str, character_id: str, snapshot: dict[str, Any]) -> None:
    if not session_key or not isinstance(snapshot, dict):
        return
    key = _key(session_key, character_id)
    def _mutate(data: dict) -> None:
        data[key] = snapshot
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:  # noqa: BLE001
        logger.warning("写入情感状态失败 key=%s: %s", key, e)
def clear_emotion_state(session_key: str, character_id: str) -> None:
    key = _key(session_key, character_id)
    def _mutate(data: dict) -> None:
        data.pop(key, None)
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:  # noqa: BLE001
        logger.warning("清除情感状态失败 key=%s: %s", key, e)
