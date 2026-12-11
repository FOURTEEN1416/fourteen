from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.auth_jwt import get_current_user, get_current_user_id, require_role
from api.database import User, WechatChannelSession, get_db
from api.deps import deps
from wechat_direct import channel_paths
from wechat_direct.connector_registry import (
    ChannelQuotaError,
    ChannelSlotError,
    get_registry,
)

logger = logging.getLogger("api.wechat_channel")
router = APIRouter(prefix="/api/wechat/channel", tags=["wechat-channel"])
admin_router = APIRouter(prefix="/api/admin/wechat", tags=["admin-wechat"])
QRCODE_EXPIRY_SECONDS = 600
_PRESENCE_HANDOFF_TIMEOUT = 40.0
class ChannelConnectRequest(BaseModel):
    slot: int | None = Field(
        default=None,
        ge=0,
        le=channel_paths.MAX_CHANNELS_PER_USER,
    )
async def _upsert_session_row(db, user_id: int, slot: int, **fields) -> None:
    result = await db.execute(
        select(WechatChannelSession).where(
            WechatChannelSession.user_id == int(user_id),
            WechatChannelSession.slot == int(slot),
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = WechatChannelSession(user_id=int(user_id), slot=int(slot))
        db.add(row)
    for k, v in fields.items():
        if hasattr(row, k):
            setattr(row, k, v)
    await db.commit()
def _safe_channel_payload(st: dict) -> dict:
    status = st.get("status") or ("connected" if st.get("connected") else "idle")
    auth_state = st.get("auth_state") or status
    needs_reauth = status == "needs_reauth" or auth_state == "needs_reauth"
    payload = {
        "connected": bool(st.get("connected")),
        "status": status,
        "auth_state": auth_state,
        "needs_reauth": needs_reauth,
        "last_error": st.get("last_error") or "",
        "reauth_required_at": st.get("reauth_required_at"),
        "reauth_attempts": int(st.get("reauth_attempts") or 0),
        "auth_failures": int(st.get("auth_failures") or 0),
        "token_window_state": st.get("token_window_state") or "",
        "bot_id": st.get("bot_id") or "",
        "owner_user_id": st.get("owner_user_id"),
        "slot": st.get("slot", 0),
        "uptime_seconds": st.get("uptime_seconds", 0),
        "messages_today": st.get("messages_today", 0),
        "reconnect_attempts": st.get("reconnect_attempts", 0),
        "last_activity": st.get("last_activity"),
        "nickname": st.get("nickname", ""),
    }
    if needs_reauth:
        payload["action"] = "reconnect"
        payload["message"] = "微信登录态已失效，请重新扫码连接（角色与记忆数据保留）"
    return payload
@router.get("")
async def get_my_channel(
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    registry = get_registry()
    primary = registry.primary_status(user_id)
    statuses = registry.status_for_user(user_id)
    for st in statuses:
        slot = int(st.get("slot", 0))
        connected = bool(st.get("connected"))
        status = "connected" if connected else (
            st.get("status") or "idle"
        )
        if status in ("waiting_qr", "scanned") and connected:
            status = "connected"
        await _upsert_session_row(
            db,
            user_id,
            slot,
            status=status,
            bot_id=str(st.get("bot_id") or ""),
        )
    channels = [_safe_channel_payload(s) for s in statuses]
    payload = {
        **_safe_channel_payload(primary),
        "channels": channels,
        "max_per_user": channel_paths.MAX_CHANNELS_PER_USER,
        "max_global": channel_paths.max_channels(),
        "message": "仅显示你自己的微信通道",
    }
    if payload.get("needs_reauth"):
        payload["message"] = "微信登录态已失效，请重新扫码连接（角色与记忆数据保留）"
    if payload.get("status") in ("waiting_qr", "scanned", "connecting"):
        from wechat_direct.wechat_connector import load_session_qrcode
        qr_ts = float(
            load_session_qrcode(user_id, int(payload.get("slot", 0)) or 0).get("timestamp") or 0
        )
        payload["is_expired"] = (time.time() - qr_ts) >= QRCODE_EXPIRY_SECONDS if qr_ts else True
    return payload
@router.post("/connect")
async def connect_my_channel(
    req: ChannelConnectRequest | None = None,
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
    user: User | None = Depends(get_current_user),
):
    slot = (req.slot if req else None)
    try:
        result = get_registry().start_login(
            user_id,
            slot=slot,
            user_manager=deps.gf,
        )
    except (ChannelQuotaError, ChannelSlotError) as e:
        raise HTTPException(status_code=429, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("启动用户通道失败 user=%s", user_id)
        raise HTTPException(status_code=500, detail=f"启动连接失败: {e}") from e
    await _upsert_session_row(
        db, user_id, result.get("slot", 0), status="waiting_qr", last_error=""
    )
    return result
@router.get("/qrcode")
async def my_qrcode(user_id: int = Security(get_current_user_id)):
    from wechat_direct.wechat_connector import load_session_qrcode
    statuses = get_registry().status_for_user(user_id)
    slot = 0
    for st in statuses:
        if st.get("status") in ("waiting_qr", "scanned") or not st.get("connected"):
            slot = int(st.get("slot", 0))
            break
    data = load_session_qrcode(user_id, slot)
    url = data.get("qrcode_url", "") or ""
    ts = float(data.get("timestamp") or 0)
    fresh = bool(url) and (time.time() - ts) < QRCODE_EXPIRY_SECONDS
    qr_image = ""
    if fresh:
        from api.qrcode_store import _generate_qr_image
        qr_image = _generate_qr_image(url) or ""
    return {
        "status": data.get("status", "idle"),
        "qrcode_url": url if fresh else "",
        "qr_image": qr_image,
        "timestamp": ts,
        "is_expired": (time.time() - ts) >= QRCODE_EXPIRY_SECONDS if ts else True,
        "owner_user_id": user_id,
        "slot": slot,
        "message": "请使用你自己的微信扫码登录" if fresh else "等待二维码生成...",
    }
@router.post("/disconnect")
async def disconnect_my_channel(
    req: ChannelConnectRequest | None = None,
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    slot = int(req.slot) if req and req.slot is not None else 0
    ok = get_registry().disconnect(user_id, slot)
    await _upsert_session_row(db, user_id, slot, status="idle", bot_id="")
    return {
        "status": "disconnected",
        "ok": ok,
        "owner_user_id": user_id,
        "slot": slot,
        "message": "已断开你的微信通道" if ok else "该槽位没有在线通道",
    }
@router.post("/reconnect")
async def reconnect_my_channel(
    req: ChannelConnectRequest | None = None,
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    slot = int(req.slot) if req and req.slot is not None else None
    slots = [slot] if slot is not None else list(range(channel_paths.MAX_CHANNELS_PER_USER))
    registry = get_registry()
    for s in slots:
        registry.disconnect(user_id, s)
        await _upsert_session_row(db, user_id, s, status="idle", bot_id="")
    deadline = time.time() + _PRESENCE_HANDOFF_TIMEOUT
    while time.time() < deadline:
        try:
            from proactive import runtime_plane
            if not any(runtime_plane.presence_live(user_id, s) for s in slots):
                break
        except Exception:  # noqa: BLE001
            break
        await asyncio.sleep(0.5)
    connect_req = ChannelConnectRequest(slot=slot)
    return await connect_my_channel(connect_req, user_id, db, user=None)
@admin_router.get("/channels")
async def admin_list_channels(
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db=Depends(get_db),
):
    result = await db.execute(select(WechatChannelSession))
    rows = result.scalars().all()
    live = {(u, s): c for u, s, c in get_registry().all()}
    items = []
    for row in rows:
        conn = live.get((row.user_id, row.slot))
        if conn is not None:
            try:
                connected = bool(conn.get_status().get("connected", True))
            except Exception:  # noqa: BLE001
                connected = bool(getattr(conn, "token", ""))
        else:
            connected = row.status == "connected"
        try:
            from wechat_direct.wechat_connector import token_window_state
            window = token_window_state(row.user_id, row.slot)
        except Exception:  # noqa: BLE001
            window = {}
        if window.get("state") == "dead":
            connected = False
        items.append(
            {
                **row.to_dict(),
                "connected": connected,
                "bot_id": getattr(conn, "bot_id", row.bot_id) if conn else row.bot_id,
                "token_window_state": window.get("state", ""),
            }
        )
    root = channel_paths.sessions_root()
    known = {(i["user_id"], i["slot"]) for i in items}
    if root.exists():
        for user_dir in root.iterdir():
            if not user_dir.is_dir() or not user_dir.name.isdigit():
                continue
            uid = int(user_dir.name)
            for slot in channel_paths.list_user_slots_with_credentials(uid):
                if (uid, slot) in known:
                    continue
                st = get_registry().primary_status(uid) if slot == 0 else {}
                items.append(
                    {
                        "user_id": uid,
                        "slot": slot,
                        "status": "connected" if st.get("connected") else "idle",
                        "bot_id": st.get("bot_id", ""),
                        "connected": bool(st.get("connected")),
                        "source": "disk",
                    }
                )
    return {
        "channels": items,
        "online": get_registry().online_count(),
        "max_global": channel_paths.max_channels(),
    }
@admin_router.post("/channels/{user_id}/{slot}/force-disconnect")
async def admin_force_disconnect(
    user_id: int,
    slot: int,
    admin: tuple[int, User] = Depends(require_role("admin")),
    db=Depends(get_db),
):
    if slot not in (0, 1):
        raise HTTPException(status_code=400, detail="slot 仅支持 0/1")
    ok = get_registry().disconnect(user_id, slot)
    await _upsert_session_row(db, user_id, slot, status="idle", bot_id="")
    from api.audit import record_operator_audit
    await record_operator_audit(
        db, admin_id=admin[0], action="channel_force_disconnect",
        target=f"user_id={user_id} slot={slot}", detail={"ok": bool(ok)},
    )
    logger.warning(
        "管理员强制断开微信通道 target_user=%s slot=%s admin=%s ok=%s",
        user_id, slot, admin[0], ok,
    )
    return {"status": "disconnected", "ok": ok, "user_id": user_id, "slot": slot}
