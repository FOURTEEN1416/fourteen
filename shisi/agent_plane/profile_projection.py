from __future__ import annotations

import contextlib
from typing import Any

from shisi.agent_plane.event_ledger import (
    EVENT_PROFILE_CORRECT,
    EVENT_PROFILE_UPDATE,
    EventLedger,
)

PROFILE_ADDRESS_SEMANTICS_VERSION = 2
PROFILE_SCALAR_FIELDS = (
    "nickname",
    "user_calls_ai",
    "birthday",
    "occupation",
    "location",
    "notes",
    "self_intro",
)
PROFILE_LIST_FIELDS = ("preferences", "commitments")
def _empty_profile() -> dict[str, Any]:
    p: dict[str, Any] = {k: "" for k in PROFILE_SCALAR_FIELDS}
    p["preferences"] = []
    p["commitments"] = []
    p["_address_semantics"] = 0
    return p
def apply_profile_ops_to_state(state: dict[str, Any], op: dict[str, Any]) -> dict[str, Any]:
    out = dict(state)
    if "address_semantics" in op:
        with contextlib.suppress(TypeError, ValueError):
            out["_address_semantics"] = max(
                int(out.get("_address_semantics") or 0),
                int(op.get("address_semantics") or 0),
            )
    watermarks = dict(out.get("_source_watermarks") or {})
    source_id = int(op.get("_source_chat_id") or 0)
    op = dict(op)
    for field in (*PROFILE_SCALAR_FIELDS, *PROFILE_LIST_FIELDS):
        operations = (field, f"{field}_add", f"{field}_remove", f"{field}_clear", f"clear_{field}")
        if not any(key in op for key in operations):
            continue
        if source_id and source_id < watermarks.get(field, 0):
            for key in operations:
                op.pop(key, None)
        elif source_id:
            watermarks[field] = source_id
    out["_source_watermarks"] = watermarks
    for k in PROFILE_LIST_FIELDS:
        out[k] = list(out.get(k) or [])
    for field in PROFILE_SCALAR_FIELDS:
        if field in op and op.get(field) is not None:
            val = str(op.get(field) or "")
            if op.get("_event") == EVENT_PROFILE_UPDATE and val == "":
                continue
            out[field] = val
    if op.get("clear_birthday"):
        out["birthday"] = ""
    if op.get("commitments_clear"):
        out["commitments"] = []
    for key in PROFILE_LIST_FIELDS:
        add_key = f"{key}_add"
        rm_key = f"{key}_remove"
        adds = list(op.get(add_key) or op.get(key) or [])
        rms = list(op.get(rm_key) or [])
        if (
            isinstance(op.get(key), list)
            and op.get("_event") == EVENT_PROFILE_CORRECT
            and op.get("replace_lists")
        ):
            out[key] = [str(x) for x in (op.get(key) or []) if str(x).strip()]
        if rms:
            out[key] = [x for x in out[key] if x not in rms]
        for item in adds:
            s = str(item or "").strip()
            if s and s not in out[key]:
                out[key].append(s)
        cap = 20 if key == "preferences" else 8
        out[key] = out[key][-cap:]
    return out
def project_profile(ledger: EventLedger, session_key: str, limit: int = 500) -> dict[str, Any]:
    sk = str(session_key or "").strip()
    state = _empty_profile()
    state["user_key"] = sk
    if not sk:
        return state
    page_size = max(1, min(int(limit), 2000))
    after_id = 0
    while True:
        events = ledger.query(
            session_key=sk, event_types=(EVENT_PROFILE_UPDATE, EVENT_PROFILE_CORRECT),
            limit=page_size, order="ASC", after_id=after_id,
        )
        for ev in events:
            op = dict(ev.payload or {})
            op["_event"] = ev.event_type
            state = apply_profile_ops_to_state(state, op)
        if len(events) < page_size:
            break
        after_id = events[-1].id
    return state
def write_profile_event(
    ledger: EventLedger,
    *,
    session_key: str,
    payload: dict[str, Any],
    correct: bool = False,
    turn_id: str = "",
    actor: str = "agent",
) -> dict[str, Any]:
    et = EVENT_PROFILE_CORRECT if correct else EVENT_PROFILE_UPDATE
    body = dict(payload or {})
    if "nickname" in body or "user_calls_ai" in body:
        body.setdefault("address_semantics", PROFILE_ADDRESS_SEMANTICS_VERSION)
    ledger.append(
        session_key=session_key,
        event_type=et,
        turn_id=turn_id,
        actor=actor,
        payload=body,
    )
    return project_profile(ledger, session_key)
def seed_profile_baseline(
    ledger: EventLedger,
    session_key: str,
    profile_row: dict[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for k in PROFILE_SCALAR_FIELDS:
        if profile_row.get(k):
            payload[k] = profile_row.get(k)
    for k in PROFILE_LIST_FIELDS:
        items = profile_row.get(k) or []
        if isinstance(items, list) and items:
            payload[f"{k}_add"] = items
    if int(profile_row.get("address_semantics") or 0) >= PROFILE_ADDRESS_SEMANTICS_VERSION:
        payload["address_semantics"] = PROFILE_ADDRESS_SEMANTICS_VERSION
    if not payload:
        return project_profile(ledger, session_key)
    return write_profile_event(
        ledger,
        session_key=session_key,
        payload=payload,
        correct=False,
        actor="seed",
    )
