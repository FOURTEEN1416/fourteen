from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from utils import session_key as session_key_mod
from utils.local_time import now_utc_naive
from utils.project_paths import project_path, resolve_project_path

logger = logging.getLogger("proactive.target_eligibility")
_STRONG_TEST_PREFIX_RE = re.compile(
    r"^(?:wbtest|e2etest|smoke)(?=$|[-_#.]|\d)", re.IGNORECASE
)
_WEAK_TEST_PREFIX_RE = re.compile(
    r"^(?:test|qa|e2e)(?=$|[-_#.])", re.IGNORECASE
)
_RESERVED_TEST_DOMAINS = frozenset({"test.local", "example.test", "test.invalid"})
WEB_RECENT_INBOUND_MINUTES = 30.0
_CACHE_TTL_SECONDS = 30.0
_cache_lock = threading.Lock()
_account_cache: dict[tuple[str, int], tuple[float, AccountInfo | None]] = {}
@dataclass(frozen=True)
class AccountInfo:
    exists: bool
    last_login_at: str = ""
    has_binding: bool = False
    username: str = ""
    email: str = ""
    @property
    def has_strong_test_marker(self) -> bool:
        user = str(self.username or "").strip()
        strong_mail, _ = _email_test_marker(self.email)
        return bool(user and _STRONG_TEST_PREFIX_RE.match(user)) or strong_mail
    @property
    def has_weak_test_marker(self) -> bool:
        user = str(self.username or "").strip()
        _, weak_mail = _email_test_marker(self.email)
        return bool(user and _WEAK_TEST_PREFIX_RE.match(user)) or weak_mail
    @property
    def is_test_account(self) -> bool:
        return self.has_strong_test_marker or self.has_weak_test_marker
def clear_cache() -> None:
    with _cache_lock:
        _account_cache.clear()
def _namespace_candidates(raw: str) -> set[str]:
    candidates: set[str] = {raw}
    try:
        parsed = session_key_mod.parse(raw)
        candidates.add(parsed.peer)
        candidates.update(part for part in parsed.peer.split(":") if part)
    except Exception:  # noqa: BLE001 —— 解析失败只按原串判断
        pass
    candidates.update(part for part in raw.split(":") if part)
    return {str(c).strip() for c in candidates if str(c).strip()}
def is_strong_test_marker(value: str) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    return any(
        _STRONG_TEST_PREFIX_RE.match(c) for c in _namespace_candidates(raw)
    )
def is_weak_test_marker(value: str) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    return any(
        _WEAK_TEST_PREFIX_RE.match(c) for c in _namespace_candidates(raw)
    )
def is_test_namespace(value: str) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    candidates = _namespace_candidates(raw)
    return any(
        _STRONG_TEST_PREFIX_RE.match(c) or _WEAK_TEST_PREFIX_RE.match(c)
        for c in candidates
    )
def _email_test_marker(email: str) -> tuple[bool, bool]:
    mail = str(email or "").strip().lower()
    if "@" not in mail:
        return False, False
    local, _, domain = mail.partition("@")
    strong = bool(local and _STRONG_TEST_PREFIX_RE.match(local)) or (
        domain in _RESERVED_TEST_DOMAINS
    )
    weak = bool(local and _WEAK_TEST_PREFIX_RE.match(local)) or domain.startswith(
        ("test.", "e2e.", "qa.")
    )
    return strong, weak
def is_test_account(username: str, email: str = "") -> bool:
    user = str(username or "").strip()
    strong_mail, weak_mail = _email_test_marker(email)
    if strong_mail or weak_mail:
        return True
    return bool(
        user
        and (
            _STRONG_TEST_PREFIX_RE.match(user) or _WEAK_TEST_PREFIX_RE.match(user)
        )
    )
def _sqlite_path_from_url(url: str) -> Path | None:
    raw = str(url or "").strip()
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if raw.startswith(prefix):
            path = raw[len(prefix):].split("?", 1)[0]
            if path.startswith("/") and not Path(path).exists() and ":" in path[:3]:
                path = path.lstrip("/")
            return resolve_project_path(path)
    return None
def default_users_db() -> Path | None:
    url = os.environ.get("APP_DATABASE_URL", "").strip() or os.environ.get(
        "DATABASE_URL", ""
    ).strip()
    if url:
        return _sqlite_path_from_url(url)
    return project_path("data", "users.db")
def default_memory_db() -> Path | None:
    try:
        from shisi.memory.legacy import structured_memory as sm_mod
        return Path(sm_mod.default_db_path())
    except Exception:  # noqa: BLE001
        return project_path("data", "sqlite.db")
def _connect_ro(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None
def _read_account(uid: int, users_db: Path | None) -> AccountInfo | None:
    path = users_db if users_db is not None else default_users_db()
    if path is None:
        return None
    cache_key = (str(path), int(uid))
    now = time.time()
    with _cache_lock:
        cached = _account_cache.get(cache_key)
    if cached is not None and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    conn = _connect_ro(path)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT id, username, email, last_login_at FROM users WHERE id=?",
            (int(uid),),
        ).fetchone()
        if row is None:
            info = AccountInfo(exists=False)
        else:
            try:
                binding = conn.execute(
                    "SELECT COUNT(*) FROM wechat_bindings WHERE user_id=?",
                    (int(uid),),
                ).fetchone()
                has_binding = bool(binding and int(binding[0] or 0) > 0)
            except sqlite3.Error:
                has_binding = False
            info = AccountInfo(
                exists=True,
                last_login_at=str(row["last_login_at"] or ""),
                has_binding=has_binding,
                username=str(row["username"] or ""),
                email=str(row["email"] or ""),
            )
    except sqlite3.Error as exc:
        logger.debug("资格门读 users 失败（fail-open）: %s", exc)
        return None
    finally:
        conn.close()
    with _cache_lock:
        _account_cache[cache_key] = (now, info)
    return info
def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt
def _recent_inbound(
    session_key: str, memory_db: Path | None, now: datetime, minutes: float,
) -> bool:
    path = memory_db if memory_db is not None else default_memory_db()
    if path is None:
        return False
    conn = _connect_ro(path)
    if conn is None:
        return False
    try:
        row = conn.execute(
            "SELECT MAX(created_at) FROM chat_history "
            "WHERE session_id=? AND role='user'",
            (str(session_key),),
        ).fetchone()
        latest = _parse_dt(row[0] if row else "")
    except sqlite3.Error as exc:
        logger.debug("资格门读 chat_history 失败（按无入站处理）: %s", exc)
        return False
    finally:
        conn.close()
    if latest is None:
        return False
    delta = (now - latest).total_seconds()
    return -300.0 <= delta <= float(minutes) * 60.0
def _web_lease_live(session_key: str) -> bool:
    try:
        from proactive import runtime_plane
        return bool(runtime_plane.session_live(session_key))
    except Exception:  # noqa: BLE001
        return False
def skip_reason(
    session_key: str,
    *,
    users_db: Path | None = None,
    memory_db: Path | None = None,
    now: datetime | None = None,
    recent_minutes: float = WEB_RECENT_INBOUND_MINUTES,
) -> str:
    key = str(session_key or "").strip()
    if not key:
        return "invalid_session_key"
    uid = session_key_mod.owner_of(key)
    if uid is None:
        return "invalid_session_key"
    if is_test_namespace(key):
        return "test_namespace"
    account = _read_account(int(uid), users_db)
    if account is None:
        return ""
    if not account.exists or not account.last_login_at:
        return "never_logged_in"
    if account.has_strong_test_marker:
        return "test_namespace"
    if session_key_mod.is_wechat_key(key):
        if not account.has_binding:
            return "wechat_unbound"
        return ""
    moment = now if now is not None else now_utc_naive()
    if getattr(moment, "tzinfo", None) is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    live = _web_lease_live(key)
    recent = _recent_inbound(key, memory_db, moment, recent_minutes)
    if live or recent:
        return ""
    if account.has_weak_test_marker:
        return "test_namespace"
    if not account.has_binding:
        return "web_unbound_idle"
    return "web_session_idle"
