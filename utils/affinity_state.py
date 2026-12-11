from __future__ import annotations

import logging

from shisi.affinity import scale
from utils import json_state
from utils.project_paths import project_path

logger = logging.getLogger("utils.affinity_state")
_PATH = project_path("data", "affinity_state.json")
def _key(user_id: str, character_id: str) -> str:
    uid = str(user_id or "").strip()
    cid = str(character_id or "").strip()
    return f"{uid}::{cid}" if uid else cid
def load_points(user_id: str, character_id: str) -> float:
    raw = json_state.read_json(_PATH, default={}).get(_key(user_id, character_id), {})
    points = float(raw.get("affection_points", 0.0) or 0.0)
    return scale.clamp_points(points)
def save_points(user_id: str, character_id: str, points: float) -> None:
    points = scale.clamp_points(points)
    def _mutate(data: dict) -> None:
        data[_key(user_id, character_id)] = {
            "affection_points": points,
            "affinity_level": scale.points_to_level(points),
            "shisi_affinity": scale.points_to_shisi(points),
        }
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:  # noqa: BLE001
        logger.warning("写入 affinity_state 失败: %s", e)
def purge_owner(owner_keys: list[str], owner_uid: int | None = None) -> int:
    prefixes = tuple(f"{str(k)}::" for k in owner_keys if str(k))
    if owner_uid is not None:
        prefixes = prefixes + (f"{int(owner_uid)}:",)
    exact = {str(k) for k in owner_keys if str(k)}
    removed = 0
    def _mutate(data: dict) -> None:
        nonlocal removed
        victims = [
            key for key in data
            if key in exact or key.startswith(prefixes)
        ]
        for key in victims:
            data.pop(key, None)
        removed = len(victims)
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:  # noqa: BLE001
        logger.warning("purge affinity_state 失败: %s", e)
    return int(removed)
def count_owner(owner_keys: list[str], owner_uid: int | None = None) -> int:
    prefixes = tuple(f"{str(k)}::" for k in owner_keys if str(k))
    if owner_uid is not None:
        prefixes = prefixes + (f"{int(owner_uid)}:",)
    exact = {str(k) for k in owner_keys if str(k)}
    data = json_state.read_json(_PATH, default={})
    return sum(1 for key in data if key in exact or key.startswith(prefixes))
def clear(user_id: str, character_id: str) -> None:
    def _mutate(data: dict) -> None:
        data.pop(_key(user_id, character_id), None)
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:  # noqa: BLE001
        logger.warning("清除 affinity_state 失败: %s", e)
