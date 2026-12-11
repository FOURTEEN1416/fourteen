from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from utils.project_paths import project_path

logger = logging.getLogger("proactive.runtime_plane")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_desired_state (
    owner_id   INTEGER NOT NULL,
    slot       INTEGER NOT NULL,
    desired    TEXT    NOT NULL DEFAULT 'connected',
    updated_at REAL    NOT NULL,
    PRIMARY KEY (owner_id, slot)
);
CREATE TABLE IF NOT EXISTS channel_presence (
    owner_id   INTEGER NOT NULL,
    slot       INTEGER NOT NULL,
    host_pid   TEXT    NOT NULL,
    heartbeat  REAL    NOT NULL,
    PRIMARY KEY (owner_id, slot)
);
CREATE TABLE IF NOT EXISTS outbound_commands (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT    NOT NULL,
    channel      TEXT    NOT NULL,
    session_key  TEXT    NOT NULL DEFAULT '',
    owner_id     INTEGER,
    slot         INTEGER,
    peer         TEXT    NOT NULL DEFAULT '',
    character_id TEXT    NOT NULL DEFAULT '',
    turn_id      TEXT    NOT NULL DEFAULT '',
    message      TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT 'pending',
    claimed_by   TEXT    NOT NULL DEFAULT '',
    claim_expires REAL   NOT NULL DEFAULT 0.0,
    attempts     INTEGER NOT NULL DEFAULT 0,
    fail_reason  TEXT    NOT NULL DEFAULT '',
    accepted_text TEXT   NOT NULL DEFAULT '',
    created_at   REAL    NOT NULL,
    accepted_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_outbox_claim
    ON outbound_commands (status, channel, owner_id);
CREATE TABLE IF NOT EXISTS control_commands (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT    NOT NULL,
    session_key  TEXT    NOT NULL DEFAULT '',
    payload      TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT 'pending',
    claimed_by   TEXT    NOT NULL DEFAULT '',
    claim_expires REAL   NOT NULL DEFAULT 0.0,
    attempts     INTEGER NOT NULL DEFAULT 0,
    result       TEXT    NOT NULL DEFAULT '',
    fail_reason  TEXT    NOT NULL DEFAULT '',
    created_at   REAL    NOT NULL,
    accepted_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_control_claim
    ON control_commands (status, kind);
CREATE TABLE IF NOT EXISTS inbound_seen (
    message_id   TEXT PRIMARY KEY,
    session_key  TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'claimed',
    ts           REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS followup_budget (
    session_key  TEXT NOT NULL,
    day          TEXT NOT NULL,
    used         INTEGER NOT NULL DEFAULT 0,
    updated_at   REAL NOT NULL,
    PRIMARY KEY (session_key, day)
);
CREATE TABLE IF NOT EXISTS effect_dedup (
    dedup_key    TEXT PRIMARY KEY,
    result       TEXT NOT NULL DEFAULT '',
    ts           REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runtime_beat (
    name         TEXT PRIMARY KEY,
    holder       TEXT NOT NULL,
    renewed_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS session_presence (
    session_key  TEXT PRIMARY KEY,
    host_pid     TEXT NOT NULL,
    heartbeat    REAL NOT NULL
);
"""
_db_lock = threading.Lock()
_db_path: Path | None = None
def set_db_path(path: str | Path | None) -> None:
    global _db_path
    with _db_lock:
        _db_path = Path(path) if path is not None else None
        if path is None:
            _initialized.discard(str(_default_path()))
def _default_path() -> Path:
    return project_path("data", "runtime_plane.db")
def db_path() -> Path:
    with _db_lock:
        return _db_path if _db_path is not None else _default_path()
_initialized: set[str] = set()
_init_guard = threading.Lock()
@contextlib.contextmanager
def _conn() -> Any:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    key = str(p)
    if key not in _initialized:
        with _init_guard:
            if key not in _initialized:
                raw = sqlite3.connect(str(p), timeout=30)
                try:
                    raw.executescript(_SCHEMA)
                    cols = {
                        str(row[1])
                        for row in raw.execute("PRAGMA table_info(outbound_commands)")
                    }
                    if "accepted_text" not in cols:
                        raw.execute(
                            "ALTER TABLE outbound_commands "
                            "ADD COLUMN accepted_text TEXT NOT NULL DEFAULT ''"
                        )
                    raw.commit()
                    with contextlib.suppress(sqlite3.OperationalError):
                        raw.execute("PRAGMA journal_mode=WAL")
                        raw.commit()
                finally:
                    raw.close()
                _initialized.add(key)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()
def host_id() -> str:
    return f"{os.getpid()}:{threading.get_ident():x}"
def _now() -> float:
    return time.time()
def set_desired(owner_id: int, slot: int, desired: str) -> None:
    assert desired in ("connected", "disabled"), desired
    with _conn() as conn:
        conn.execute(
            "INSERT INTO channel_desired_state (owner_id, slot, desired, updated_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(owner_id, slot) DO UPDATE SET desired=excluded.desired, "
            "updated_at=excluded.updated_at",
            (int(owner_id), int(slot), desired, _now()),
        )
        conn.commit()
def get_desired(owner_id: int, slot: int) -> str:
    with _conn() as conn:
        row = conn.execute(
            "SELECT desired FROM channel_desired_state WHERE owner_id=? AND slot=?",
            (int(owner_id), int(slot)),
        ).fetchone()
    return str(row["desired"]) if row else "connected"
PRESENCE_TTL = 90.0
def heartbeat(owner_id: int, slot: int, pid: str = "") -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO channel_presence (owner_id, slot, host_pid, heartbeat) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(owner_id, slot) DO UPDATE SET host_pid=excluded.host_pid, "
            "heartbeat=excluded.heartbeat",
            (int(owner_id), int(slot), pid or host_id(), _now()),
        )
        conn.commit()
def presence_release(owner_id: int, slot: int) -> None:
    with _conn() as conn:
        conn.execute(
            "DELETE FROM channel_presence WHERE owner_id=? AND slot=?",
            (int(owner_id), int(slot)),
        )
        conn.commit()
def presence_live(owner_id: int, slot: int, ttl: float = PRESENCE_TTL) -> bool:
    with _conn() as conn:
        row = conn.execute(
            "SELECT heartbeat FROM channel_presence WHERE owner_id=? AND slot=?",
            (int(owner_id), int(slot)),
        ).fetchone()
    return bool(row) and (_now() - float(row["heartbeat"])) < ttl
def live_slots(owner_id: int, ttl: float = PRESENCE_TTL) -> list[int]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT slot FROM channel_presence WHERE owner_id=? AND heartbeat >= ?",
            (int(owner_id), _now() - ttl),
        ).fetchall()
    return [int(r["slot"]) for r in rows]
SESSION_LEASE_TTL = 90.0
def session_touch(session_key: str, ttl: float = SESSION_LEASE_TTL) -> None:
    key = str(session_key or "").strip()
    if not key:
        return
    with _conn() as conn:
        conn.execute(
            "INSERT INTO session_presence (session_key, host_pid, heartbeat) "
            "VALUES (?, ?, ?) ON CONFLICT(session_key) DO UPDATE SET "
            "host_pid=excluded.host_pid, heartbeat=excluded.heartbeat",
            (key, host_id(), _now() + float(ttl)),
        )
        conn.commit()
def session_touch_many(
    session_keys: list[str] | set[str], ttl: float = SESSION_LEASE_TTL,
) -> int:
    keys = sorted({str(k).strip() for k in (session_keys or []) if str(k).strip()})
    if not keys:
        return 0
    expires = _now() + float(ttl)
    with _conn() as conn:
        conn.executemany(
            "INSERT INTO session_presence (session_key, host_pid, heartbeat) "
            "VALUES (?, ?, ?) ON CONFLICT(session_key) DO UPDATE SET "
            "host_pid=excluded.host_pid, heartbeat=excluded.heartbeat",
            [(key, host_id(), expires) for key in keys],
        )
        conn.commit()
    return len(keys)
def session_release(session_key: str, *, host_pid: str | None = None) -> None:
    key = str(session_key or "").strip()
    if not key:
        return
    with _conn() as conn:
        conn.execute(
            "DELETE FROM session_presence WHERE session_key=? AND host_pid=?",
            (key, host_pid or host_id()),
        )
        conn.commit()
def session_live(
    session_key: str, ttl: float = SESSION_LEASE_TTL,
) -> bool:
    key = str(session_key or "").strip()
    if not key:
        return False
    threshold = _now() - max(0.0, SESSION_LEASE_TTL - float(ttl))
    with _conn() as conn:
        row = conn.execute(
            "SELECT heartbeat FROM session_presence WHERE session_key=?",
            (key,),
        ).fetchone()
    return bool(row) and float(row["heartbeat"]) >= threshold
RUNTIME_BEAT_TTL = 900.0
def runtime_beat(name: str, holder: str = "") -> None:
    key = str(name or "").strip()
    if not key:
        raise ValueError("runtime_beat name is required")
    with _conn() as conn:
        conn.execute(
            "INSERT INTO runtime_beat (name, holder, renewed_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET holder=excluded.holder, "
            "renewed_at=excluded.renewed_at",
            (key, holder or host_id(), _now()),
        )
        conn.commit()
def _beat_view(row: Any, ttl: float) -> dict[str, Any]:
    age = _now() - float(row["renewed_at"])
    return {
        "name": str(row["name"]),
        "holder": str(row["holder"]),
        "age_seconds": age,
        "alive": age < ttl,
    }
def runtime_status(name: str = "scheduler", ttl: float = RUNTIME_BEAT_TTL) -> dict[str, Any]:
    with _conn() as conn:
        row = conn.execute(
            "SELECT name, holder, renewed_at FROM runtime_beat WHERE name=?",
            (str(name or "").strip(),),
        ).fetchone()
    if row is None:
        return {"name": str(name or ""), "holder": "", "age_seconds": None, "alive": False}
    return _beat_view(row, ttl)
def runtime_beats(ttl: float = RUNTIME_BEAT_TTL) -> list[dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT name, holder, renewed_at FROM runtime_beat ORDER BY name"
        ).fetchall()
    return [_beat_view(r, ttl) for r in rows]
CLAIM_TTL = 60.0
PENDING_EXPIRE = 3600.0
def enqueue_send(
    *,
    kind: str,
    channel: str,
    session_key: str = "",
    owner_id: int | None = None,
    slot: int | None = None,
    peer: str = "",
    character_id: str = "",
    turn_id: str = "",
    message: str = "",
) -> int:
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO outbound_commands (kind, channel, session_key, owner_id, "
            "slot, peer, character_id, turn_id, message, status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'pending',?)",
            (kind, channel, session_key,
             None if owner_id is None else int(owner_id),
             None if slot is None else int(slot),
             peer, character_id, turn_id, message, _now()),
        )
        conn.commit()
        return int(cur.lastrowid)
def _reap_expired(conn: sqlite3.Connection, table: str) -> None:
    conn.execute(
        f"UPDATE {table} SET status='pending', claimed_by='', claim_expires=0, "
        "attempts=attempts+1 WHERE status='claimed' AND claim_expires < ?",
        (_now(),),
    )
    conn.execute(
        f"UPDATE {table} SET status='failed', fail_reason='expired_unclaimed' "
        "WHERE status='pending' AND created_at < ?",
        (_now() - PENDING_EXPIRE,),
    )
def claim_next_send(
    *, channel: str, owner_id: int | None = None, slot: int | None = None,
) -> dict[str, Any] | None:
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _reap_expired(conn, "outbound_commands")
        where = ["o.status='pending'", "o.channel=?"]
        params: list[Any] = [channel]
        if owner_id is not None or slot is not None:
            conds = []
            if owner_id is not None:
                conds.append("(o.owner_id=? AND (o.slot IS NULL OR o.slot=?))")
                params.extend([int(owner_id), None if slot is None else int(slot)])
            if slot is not None and owner_id is None:
                conds.append("o.slot=?")
                params.append(int(slot))
            where.append("(" + " OR ".join(conds) + ")")
        where.append(
            "NOT EXISTS ("
            " SELECT 1 FROM outbound_commands p"
            " WHERE p.status='claimed' AND p.id<>o.id"
            "   AND p.session_key=o.session_key AND o.session_key<>''"
            ")"
        )
        row = conn.execute(
            f"SELECT o.id FROM outbound_commands o WHERE {' AND '.join(where)} "
            "ORDER BY o.id ASC LIMIT 1",
            params,
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        cid = int(row["id"])
        cur = conn.execute(
            "UPDATE outbound_commands SET status='claimed', claimed_by=?, "
            "claim_expires=?, attempts=attempts+1 "
            "WHERE id=? AND status='pending'",
            (host_id(), _now() + CLAIM_TTL, cid),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
        full = conn.execute(
            "SELECT * FROM outbound_commands WHERE id=?", (cid,)
        ).fetchone()
        return dict(full) if full else None
def complete_send(
    cmd_id: int, *, ok: bool, reason: str = "", slot: int | None = None,
    accepted_text: str = "", claimed_by: str | None = None,
) -> bool:
    holder = host_id() if claimed_by is None else str(claimed_by)
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE outbound_commands SET status=?, fail_reason=?, accepted_at=?, "
            "accepted_text=?, slot=COALESCE(?, slot) "
            "WHERE id=? AND status='claimed' AND claimed_by=?",
            ("accepted" if ok else "failed", reason[:300], _now(),
             str(accepted_text or "")[:4000],
             None if slot is None else int(slot), int(cmd_id), holder),
        )
        conn.commit()
        return cur.rowcount == 1
def renew_claim(
    cmd_id: int, *, ttl: float = CLAIM_TTL, claimed_by: str | None = None,
) -> bool:
    holder = host_id() if claimed_by is None else str(claimed_by)
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE outbound_commands SET claim_expires=? "
            "WHERE id=? AND status='claimed' AND claimed_by=?",
            (_now() + float(ttl), int(cmd_id), holder),
        )
        conn.commit()
        return cur.rowcount == 1
def cancel_send_pending(cmd_id: int, *, reason: str = "producer_timeout") -> bool:
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE outbound_commands SET status='failed', fail_reason=? "
            "WHERE id=? AND status='pending'",
            (reason[:300], int(cmd_id)),
        )
        conn.commit()
        return cur.rowcount == 1
def send_status(cmd_id: int) -> dict[str, Any] | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM outbound_commands WHERE id=?", (int(cmd_id),)
        ).fetchone()
    return dict(row) if row else None
def wait_for_receipt(cmd_id: int, timeout: float = 30.0, poll: float = 0.2) -> dict[str, Any] | None:
    deadline = _now() + timeout
    last: dict[str, Any] | None = None
    while _now() < deadline:
        last = send_status(cmd_id)
        if last and last.get("status") in ("accepted", "failed"):
            return last
        time.sleep(poll)
    return last
REQUEUE_MAX_ATTEMPTS = 10
REQUEUE_MAX_ATTEMPTS_REMINDER = 40
RECEIPT_WAIT_DEFAULT = 30.0
def requeue_send(cmd_id: int, *, reason: str = "") -> bool:
    with _conn() as conn:
        row = conn.execute(
            "SELECT kind FROM outbound_commands WHERE id=?", (int(cmd_id),)
        ).fetchone()
        limit = (
            REQUEUE_MAX_ATTEMPTS_REMINDER
            if row is not None and str(row["kind"]) == "reminder"
            else REQUEUE_MAX_ATTEMPTS
        )
        cur = conn.execute(
            "UPDATE outbound_commands SET status='pending', claimed_by='', "
            "claim_expires=0, fail_reason=? WHERE id=? AND status='claimed' "
            "AND attempts < ?",
            (reason[:300], int(cmd_id), limit),
        )
        if cur.rowcount == 1:
            conn.commit()
            return True
        conn.execute(
            "UPDATE outbound_commands SET status='failed', "
            "fail_reason='requeue_limit' WHERE id=? AND status='claimed'",
            (int(cmd_id),),
        )
        conn.commit()
        return False
def enqueue_and_wait_text(
    *,
    kind: str,
    channel: str,
    session_key: str = "",
    owner_id: int | None = None,
    slot: int | None = None,
    peer: str = "",
    character_id: str = "",
    turn_id: str = "",
    message: str = "",
    timeout: float = RECEIPT_WAIT_DEFAULT,
) -> tuple[bool, str, int, str]:
    cid = enqueue_send(
        kind=kind, channel=channel, session_key=session_key, owner_id=owner_id,
        slot=slot, peer=peer, character_id=character_id, turn_id=turn_id,
        message=message,
    )
    try:
        row = wait_for_receipt(cid, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return False, f"unconfirmed_wait_error({type(e).__name__})", cid, ""
    status = str((row or {}).get("status") or "")
    reason = str((row or {}).get("fail_reason") or "")
    accepted_text = str((row or {}).get("accepted_text") or "")
    if status == "accepted":
        return True, reason or "accepted", cid, accepted_text
    if status == "failed":
        return False, reason or "failed", cid, accepted_text
    return False, f"unconfirmed_timeout(status={status or 'pending'})", cid, accepted_text
def enqueue_and_wait(
    *,
    kind: str,
    channel: str,
    session_key: str = "",
    owner_id: int | None = None,
    slot: int | None = None,
    peer: str = "",
    character_id: str = "",
    turn_id: str = "",
    message: str = "",
    timeout: float = RECEIPT_WAIT_DEFAULT,
) -> tuple[bool, str, int]:
    ok, reason, cid, _accepted_text = enqueue_and_wait_text(
        kind=kind, channel=channel, session_key=session_key, owner_id=owner_id,
        slot=slot, peer=peer, character_id=character_id, turn_id=turn_id,
        message=message, timeout=timeout,
    )
    return ok, reason, cid
async def drain_once_async(
    *,
    channel: str,
    send_async,
    owner_id: int | None = None,
    slot: int | None = None,
    batch: int = 4,
) -> int:
    accepted = 0
    for _ in range(max(1, int(batch))):
        row = await asyncio.to_thread(
            claim_next_send, channel=channel, owner_id=owner_id, slot=slot,
        )
        if not row:
            break
        cid = int(row["id"])
        sk = str(row.get("session_key") or "")
        text = str(row.get("message") or "")
        if not sk or not text:
            await asyncio.to_thread(
                complete_send, cid, ok=False, reason="invalid_payload",
                claimed_by=str(row.get("claimed_by") or ""),
            )
            continue
        try:
            delivered = int(await send_async(sk, text))
        except Exception as e:  # noqa: BLE001
            await asyncio.to_thread(
                complete_send, cid, ok=False,
                reason=f"send_error:{type(e).__name__}"[:300],
                claimed_by=str(row.get("claimed_by") or ""),
            )
            continue
        if delivered > 0:
            await asyncio.to_thread(
                complete_send, cid, ok=True, reason=f"delivered={delivered}",
                claimed_by=str(row.get("claimed_by") or ""),
            )
            accepted += 1
        else:
            await asyncio.to_thread(
                requeue_send, cid, reason="no_local_connection",
            )
    return accepted
def recent_sends_for_session(
    session_key: str, character_id: str = "", limit: int = 20
) -> list[dict[str, Any]]:
    sk = str(session_key or "").strip()
    if not sk:
        return []
    cid = str(character_id or "").strip()
    with _conn() as conn:
        if cid:
            rows = conn.execute(
                "SELECT * FROM outbound_commands WHERE session_key = ? AND character_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (sk, cid, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM outbound_commands WHERE session_key = ? "
                "ORDER BY id DESC LIMIT ?",
                (sk, int(limit)),
            ).fetchall()
    return [dict(r) for r in rows]
def recent_sends(kind_prefix: str = "", limit: int = 50) -> list[dict[str, Any]]:
    with _conn() as conn:
        if kind_prefix:
            rows = conn.execute(
                "SELECT * FROM outbound_commands WHERE kind LIKE ? "
                "ORDER BY id DESC LIMIT ?",
                (kind_prefix + "%", int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM outbound_commands ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    return [dict(r) for r in rows]
def enqueue_control(kind: str, session_key: str = "", payload: str = "") -> int:
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO control_commands (kind, session_key, payload, status, created_at) "
            "VALUES (?,?,?,?,?)",
            (kind, session_key, payload, "pending", _now()),
        )
        conn.commit()
        return int(cur.lastrowid)
def claim_next_control(kind: str) -> dict[str, Any] | None:
    with _conn() as conn:
        _reap_expired(conn, "control_commands")
        row = conn.execute(
            "SELECT id FROM control_commands WHERE status='pending' AND kind=? "
            "ORDER BY id ASC LIMIT 1",
            (kind,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        cid = int(row["id"])
        cur = conn.execute(
            "UPDATE control_commands SET status='claimed', claimed_by=?, "
            "claim_expires=?, attempts=attempts+1 WHERE id=? AND status='pending'",
            (host_id(), _now() + max(CLAIM_TTL, 120.0), cid),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
        full = conn.execute("SELECT * FROM control_commands WHERE id=?", (cid,)).fetchone()
        return dict(full) if full else None
def complete_control(cmd_id: int, *, ok: bool, result: str = "", reason: str = "") -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE control_commands SET status=?, result=?, fail_reason=?, accepted_at=? "
            "WHERE id=?",
            ("accepted" if ok else "failed", result[:2000], reason[:300], _now(), int(cmd_id)),
        )
        conn.commit()
def control_status(cmd_id: int) -> dict[str, Any] | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM control_commands WHERE id=?", (int(cmd_id),)).fetchone()
    return dict(row) if row else None
def wait_for_control(
    cmd_id: int, timeout: float = 90.0, poll: float = 0.3,
) -> dict[str, Any] | None:
    deadline = _now() + timeout
    last: dict[str, Any] | None = None
    while _now() < deadline:
        last = control_status(cmd_id)
        if last and last.get("status") in ("accepted", "failed"):
            return last
        time.sleep(poll)
    return last
def inbound_claim(message_id: str, session_key: str = "") -> bool:
    mid = str(message_id or "").strip()
    if not mid:
        return True
    with _conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO inbound_seen (message_id, session_key, status, ts) "
            "VALUES (?,?,'claimed',?)",
            (mid, session_key, _now()),
        )
        conn.commit()
        if cur.rowcount == 1:
            return True
        row = conn.execute(
            "SELECT status, ts FROM inbound_seen WHERE message_id=?", (mid,)
        ).fetchone()
        if row and row["status"] == "claimed" and (_now() - float(row["ts"])) > CLAIM_TTL:
            conn.execute(
                "UPDATE inbound_seen SET status='claimed', ts=? WHERE message_id=? "
                "AND status='claimed'",
                (_now(), mid),
            )
            conn.commit()
            return True
        return False
def inbound_done(message_id: str) -> None:
    mid = str(message_id or "").strip()
    if not mid:
        return
    with _conn() as conn:
        conn.execute(
            "UPDATE inbound_seen SET status='done', ts=? WHERE message_id=?",
            (_now(), mid),
        )
        conn.commit()
def inbound_release(message_id: str) -> None:
    mid = str(message_id or "").strip()
    if not mid:
        return
    with _conn() as conn:
        conn.execute("DELETE FROM inbound_seen WHERE message_id=? AND status='claimed'", (mid,))
        conn.commit()
def inbound_seen(message_id: str) -> bool:
    mid = str(message_id or "").strip()
    if not mid:
        return False
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM inbound_seen WHERE message_id=?", (mid,)
        ).fetchone()
    return row is not None
def followup_used(session_key: str, day: str) -> int:
    with _conn() as conn:
        row = conn.execute(
            "SELECT used FROM followup_budget WHERE session_key=? AND day=?",
            (session_key, day),
        ).fetchone()
    return int(row["used"]) if row else 0
def followup_spend(session_key: str, day: str) -> int:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO followup_budget (session_key, day, used, updated_at) "
            "VALUES (?,?,1,?) ON CONFLICT(session_key, day) DO UPDATE SET "
            "used=used+1, updated_at=excluded.updated_at",
            (session_key, day, _now()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT used FROM followup_budget WHERE session_key=? AND day=?",
            (session_key, day),
        ).fetchone()
    return int(row["used"]) if row else 1
def effect_once(dedup_key: str, producer) -> tuple[bool, Any]:
    key = str(dedup_key or "").strip()
    if not key:
        return True, producer()
    with _conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO effect_dedup (dedup_key, result, ts) VALUES (?,'',?)",
            (key, _now()),
        )
        conn.commit()
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT result FROM effect_dedup WHERE dedup_key=?", (key,)
            ).fetchone()
            return False, (row["result"] if row and row["result"] else None)
    try:
        value = producer()
    except Exception:
        with _conn() as conn:
            conn.execute(
                "DELETE FROM effect_dedup WHERE dedup_key=? AND result=''", (key,)
            )
            conn.commit()
        raise
    with _conn() as conn:
        conn.execute(
            "UPDATE effect_dedup SET result=? WHERE dedup_key=?", (str(value), key)
        )
        conn.commit()
    return True, value
def _owner_scope_clause(
    column: str, owner_id: int,
) -> tuple[str, list[Any]]:
    return f"({column}=? OR {column} LIKE ?)", [int(owner_id), f"{int(owner_id)}:%"]
def purge_owner(
    owner_id: int, session_keys: list[str] | None = None,
) -> dict[str, int]:
    uid = int(owner_id)
    keys = sorted({str(k).strip() for k in (session_keys or []) if str(k).strip()})
    counts: dict[str, int] = {}
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in ("channel_desired_state", "channel_presence"):
                cur = conn.execute(
                    f"DELETE FROM {table} WHERE owner_id=?", (uid,)
                )
                counts[table] = int(cur.rowcount or 0)
            for table in (
                "outbound_commands", "control_commands", "inbound_seen",
                "followup_budget", "session_presence",
            ):
                where, params = _owner_scope_clause("session_key", uid)
                if table == "outbound_commands":
                    where = "(owner_id=? OR session_key LIKE ?)"
                    params = [uid, f"{uid}:%"]
                cur = conn.execute(f"DELETE FROM {table} WHERE {where}", tuple(params))
                counts[table] = int(cur.rowcount or 0)
            conds = ["dedup_key LIKE ?"]
            params: list[Any] = [f"%:{uid}:%"]
            if keys:
                conds.extend("dedup_key LIKE ?" for _ in keys)
                params.extend(f"%:{key}:%" for key in keys)
            cur = conn.execute(
                f"DELETE FROM effect_dedup WHERE {' OR '.join(conds)}", tuple(params)
            )
            counts["effect_dedup"] = int(cur.rowcount or 0)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return counts
def count_owner(
    owner_id: int, session_keys: list[str] | None = None,
) -> int:
    uid = int(owner_id)
    keys = sorted({str(k).strip() for k in (session_keys or []) if str(k).strip()})
    total = 0
    with _conn() as conn:
        for table in ("channel_desired_state", "channel_presence"):
            row = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE owner_id=?", (uid,)
            ).fetchone()
            total += int(row[0] or 0) if row else 0
        for table in (
            "outbound_commands", "control_commands", "inbound_seen",
            "followup_budget", "session_presence",
        ):
            if table == "outbound_commands":
                row = conn.execute(
                    "SELECT COUNT(*) FROM outbound_commands "
                    "WHERE owner_id=? OR session_key LIKE ?",
                    (uid, f"{uid}:%"),
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE session_key LIKE ?",
                    (f"{uid}:%",),
                ).fetchone()
            total += int(row[0] or 0) if row else 0
        conds = ["dedup_key LIKE ?"]
        params: list[Any] = [f"%:{uid}:%"]
        if keys:
            conds.extend("dedup_key LIKE ?" for _ in keys)
            params.extend(f"%:{key}:%" for key in keys)
        row = conn.execute(
            f"SELECT COUNT(*) FROM effect_dedup WHERE {' OR '.join(conds)}",
            tuple(params),
        ).fetchone()
        total += int(row[0] or 0) if row else 0
    return total
