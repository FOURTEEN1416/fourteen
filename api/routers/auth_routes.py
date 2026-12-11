from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import (
    auth_assert_account_unlocked,
    auth_rate_limit_ip,
    auth_rate_limit_register,
    auth_record_failure,
    auth_record_success,
)
from api.auth_jwt import (
    REFRESH_TOKEN_EXPIRE_DAYS,
    bump_token_version,
    create_access_token,
    create_refresh_token,
    get_current_user_id,
    hash_password,
    hash_refresh_token,
    require_role,
    token_claims,
    verify_password,
    verify_token,
)
from api.consent import (
    CURRENT_AGREEMENT_VERSION,
    consent_state_of,
    has_consented,
    latest_consent,
    record_consent,
    withdraw_consent,
)
from api.database import User, UserSession, get_db
from api.password_policy import PasswordStr, ensure_password_strength
from api.routers.character_template_routes import provision_initial_character
from utils.local_time import to_api_utc

logger = logging.getLogger("auth_routes")
router = APIRouter(prefix="/api/auth", tags=["auth"])
class RegisterRequest(BaseModel):
    email: str = Field(..., max_length=255, examples=["user@example.com"])
    username: str = Field(..., min_length=2, max_length=100, examples=["demo"])
    password: PasswordStr = Field(..., examples=["password123"])
    display_name: str = Field("", max_length=255)
class LoginRequest(BaseModel):
    login: str = Field(..., examples=["user@example.com", "demo"])
    password: str = Field(..., examples=["password123"])
class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: dict
    needs_consent: bool = False
    agreement_version: str = CURRENT_AGREEMENT_VERSION
    initial_character: dict | None = None
class RefreshRequest(BaseModel):
    refresh_token: str = ""
class LogoutRequest(BaseModel):
    refresh_token: str = ""
class ConsentRequest(BaseModel):
    agreement_version: str = Field(..., examples=["1.0.0"])
class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128, examples=["oldPass123"])
    new_password: PasswordStr = Field(..., examples=["newPass456"])
class AdminResetPasswordRequest(BaseModel):
    new_password: PasswordStr = Field(..., examples=["resetPass789"])
def _set_refresh_cookie(response: Response, refresh_token: str, request: Request) -> None:
    secure = request.url.scheme == "https"
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        path="/api/auth",
    )
def _get_refresh_token(request: Request, body_token: str) -> str:
    if body_token:
        return body_token
    cookie_token = request.cookies.get("refresh_token", "")
    if cookie_token:
        return cookie_token
    return ""
@router.post("/register", response_model=TokenResponse)
async def register(
    req: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    auth_rate_limit_ip(request)
    auth_rate_limit_register(request)
    ensure_password_strength(req.password)
    _conflict = {
        "detail": "Email or username already in use",
        "headers": {"X-Error-Code": "REGISTRATION_CONFLICT"},
    }
    result = await db.execute(select(User).where(User.email == req.email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, **_conflict)
    result = await db.execute(select(User).where(User.username == req.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, **_conflict)
    user = User(
        email=req.email,
        username=req.username,
        hashed_password=await asyncio.to_thread(hash_password, req.password),
        display_name=req.display_name or req.username,
        role="viewer",
        is_active=True,
        is_verified=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    token_data = token_claims(user)
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)
    _save_refresh_token(db, int(user.id), refresh_token)
    await db.commit()
    initial_character = await provision_initial_character(db, int(user.id))
    logger.info("新用户注册: %s (%s)", user.email, user.username)
    _set_refresh_cookie(response, refresh_token, request)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=user.to_dict(),
        needs_consent=True,
        initial_character=initial_character,
    )
@router.post("/login", response_model=TokenResponse)
async def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    auth_rate_limit_ip(request)
    auth_assert_account_unlocked(req.login)
    result = await db.execute(
        select(User).where(
            (User.email == req.login) | (User.username == req.login)
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        auth_record_failure(request, req.login)
        raise HTTPException(status_code=401, detail="Invalid login credentials")
    if not await asyncio.to_thread(verify_password, req.password, user.hashed_password):
        auth_record_failure(request, req.login)
        raise HTTPException(status_code=401, detail="Invalid login credentials")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    auth_record_success(req.login)
    try:
        from api.lifecycle import cleanup_expired_user_sessions
        await cleanup_expired_user_sessions(db, user_id=int(user.id))
    except Exception as exc:  # noqa: BLE001
        logger.warning("登录会话清理失败 user=%s: %s", user.id, exc)
    token_data = token_claims(user)
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)
    _save_refresh_token(db, int(user.id), refresh_token)
    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    logger.info("用户登录: %s", user.email)
    _set_refresh_cookie(response, refresh_token, request)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=user.to_dict(),
        needs_consent=not await has_consented(db, int(user.id)),
    )
@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    req: RefreshRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    raw_refresh = _get_refresh_token(request, req.refresh_token)
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Missing refresh token")
    payload = verify_token(raw_refresh, expected_type="refresh")
    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    token_hash = hash_refresh_token(raw_refresh)
    result = await db.execute(
        select(UserSession).where(
            UserSession.refresh_token_hash == token_hash,
            UserSession.user_id == int(user_id),
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")
    if session.is_expired():
        await db.delete(session)
        await db.commit()
        raise HTTPException(status_code=401, detail="Refresh token has expired")
    await db.delete(session)
    user_result = await db.execute(select(User).where(User.id == int(user_id)))
    refresh_user = user_result.scalar_one_or_none()
    if not refresh_user or not refresh_user.is_active:
        await db.commit()
        raise HTTPException(status_code=401, detail="User not found or disabled")
    if int(payload.get("tv", 0) or 0) != int(refresh_user.token_version or 0):
        await db.commit()
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")
    token_data = token_claims(refresh_user)
    new_access_token = create_access_token(token_data)
    new_refresh_token = create_refresh_token(token_data)
    _save_refresh_token(db, int(refresh_user.id), new_refresh_token)
    await db.commit()
    logger.info("Refresh token 成功刷新: user=%s", user_id)
    _set_refresh_cookie(response, new_refresh_token, request)
    return TokenResponse(
        access_token=new_access_token,
        refresh_token=new_refresh_token,
        user=refresh_user.to_dict(),
        needs_consent=not await has_consented(db, int(refresh_user.id)),
    )
@router.post("/logout")
async def logout(
    req: LogoutRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    raw_refresh = _get_refresh_token(request, req.refresh_token)
    if raw_refresh:
        token_hash = hash_refresh_token(raw_refresh)
        result = await db.execute(
            select(UserSession).where(UserSession.refresh_token_hash == token_hash)
        )
        session = result.scalar_one_or_none()
        if session:
            await db.delete(session)
            await db.commit()
    response.delete_cookie(
        key="refresh_token",
        path="/api/auth",
        httponly=True,
    )
    return {"detail": "Logged out successfully"}
@router.get("/me")
async def me(
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user.to_dict()
@router.post("/consent")
async def consent(
    req: ConsentRequest,
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    if req.agreement_version != CURRENT_AGREEMENT_VERSION:
        raise HTTPException(
            status_code=422,
            detail=f"Agreement version mismatch: expected {CURRENT_AGREEMENT_VERSION}",
        )
    result = await db.execute(select(User).where(User.id == user_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="User not found")
    if await has_consented(db, user_id):
        existing = await latest_consent(db, user_id)
        if existing:
            return {
                "detail": "Consent already recorded",
                "agreement_version": existing.agreement_version,
                "agreed_at": to_api_utc(existing.agreed_at),
            }
    record = await record_consent(db, user_id, req.agreement_version)
    logger.info("用户 %s 同意协议 v%s", user_id, req.agreement_version)
    return {
        "detail": "Consent recorded",
        "agreement_version": record.agreement_version,
        "agreed_at": to_api_utc(record.agreed_at),
    }
@router.post("/change-password")
async def change_password(
    req: ChangePasswordRequest,
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not await asyncio.to_thread(verify_password, req.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if req.current_password == req.new_password:
        raise HTTPException(status_code=400, detail="New password must differ from current password")
    ensure_password_strength(req.new_password)
    user.hashed_password = await asyncio.to_thread(hash_password, req.new_password)
    bump_token_version(user)
    revoked = await _revoke_all_sessions(db, int(user.id))
    await db.commit()
    logger.info("用户 %s 修改了密码，已撤销 %d 个会话", user.email, revoked)
    return {"detail": "Password changed successfully"}
@router.post("/admin/reset-password/{target_user_id}")
async def admin_reset_password(
    target_user_id: int,
    req: AdminResetPasswordRequest,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.id == target_user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_password_strength(req.new_password)
    user.hashed_password = await asyncio.to_thread(hash_password, req.new_password)
    bump_token_version(user)
    revoked = await _revoke_all_sessions(db, target_user_id)
    await db.commit()
    logger.info("管理员重置了用户 %s 的密码并撤销了 %d 个会话", user.email, revoked)
    return {"detail": f"Password reset for user {target_user_id} successful. All sessions revoked."}
def _save_refresh_token(db: AsyncSession, user_id: int, refresh_token: str) -> None:
    session = UserSession(
        user_id=user_id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(session)
async def _revoke_all_sessions(db: AsyncSession, user_id: int) -> int:
    result = await db.execute(select(UserSession).where(UserSession.user_id == user_id))
    sessions = result.scalars().all()
    for session in sessions:
        await db.delete(session)
    return len(sessions)
@router.post("/consent/withdraw")
async def post_consent_withdraw(
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    await withdraw_consent(db, user_id)
    state = await consent_state_of(db, user_id)
    return {"status": state}
@router.get("/consent/status")
async def get_consent_status(
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    state = await consent_state_of(db, user_id)
    return {"status": state, "agreement_version": CURRENT_AGREEMENT_VERSION}
@router.post("/account/delete")
async def post_account_delete(
    user_id: int = Security(get_current_user_id),
):
    from api import lifecycle as _lifecycle
    return await _lifecycle.self_service_delete(int(user_id), background=True)
@router.get("/account/export")
async def get_account_export(
    user_id: int = Security(get_current_user_id),
):
    from api import lifecycle as _lifecycle
    return await _lifecycle.export_account_manifest(int(user_id))
@router.get("/account/export/chats")
async def get_account_export_chats(
    session_key: str,
    before_id: int = 0,
    limit: int = 500,
    user_id: int = Security(get_current_user_id),
):
    from api import lifecycle as _lifecycle
    limit = max(1, min(1000, int(limit)))
    sm = _lifecycle._export_sm(None, None)
    owned = await asyncio.to_thread(
        _lifecycle._owned_session_keys_sync, sm, int(user_id)
    )
    if session_key not in set(owned):
        raise HTTPException(status_code=404, detail="session not found")
    return await asyncio.to_thread(
        _lifecycle.export_chats_page, sm, session_key, int(before_id), limit
    )
