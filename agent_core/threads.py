from __future__ import annotations

import uuid
from contextlib import closing

from agent_core import events

_NAMESPACE_URL = uuid.NAMESPACE_URL
def thread_id_for(user_key: str, session_key: str = "") -> str:
    uk = events._user_key_from_session(user_key) or str(user_key or "").strip()
    sk = str(session_key or "").strip() or uk
    if not uk or not sk:
        return ""
    return str(uuid.uuid5(_NAMESPACE_URL, f"{uk}|{sk}"))
def open_thread(
    user_key: str = "",
    session_key: str = "",
    character_id: str = "",
    *,
    topic: str = "",
    last_utterance: str = "",
) -> str:
    if not events.enabled():
        return ""
    scope = events._resolve_scope(user_key=user_key, session_key=session_key)
    if scope is None:
        events._note_failure("unattributable", "thread_open")
        return ""
    uk, sk, owner_id = scope
    tid = thread_id_for(uk, sk)
    if not tid:
        return ""
    if not events._ensure_ready():
        return ""
    now = events._now_ts()
    cid = str(character_id or "")
    try:
        with closing(events.connect(busy_timeout_ms=events._WRITE_BUSY_TIMEOUT_MS)) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO agent_threads (thread_id, user_key, session_key,"
                " owner_user_id, character_id, topic, last_utterance, status, opened_at,"
                " last_event_at, closed_at, close_reason, turn_count, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, '', '', 0, ?, ?)",
                (
                    tid,
                    uk,
                    sk,
                    owner_id,
                    cid,
                    str(topic or ""),
                    str(last_utterance or ""),
                    now,
                    now,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE agent_threads SET status='open', closed_at='', close_reason='',"
                " character_id=CASE WHEN ? <> '' THEN ? ELSE character_id END,"
                " last_event_at=?, updated_at=?, turn_count=turn_count+1"
                " WHERE thread_id=? AND user_key=?",
                (cid, cid, now, now, tid, uk),
            )
    except Exception as exc:  # noqa: BLE001 —— fail-open
        step = "busy" if events._is_busy_error(exc) else "shadow_failed"
        events._note_failure(step, "thread_open", exc)
        return ""
    return tid
def close_thread(
    thread_id: str = "",
    *,
    user_key: str = "",
    session_key: str = "",
    reason: str = "",
) -> bool:
    if not events.enabled():
        return False
    tid = str(thread_id or "").strip()
    if not tid:
        return False
    uk = str(user_key or "").strip() or events._user_key_from_session(session_key)
    if not uk:
        return False
    if not events._ensure_ready():
        return False
    now = events._now_ts()
    try:
        with closing(events.connect(busy_timeout_ms=events._WRITE_BUSY_TIMEOUT_MS)) as conn:
            cursor = conn.execute(
                "UPDATE agent_threads SET status='closed', closed_at=?, close_reason=?,"
                " updated_at=? WHERE thread_id=? AND user_key=? AND status<>'closed'",
                (now, str(reason or ""), now, tid, uk),
            )
            changed = cursor.rowcount
    except Exception as exc:  # noqa: BLE001 —— fail-open
        step = "busy" if events._is_busy_error(exc) else "shadow_failed"
        events._note_failure(step, "thread_close", exc)
        return False
    return changed > 0
