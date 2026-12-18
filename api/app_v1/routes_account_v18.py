"""账号自服务 BFF（1.8.0 · P0-1）。

覆盖：改密 / 邀请码或开放注册 / 同意状态与撤回 / 注销受理 / 数据导出清单与聊天分页。
所有写路径复用主库既有语义（哈希链、会话撤销、协议记录、注销作业、导出查询），
本文件只做 App 信封投影，不重写内核逻辑。路由前缀由 `install_app_v1` 统一加
`/api/app/v1`，此处不再写前缀。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import deps, store_v18_account
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_DUPLICATE,
    ERR_INPUT,
)
from api.auth_jwt import (
    bump_token_version,
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    token_claims,
    verify_password,
)
from api.consent import CURRENT_AGREEMENT_VERSION, consent_state_of, latest_consent, withdraw_consent
from api.database import InviteCode, User, UserSession, get_db
from api.password_policy import PasswordStr, ensure_password_strength
from api.routers.character_template_routes import provision_initial_character
from utils.local_time import to_api_utc

logger = logging.getLogger("api.app_v1.routes_account_v18")

router = APIRouter(tags=["app-v1"])

# 导出清单分区名：key 与 `api.lifecycle.export_account_manifest` 返回的
# `categories` 键一一对应，新增分区先补这里的产品文案。
_SECTION_NAMES: dict[str, str] = {
    "chats": "聊天记录",
    "facts": "记忆事实",
    "reflections": "反思记录",
    "reminders": "提醒事项",
    "profile": "个人画像",
    "diary": "日记摘要",
    "consents": "协议同意记录",
    "wechat_bindings": "微信绑定",
    "wechat_channels": "微信通道",
}


# ── 请求体 ────────────────────────────────────────────


class PasswordBody(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: PasswordStr


class RegisterBody(BaseModel):
    login: str = Field(..., min_length=3, max_length=255, examples=["demo@example.com"])
    username: str | None = Field(None, min_length=2, max_length=100)
    password: PasswordStr
    invite_code: str | None = Field(None, min_length=1, max_length=16)
    display_name: str = Field("", max_length=255)


class DeleteAccountBody(BaseModel):
    confirm_text: str = Field(..., min_length=1, max_length=255)


# ── 内部小工具 ────────────────────────────────────────


async def _revoke_all_sessions(db: AsyncSession, user_id: int) -> int:
    result = await db.execute(select(UserSession).where(UserSession.user_id == user_id))
    sessions = result.scalars().all()
    for session in sessions:
        await db.delete(session)
    return len(sessions)


# ── 改密 ──────────────────────────────────────────────


@router.post("/account/password")
async def change_password(
    body: PasswordBody,
    user_id: int = Depends(deps.uid),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """校验旧密码并更新；成功后撤销全部会话（与 Web `/api/auth/change-password` 同语义）。"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise deps.app_error(ERR_CHARACTER, "账号不存在或已被注销", retryable=False)

    if not await asyncio.to_thread(verify_password, body.old_password, user.hashed_password):
        raise deps.app_error(ERR_INPUT, "旧密码不正确", retryable=False)
    if body.old_password == body.new_password:
        raise deps.app_error(ERR_INPUT, "新密码不能与旧密码相同", retryable=False)
    try:
        ensure_password_strength(body.new_password)
    except HTTPException as exc:
        raise deps.app_error(ERR_INPUT, str(exc.detail), retryable=False) from None

    user.hashed_password = await asyncio.to_thread(hash_password, body.new_password)
    bump_token_version(user)
    revoked = await _revoke_all_sessions(db, int(user.id))
    await db.commit()
    store_v18_account.record_event(
        user_id, "password_changed", {"revoked_sessions": revoked}
    )
    logger.info("用户 %s 在 App 内修改了密码，撤销 %d 个会话", user.email, revoked)
    return {"detail": "Password changed successfully"}


# ── 注册（邀请码 / 开放注册两条口径）─────────────────────


@router.post("/account/register")
async def register(
    body: RegisterBody,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """注册新账号。

    - 带 `invite_code`：走邀请码注册链（校验有效、占用原子 claim，与
      `/api/auth/register-invite` 同语义）；
    - 不带邀请码：按现有开放注册口径放行（与 `/api/auth/register` 同语义）。
    """
    email = body.login.strip()
    username = (body.username or email.split("@", 1)[0]).strip()
    try:
        ensure_password_strength(body.password)
    except HTTPException as exc:
        raise deps.app_error(ERR_INPUT, str(exc.detail), retryable=False) from None

    conflict = {
        "detail": "邮箱或用户名已被使用",
    }
    result = await db.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none():
        raise deps.app_error(ERR_DUPLICATE, conflict["detail"], retryable=False)
    result = await db.execute(select(User).where(User.username == username))
    if result.scalar_one_or_none():
        raise deps.app_error(ERR_DUPLICATE, conflict["detail"], retryable=False)

    use_invite = bool((body.invite_code or "").strip())
    invite: InviteCode | None = None
    if use_invite:
        code_norm = body.invite_code.strip().lower()
        invite_result = await db.execute(select(InviteCode).where(InviteCode.code == code_norm))
        invite = invite_result.scalar_one_or_none()
        if invite is None or not invite.is_valid():
            raise deps.app_error(ERR_INPUT, "邀请码无效", retryable=False)

    user = User(
        email=email,
        username=username,
        hashed_password=await asyncio.to_thread(hash_password, body.password),
        display_name=body.display_name.strip() or username,
        role="viewer",
        is_active=True,
        is_verified=use_invite,
    )
    db.add(user)
    await db.flush()

    if invite is not None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        claim = await db.execute(
            update(InviteCode)
            .where(
                InviteCode.code == invite.code,
                InviteCode.used_by.is_(None),
                InviteCode.is_revoked.is_(False),
                InviteCode.expires_at > now,
            )
            .values(used_by=user.id, used_at=now)
        )
        if claim.rowcount != 1:
            await db.rollback()
            raise deps.app_error(ERR_INPUT, "邀请码无效", retryable=False)

    token_data = token_claims(user)
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)
    session = UserSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(session)
    await db.commit()
    await db.refresh(user)

    initial_character = await provision_initial_character(db, int(user.id))
    logger.info("App 注册成功: %s (%s) | invite=%s", user.email, user.username, use_invite)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": user.to_dict(),
        "needs_consent": True,
        "initial_character": initial_character,
    }


# ── 协议同意状态 / 撤回 ─────────────────────────────────


@router.get("/account/consent")
async def get_consent(
    user_id: int = Depends(deps.uid),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """返回当前账号的协议同意状态；`agreed_at` 取最新一条同意记录。"""
    record = await latest_consent(db, user_id)
    state = await consent_state_of(db, user_id)
    return {
        "agreed": state == "granted",
        "agreement_version": CURRENT_AGREEMENT_VERSION,
        "agreed_at": to_api_utc(record.agreed_at) if record else None,
    }


@router.delete("/account/consent")
async def withdraw_consent_endpoint(
    user_id: int = Depends(deps.uid),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """撤回同意（写 WITHDRAWN 记录），返回与 Web 一致的 `status` 状态。"""
    await withdraw_consent(db, user_id)
    state = await consent_state_of(db, user_id)
    store_v18_account.record_event(user_id, "consent_withdrawn", {"status": state})
    return {"status": state}


# ── 注销（受理回执，非硬删）──────────────────────────────


@router.delete("/account")
async def delete_account(
    body: DeleteAccountBody,
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """提交注销受理；后台作业异步清除，回执字段照抄 `api.lifecycle.self_service_delete`。"""
    if not body.confirm_text.strip():
        raise deps.app_error(ERR_INPUT, "请输入确认文案", retryable=False)
    from api import lifecycle

    result = await lifecycle.self_service_delete(int(user_id), background=True)
    store_v18_account.record_event(
        user_id, "account_delete_requested", {"job_id": result.get("job_id")}
    )
    return result


# ── 数据导出 ────────────────────────────────────────────


@router.get("/account/export")
async def export_manifest(user_id: int = Depends(deps.uid)) -> dict[str, Any]:
    """导出清单：各分区条数 + 所属会话键；计数复用生命周期真实查询。"""
    from api import lifecycle

    manifest = await lifecycle.export_account_manifest(int(user_id))
    sections = [
        {"key": key, "name": _SECTION_NAMES.get(key, key), "count": int(count)}
        for key, count in manifest["categories"].items()
    ]
    store_v18_account.record_event(user_id, "account_exported", {"sections": len(sections)})
    return {
        "sections": sections,
        "session_keys": manifest["session_keys"],
        "generated_at": to_api_utc(datetime.now(timezone.utc)),
    }


@router.get("/account/export/chat")
async def export_chat(
    session_key: str = Query("", max_length=128),
    cursor: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=1000),
    user_id: int = Depends(deps.uid),
) -> dict[str, Any]:
    """分页导出某个会话的聊天记录；会话必须归属当前账号（与 Web 导出同一查询）。"""
    from api import lifecycle

    sm = lifecycle._export_sm(None, None)
    owned = set(await asyncio.to_thread(lifecycle._owned_session_keys_sync, sm, int(user_id)))
    if not session_key or session_key not in owned:
        raise deps.app_error(ERR_CHARACTER, "会话不存在或不属于当前账号", retryable=False)

    page = await asyncio.to_thread(
        lifecycle.export_chats_page, sm, session_key, int(cursor), int(limit)
    )
    messages: list[dict[str, Any]] = []
    for row in page.get("messages") or []:
        messages.append(
            {
                "message_id": row["id"],
                "role": row["role"],
                "created_at": row["created_at"],
                "content": row["content"],
                "session_id": row.get("session_id"),
                "character_id": row.get("character_id"),
                "turn_id": row.get("turn_id"),
            }
        )
    return {
        "session_key": session_key,
        "messages": messages,
        "next_cursor": page.get("next_before_id"),
    }
