from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("agent_plane")
def get_ledger():
    from shisi.agent_plane.event_ledger import default_ledger
    return default_ledger()
def _store():
    from shisi.memory.legacy.user_profile import default_store
    return default_store()
def ensure_profile_seeded(session_key: str) -> dict[str, Any]:
    from shisi.agent_plane.event_ledger import (
        EVENT_PROFILE_CORRECT,
        EVENT_PROFILE_UPDATE,
    )
    from shisi.agent_plane.profile_projection import (
        project_profile,
        seed_profile_baseline,
    )
    sk = str(session_key or "").strip()
    if not sk:
        return {}
    ledger = get_ledger()
    has_profile = bool(
        ledger.query(session_key=sk, event_type=EVENT_PROFILE_UPDATE, limit=1)
        or ledger.query(session_key=sk, event_type=EVENT_PROFILE_CORRECT, limit=1)
    )
    if has_profile:
        return _migrate_legacy_address_projection(sk, project_profile(ledger, sk))
    try:
        row = _store().get(sk) or {}
    except Exception:  # noqa: BLE001
        row = {}
    if row:
        return seed_profile_baseline(ledger, sk, row)
    return project_profile(ledger, sk)
def _migrate_legacy_address_projection(
    session_key: str, projection: dict[str, Any]
) -> dict[str, Any]:
    from shisi.agent_plane.event_ledger import EVENT_PROFILE_CORRECT
    from shisi.agent_plane.profile_projection import (
        PROFILE_ADDRESS_SEMANTICS_VERSION,
        project_profile,
    )
    p = projection or {}
    if int(p.get("_address_semantics") or 0) >= PROFILE_ADDRESS_SEMANTICS_VERSION:
        return p
    try:
        row = _store().get(session_key) or {}
    except Exception:  # noqa: BLE001
        row = {}
    legacy_nick = str(p.get("nickname") or "").strip()
    migrated_ai_name = str(row.get("user_calls_ai") or "").strip()
    if not (
        legacy_nick
        and migrated_ai_name
        and legacy_nick == migrated_ai_name
        and int(row.get("address_semantics") or 0) >= PROFILE_ADDRESS_SEMANTICS_VERSION
    ):
        return p
    logger.info(
        "[profile_migrate] 旧 nickname 按用户→AI 语义迁移 session=%s", session_key
    )
    get_ledger().append(
        session_key=session_key,
        event_type=EVENT_PROFILE_CORRECT,
        actor="address_migration",
        payload={
            "nickname": "",
            "user_calls_ai": migrated_ai_name,
            "address_semantics": PROFILE_ADDRESS_SEMANTICS_VERSION,
            "reason": "2026-11-21 称呼语义矫正：存量 nickname 实为用户对 AI 的称呼",
        },
    )
    return project_profile(get_ledger(), session_key)
def materialize_profile_cache(session_key: str, projection: dict[str, Any]) -> None:
    sk = str(session_key or "").strip()
    if not sk or not projection:
        return
    try:
        store = _store()
        fields: dict[str, Any] = {}
        for k in (
            "nickname", "user_calls_ai", "birthday", "occupation", "location",
            "notes", "self_intro",
        ):
            if k in projection:
                fields[k] = str(projection.get(k) or "")
        for k in ("preferences", "commitments"):
            if k in projection and isinstance(projection[k], list):
                fields[k] = list(projection[k])
        if "_address_semantics" in projection:
            fields["address_semantics"] = int(projection.get("_address_semantics") or 0)
        if fields.get("birthday") == "":
            fields["clear_birthday"] = True
        if fields:
            store.upsert(sk, **fields)
    except Exception as e:  # noqa: BLE001
        logger.debug("profile cache materialize failed: %s", e)
def _detected_denied_names(session_key: str) -> list[str]:
    try:
        from proactive.llm_proactive import detect_denied_nicknames
        from shisi.agent_plane.event_ledger import EVENT_USER_MESSAGE
        ledger = get_ledger()
        messages: list[dict[str, str]] = []
        cursor = 0
        for _ in range(20):
            page = ledger.query(
                session_key=str(session_key or ""),
                event_type=EVENT_USER_MESSAGE,
                after_id=cursor,
                limit=500,
                order="ASC",
            )
            if not page:
                break
            for ev in page:
                payload = getattr(ev, "payload", None)
                text = str(payload.get("text") or "") if isinstance(payload, dict) else ""
                if text:
                    messages.append({"role": "user", "content": text})
            cursor = int(getattr(page[-1], "id", 0) or 0)
            if len(page) < 500:
                break
        return detect_denied_nicknames(messages)
    except Exception as e:  # noqa: BLE001
        logger.debug("denied nickname scan failed: %s", e)
        return []
def _persisted_denied_names(session_key: str) -> list[str]:
    try:
        from shisi.agent_plane.event_ledger import EVENT_PROFILE_CORRECT
        out: list[str] = []
        rows = get_ledger().query(
            session_key=str(session_key or ""),
            event_type=EVENT_PROFILE_CORRECT,
            limit=200,
            order="DESC",
        )
        for ev in rows:
            payload = getattr(ev, "payload", None)
            if not isinstance(payload, dict):
                continue
            token = str(payload.get("denied_name") or "").strip()
            if token and token not in out:
                out.append(token)
        return out
    except Exception as e:  # noqa: BLE001
        logger.debug("persisted denied scan failed: %s", e)
        return []
def _denied_names(session_key: str) -> list[str]:
    merged = _detected_denied_names(session_key)
    for token in _persisted_denied_names(session_key):
        if token not in merged:
            merged.append(token)
    return merged[:10]
def denied_names_for(session_key: str) -> list[str]:
    return _denied_names(session_key)
def persist_detected_denials(session_key: str, *, turn_id: str = "") -> list[str]:
    sk = str(session_key or "").strip()
    if not sk:
        return []
    newly: list[str] = []
    try:
        from shisi.agent_plane.profile_projection import write_profile_event
        detected = _detected_denied_names(sk)
        persisted = set(_persisted_denied_names(sk))
        for token in detected:
            if token in persisted:
                continue
            logger.warning("[profile_gate] 记录被否认称呼 '%s'（session=%s）", token, sk)
            write_profile_event(
                get_ledger(),
                session_key=sk,
                payload={
                    "denied_name": token,
                    "reason": f"auto: 用户明确否认过该称呼「{token}」（2026-10-15 主动闭环）",
                },
                correct=True,
                turn_id=turn_id,
                actor="denial_gate",
            )
            newly.append(token)
    except Exception as e:  # noqa: BLE001
        logger.debug("persist detected denials failed: %s", e)
    return newly
def write_profile_from_tool(
    session_key: str,
    payload: dict[str, Any],
    *,
    correct: bool = False,
    turn_id: str = "",
    actor: str = "agent",
    reason: str = "",
    character_id: str = "",
) -> dict[str, Any]:
    from shisi.agent_plane.profile_projection import write_profile_event
    sk = str(session_key or "").strip()
    if not sk:
        return {}
    ensure_profile_seeded(sk)
    body = dict(payload or {})
    detected = _detected_denied_names(sk)
    persisted = _persisted_denied_names(sk)
    denied = detected + [t for t in persisted if t not in detected]
    persist_detected_denials(sk, turn_id=turn_id)
    nick = str(body.get("nickname") or "").strip()
    if nick and nick in denied:
        logger.warning(
            "[profile_gate] 拒绝写回被用户否认的称呼 '%s'（session=%s）", nick, sk
        )
        body.pop("nickname", None)
        nick = ""
    if nick:
        from utils.address_terms import (
            character_card_self_names,
            character_name_derivatives,
        )
        ai_names = character_name_derivatives(character_id) | character_card_self_names(
            character_id
        )
        if nick in ai_names:
            logger.warning(
                "[profile_gate] nickname '%s' 是角色自称，改存 user_calls_ai（session=%s）",
                nick,
                sk,
            )
            body.pop("nickname", None)
            body.setdefault("user_calls_ai", nick)
    if "nickname" in body or "user_calls_ai" in body:
        from shisi.agent_plane.profile_projection import (
            PROFILE_ADDRESS_SEMANTICS_VERSION,
        )
        body["address_semantics"] = PROFILE_ADDRESS_SEMANTICS_VERSION
    proj_existing = project_profile_for(sk)
    denied_nick = str(proj_existing.get("nickname") or "").strip()
    if denied_nick and denied_nick in denied:
        logger.warning(
            "[profile_gate] 自动清空被否认的存量称呼 '%s'（session=%s）", denied_nick, sk
        )
        write_profile_event(
            get_ledger(),
            session_key=sk,
            payload={
                "nickname": "",
                "denied_name": denied_nick,
                "reason": "auto: 该称呼已被用户明确否认，不得保留（2026-10-14 否决门）",
            },
            correct=True,
            turn_id=turn_id,
            actor="denial_gate",
        )
    if reason:
        body["reason"] = reason
    if body.get("clear_nickname"):
        body["nickname"] = ""
        correct = True
    if body.get("clear_user_calls_ai"):
        body["user_calls_ai"] = ""
        correct = True
    if body.get("clear_birthday") or body.get("commitments_clear"):
        correct = True
    proj = write_profile_event(
        get_ledger(),
        session_key=sk,
        payload=body,
        correct=correct,
        turn_id=turn_id,
        actor=actor,
    )
    materialize_profile_cache(sk, proj)
    return proj
def project_profile_for(session_key: str) -> dict[str, Any]:
    from shisi.agent_plane.profile_projection import project_profile
    sk = str(session_key or "").strip()
    if not sk:
        return {}
    ensure_profile_seeded(sk)
    return project_profile(get_ledger(), sk)
def format_profile_prompt_block(
    projection: dict[str, Any], denied_names: list[str] | None = None
) -> str:
    p = projection or {}
    denied = {str(x) for x in (denied_names or []) if str(x or "").strip()}
    nick = str(p.get("nickname") or "").strip()
    semantics = int(p.get("_address_semantics") or p.get("address_semantics") or 0)
    ai_name = str(p.get("user_calls_ai") or "").strip()
    nick_visible = bool(
        nick and nick not in denied and not (semantics < 2 and ai_name)
    )
    if not any(
        p.get(k) for k in (
            "user_calls_ai", "birthday", "occupation", "location",
            "notes", "self_intro",
        )
    ) and not nick_visible and not (p.get("preferences") or p.get("commitments")):
        return ""
    lines: list[str] = ["# 用户画像（稳定事实，以本段为准；段外信息禁止编造）"]
    self_intro = str(p.get("self_intro") or "").strip()
    if self_intro:
        lines.append(f"- 用户自述（本人填写，优先采信）：{self_intro}")
    if ai_name:
        lines.append(
            f"- 用户对 AI 的称呼：{ai_name}（用户这样叫你；这是你的称呼，不是用户的名字）"
        )
    if nick_visible:
        lines.append(f"- 用户希望被称呼：{nick}")
    if p.get("birthday"):
        lines.append(f"- 生日：{p['birthday']}")
    if p.get("occupation"):
        lines.append(f"- 身份/近况：{p['occupation']}")
    if p.get("location"):
        lines.append(f"- 常驻地：{p['location']}")
    prefs = p.get("preferences") or []
    if prefs:
        lines.append("- 偏好：" + "；".join(str(x) for x in prefs[:6]))
    commits = p.get("commitments") or []
    if commits:
        lines.append("- 你们的约定：")
        for c in commits[-5:]:
            lines.append(f"  · {c}")
    if p.get("notes"):
        lines.append(f"- 备注：{p['notes']}")
    if len(lines) == 1:
        return ""
    lines.append(
        "- 硬约束：画像未写的信息**不得编造**；用户更正时以用户刚说的为准，并当作唯一真相。"
    )
    return "\n".join(lines)
def get_profile_prompt_block(session_key: str) -> str:
    try:
        sk = str(session_key or "").strip()
        return format_profile_prompt_block(
            project_profile_for(sk), denied_names=_denied_names(sk)
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("profile prompt block failed: %s", e)
        return ""
def append_chat_events(
    *,
    session_key: str,
    character_id: str = "",
    turn_id: str = "",
    reply_id: str = "",
    user_msg: str = "",
    reply: str = "",
    slots: dict[str, Any] | None = None,
) -> None:
    from shisi.agent_plane.event_ledger import (
        EVENT_ASSISTANT_REPLY,
        EVENT_PROMPT_SLOTS,
        EVENT_USER_MESSAGE,
    )
    sk = str(session_key or "").strip()
    if not sk:
        return
    ledger = get_ledger()
    try:
        if user_msg:
            ledger.append(
                session_key=sk,
                event_type=EVENT_USER_MESSAGE,
                character_id=character_id,
                turn_id=turn_id,
                reply_id=reply_id,
                actor="user",
                payload={"text": str(user_msg)[:500]},
            )
        if slots is not None:
            ledger.append(
                session_key=sk,
                event_type=EVENT_PROMPT_SLOTS,
                character_id=character_id,
                turn_id=turn_id,
                reply_id=reply_id,
                actor="system",
                payload={"slots": dict(slots)},
            )
        if reply:
            ledger.append(
                session_key=sk,
                event_type=EVENT_ASSISTANT_REPLY,
                character_id=character_id,
                turn_id=turn_id,
                reply_id=reply_id,
                actor="assistant",
                payload={"text": str(reply)[:500]},
            )
    except Exception as e:  # noqa: BLE001
        logger.debug("ledger chat events failed: %s", e)
    if user_msg:
        persist_detected_denials(sk, turn_id=str(turn_id or ""))
def append_proactive_event(
    *,
    session_key: str,
    sent: bool,
    message: str = "",
    reason: str = "",
    wait_minutes: int | None = None,
    character_id: str = "",
) -> None:
    from shisi.agent_plane.event_ledger import EVENT_PROACTIVE_SEND, EVENT_PROACTIVE_SKIP
    sk = str(session_key or "").strip()
    if not sk:
        return
    try:
        get_ledger().append(
            session_key=sk,
            event_type=EVENT_PROACTIVE_SEND if sent else EVENT_PROACTIVE_SKIP,
            character_id=character_id,
            actor="proactive_llm",
            payload={
                "message": str(message or "")[:200],
                "reason": str(reason or "")[:300],
                "wait_minutes": wait_minutes,
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("ledger proactive event failed: %s", e)
def append_memory_write_event(
    *,
    session_key: str,
    facts: list[dict[str, Any]],
    action: str = "write",
    turn_id: str = "",
    reply_id: str = "",
    character_id: str = "",
) -> None:
    from shisi.agent_plane.event_ledger import (
        EVENT_MEMORY_REINFORCE,
        EVENT_MEMORY_WRITE,
    )
    sk = str(session_key or "").strip()
    if not sk or not facts:
        return
    try:
        get_ledger().append(
            session_key=sk,
            event_type=EVENT_MEMORY_REINFORCE if action == "reinforce" else EVENT_MEMORY_WRITE,
            character_id=str(character_id or ""),
            actor="agent",
            turn_id=str(turn_id or ""),
            reply_id=str(reply_id or ""),
            payload={"facts": list(facts)[:20], "action": action},
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("ledger memory event failed: %s", e)
def append_tool_call_event(
    *,
    session_key: str,
    tool_name: str,
    call_id: str = "",
    provider: str = "",
    success: bool = True,
    error: str = "",
    turn_id: str = "",
    reply_id: str = "",
    character_id: str = "",
    args_preview: str = "",
) -> None:
    from shisi.agent_plane.event_ledger import EVENT_TOOL_CALL
    sk = str(session_key or "").strip()
    if not sk or not tool_name:
        return
    try:
        get_ledger().append(
            session_key=sk,
            event_type=EVENT_TOOL_CALL,
            character_id=str(character_id or ""),
            actor="tool_dispatch",
            turn_id=str(turn_id or ""),
            reply_id=str(reply_id or ""),
            payload={
                "tool": str(tool_name),
                "call_id": str(call_id or ""),
                "provider": str(provider or ""),
                "success": bool(success),
                "error": str(error or ""),
                "args_preview": str(args_preview or "")[:200],
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("ledger tool call event failed: %s", e)
def append_tool_result_event(
    *,
    session_key: str,
    tool_name: str,
    call_id: str = "",
    provider: str = "",
    success: bool = True,
    error: str = "",
    turn_id: str = "",
    reply_id: str = "",
    character_id: str = "",
    result_preview: str = "",
    duration_ms: float = 0.0,
) -> None:
    from shisi.agent_plane.event_ledger import EVENT_TOOL_RESULT
    sk = str(session_key or "").strip()
    if not sk or not tool_name:
        return
    try:
        get_ledger().append(
            session_key=sk,
            event_type=EVENT_TOOL_RESULT,
            character_id=str(character_id or ""),
            actor="tool_dispatch",
            turn_id=str(turn_id or ""),
            reply_id=str(reply_id or ""),
            payload={
                "tool": str(tool_name),
                "call_id": str(call_id or ""),
                "provider": str(provider or ""),
                "success": bool(success),
                "error": str(error or ""),
                "result_preview": str(result_preview or "")[:400],
                "duration_ms": round(float(duration_ms or 0.0), 3),
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("ledger tool result event failed: %s", e)
