from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("wechat_direct.binding_sync")
DEFAULT_CHARACTER_ID = "default"
ACTION_INSERT = "insert"
ACTION_UPDATE = "update"
ACTION_NOOP = "noop"
ACTION_CONFLICT = "conflict"
ACTION_SKIP = "skip"
ACTION_ERROR = "error"
def users_db_path() -> Path | None:
    try:
        from user_scheduler import UserManager
        return UserManager._resolve_users_db_path()
    except Exception as exc:  # noqa: BLE001
        logger.warning("解析 users.db 路径失败：%s", exc)
        return None
def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    return conn
def _connect_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=5.0
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn
def _utc_stamp() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
def _normalize_character_id(character_id: str | None) -> str:
    return str(character_id or "").strip() or DEFAULT_CHARACTER_ID
def active_character_id(conn: sqlite3.Connection, user_id: int) -> str:
    try:
        row = conn.execute(
            "SELECT character_id FROM user_active_characters WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    except sqlite3.Error as exc:
        logger.debug("读取用户激活角色失败 user=%s: %s", user_id, exc)
        return DEFAULT_CHARACTER_ID
    return _normalize_character_id(row["character_id"] if row else "")
def upsert_binding(
    conn: sqlite3.Connection,
    user_id: int,
    wxid: str,
    character_card_id: str,
) -> str:
    uid = int(user_id or 0)
    peer = str(wxid or "").strip()
    cid = _normalize_character_id(character_card_id)
    if uid <= 0 or not peer:
        return ACTION_SKIP
    row = conn.execute(
        "SELECT id, user_id, character_card_id FROM wechat_bindings WHERE wxid = ?",
        (peer,),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO wechat_bindings "
            "(user_id, wxid, nickname, avatar, character_card_id, bound_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (uid, peer, "", "", cid, _utc_stamp()),
        )
        return ACTION_INSERT
    prev_uid = int(row["user_id"] or 0)
    prev_cid = _normalize_character_id(row["character_card_id"])
    if prev_uid == uid and prev_cid == cid:
        return ACTION_NOOP
    conn.execute(
        "UPDATE wechat_bindings SET user_id = ?, character_card_id = ? WHERE wxid = ?",
        (uid, cid, peer),
    )
    return ACTION_UPDATE
def sync_login_binding(owner_user_id: int | None, scanner_wxid: str) -> str:
    uid = int(owner_user_id or 0)
    peer = str(scanner_wxid or "").strip()
    if uid <= 0 or not peer:
        logger.warning(
            "扫码登录补写绑定跳过：owner=%r scanner_wxid 为空或非法", owner_user_id
        )
        return ACTION_SKIP
    db_path = users_db_path()
    if db_path is None:
        logger.warning("扫码登录补写绑定跳过：非 SQLite 部署 user=%s", uid)
        return ACTION_SKIP
    if not Path(db_path).exists():
        logger.warning("扫码登录补写绑定跳过：users.db 不存在 user=%s", uid)
        return ACTION_SKIP
    try:
        with closing(_connect(Path(db_path))) as conn:
            cid = active_character_id(conn, uid)
            action = upsert_binding(conn, uid, peer, cid)
            conn.commit()
    except sqlite3.Error as exc:
        logger.warning(
            "扫码登录补写绑定失败（不影响登录）user=%s: %s", uid, exc
        )
        return ACTION_ERROR
    logger.info(
        "扫码登录补写绑定 action=%s user=%s char=%s", action, uid, cid
    )
    return action
@dataclass(frozen=True)
class BindingPlan:
    user_id: int
    wxid: str
    character_card_id: str
    action: str
    previous_user_id: int | None = None
    previous_character_card_id: str = ""
    @property
    def writable(self) -> bool:
        return self.action in (ACTION_INSERT, ACTION_UPDATE)
def plan_bindings(
    scanner_ids_by_user: dict[int, list[str]],
    active_character_by_user: dict[int, str],
    existing_by_wxid: dict[str, tuple[int, str]],
) -> list[BindingPlan]:
    plans: list[BindingPlan] = []
    claimed: dict[str, int] = {}
    normalized: dict[int, list[str]] = {}
    for raw_uid, raw_ids in scanner_ids_by_user.items():
        uid = int(raw_uid)
        bucket = normalized.setdefault(uid, [])
        for raw in raw_ids or []:
            peer = str(raw or "").strip()
            if peer and peer not in bucket:
                bucket.append(peer)
    for uid in sorted(normalized):
        wxids = normalized[uid]
        cid = _normalize_character_id(active_character_by_user.get(uid, ""))
        for peer in wxids:
            owner = claimed.get(peer)
            if owner is not None and owner != uid:
                plans.append(
                    BindingPlan(
                        user_id=uid,
                        wxid=peer,
                        character_card_id=cid,
                        action=ACTION_CONFLICT,
                    )
                )
                continue
            claimed[peer] = uid
            existing = existing_by_wxid.get(peer)
            if existing is None:
                plans.append(
                    BindingPlan(
                        user_id=uid,
                        wxid=peer,
                        character_card_id=cid,
                        action=ACTION_INSERT,
                    )
                )
                continue
            prev_uid, prev_cid = int(existing[0]), _normalize_character_id(existing[1])
            if prev_uid == uid and prev_cid == cid:
                plans.append(
                    BindingPlan(
                        user_id=uid,
                        wxid=peer,
                        character_card_id=cid,
                        action=ACTION_NOOP,
                        previous_user_id=prev_uid,
                        previous_character_card_id=prev_cid,
                    )
                )
            else:
                plans.append(
                    BindingPlan(
                        user_id=uid,
                        wxid=peer,
                        character_card_id=cid,
                        action=ACTION_UPDATE,
                        previous_user_id=prev_uid,
                        previous_character_card_id=prev_cid,
                    )
                )
    return plans
def read_existing_bindings(db_path: Path) -> dict[str, tuple[int, str]]:
    path = Path(db_path)
    if not path.exists():
        return {}
    rows: dict[str, tuple[int, str]] = {}
    with closing(_connect_ro(path)) as conn:
        try:
            for row in conn.execute(
                "SELECT wxid, user_id, "
                "COALESCE(character_card_id, 'default') AS character_card_id "
                "FROM wechat_bindings WHERE wxid IS NOT NULL AND wxid != ''"
            ):
                peer = str(row["wxid"] or "").strip()
                if peer:
                    rows[peer] = (
                        int(row["user_id"] or 0),
                        _normalize_character_id(row["character_card_id"]),
                    )
        except sqlite3.Error as exc:
            logger.warning("读取现有绑定失败（按空处理）: %s", exc)
    return rows
def read_active_characters(db_path: Path) -> dict[int, str]:
    path = Path(db_path)
    if not path.exists():
        return {}
    rows: dict[int, str] = {}
    with closing(_connect_ro(path)) as conn:
        try:
            for row in conn.execute(
                "SELECT user_id, character_id FROM user_active_characters"
            ):
                rows[int(row["user_id"] or 0)] = _normalize_character_id(
                    row["character_id"]
                )
        except sqlite3.Error as exc:
            logger.warning("读取用户激活角色失败（按空处理）: %s", exc)
    return rows
def apply_plan(db_path: Path, plans: list[BindingPlan]) -> dict[str, int]:
    counts: dict[str, int] = {}
    writable = [p for p in plans if p.writable]
    if not writable:
        return counts
    with closing(_connect(Path(db_path))) as conn:
        for plan in writable:
            action = upsert_binding(conn, plan.user_id, plan.wxid, plan.character_card_id)
            counts[action] = counts.get(action, 0) + 1
        conn.commit()
    return counts
