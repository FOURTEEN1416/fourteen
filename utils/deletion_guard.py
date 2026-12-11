from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from utils.project_paths import project_path
from utils.session_key import owner_of

logger = logging.getLogger("deletion_guard")
_TTL_SECONDS = 3.0
_blocked_uids: frozenset[int] = frozenset()
_cache_at: float = 0.0
_local_blocked: set[int] = set()
def graveyard_path() -> Path:
    return project_path("data", "lifecycle_jobs", "graveyard.json")
def read_graveyard() -> dict[str, Any]:
    try:
        return json.loads(graveyard_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
def write_graveyard(mutate) -> None:
    from utils import json_state
    json_state.update_json(graveyard_path(), mutate)
def _refresh() -> None:
    global _blocked_uids, _cache_at
    raw = read_graveyard()
    uids: set[int] = set(_local_blocked)
    for k in raw:
        try:
            uids.add(int(k))
        except (TypeError, ValueError):
            continue
    _blocked_uids = frozenset(uids)
    _cache_at = time.monotonic()
def _uids() -> frozenset[int]:
    if time.monotonic() - _cache_at > _TTL_SECONDS:
        _refresh()
    return _blocked_uids
def block_owner(user_id: int) -> None:
    _local_blocked.add(int(user_id))
    _refresh()
def is_owner_blocked(user_id: int | None) -> bool:
    if user_id is None:
        return False
    return int(user_id) in _uids()
def is_session_blocked(session_key: str) -> bool:
    return is_owner_blocked(owner_of(session_key))
