from __future__ import annotations

import os
from pathlib import Path

from utils.project_paths import PROJECT_ROOT

DEFAULT_MAX_CHANNELS = 100
MAX_CHANNELS_PER_USER = 1
def sessions_root() -> Path:
    return PROJECT_ROOT / "data" / "wechat_sessions"
def session_dir(user_id: int, slot: int = 0) -> Path:
    return sessions_root() / str(int(user_id)) / f"slot{int(slot)}"
def credentials_path(user_id: int, slot: int = 0) -> Path:
    return session_dir(user_id, slot) / "credentials.json"
def state_path(user_id: int, slot: int = 0) -> Path:
    return session_dir(user_id, slot) / "state.json"
def qrcode_path(user_id: int, slot: int = 0) -> Path:
    return session_dir(user_id, slot) / "qrcode.json"
def context_tokens_path(user_id: int, slot: int = 0) -> Path:
    return session_dir(user_id, slot) / "context_tokens.json"
def lock_path(user_id: int, slot: int = 0) -> Path:
    return session_dir(user_id, slot) / "poll.lock"
def ensure_session_dir(user_id: int, slot: int = 0) -> Path:
    d = session_dir(user_id, slot)
    d.mkdir(parents=True, exist_ok=True)
    return d
def max_channels() -> int:
    raw = os.environ.get("WECHAT_MAX_CHANNELS", str(DEFAULT_MAX_CHANNELS)).strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_CHANNELS
def list_user_slots_with_credentials(user_id: int) -> list[int]:
    root = sessions_root() / str(int(user_id))
    if not root.exists():
        return []
    slots: list[int] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and child.name.startswith("slot"):
            try:
                slot = int(child.name.removeprefix("slot"))
            except ValueError:
                continue
            if (child / "credentials.json").exists():
                slots.append(slot)
    return slots
def scanner_ids_for_user(user_id: int) -> list[str]:
    import json
    ids: list[str] = []
    for slot in list_user_slots_with_credentials(int(user_id)):
        try:
            data = json.loads(credentials_path(int(user_id), slot).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        uid = str(data.get("user_id") or "").strip()
        if uid and uid not in ids:
            ids.append(uid)
    return ids
def remove_user_sessions(user_id: int) -> bool:
    import shutil
    user_root = sessions_root() / str(int(user_id))
    if not user_root.exists():
        return False
    shutil.rmtree(user_root, ignore_errors=True)
    return True
def count_sessions_with_credentials() -> int:
    root = sessions_root()
    if not root.exists():
        return 0
    n = 0
    for user_dir in root.iterdir():
        if not user_dir.is_dir():
            continue
        n += len(list_user_slots_with_credentials(int(user_dir.name)) if user_dir.name.isdigit() else [])
    return n
