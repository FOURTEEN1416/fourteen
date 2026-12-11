from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from api.audit import (
    is_global_view_enabled,
    recent_operator_audit,
    record_operator_audit,
    set_global_view_enabled,
)
from api.auth_jwt import bump_token_version, hash_password, require_role
from api.database import (
    User,
    get_db,
)
from api.password_policy import PasswordStr, ensure_password_strength

logger = logging.getLogger("admin_routes")
router = APIRouter(prefix="/api/admin", tags=["admin"])
class AdminCreateUserRequest(BaseModel):
    email: str = Field(..., max_length=255)
    username: str = Field(..., min_length=2, max_length=100)
    password: PasswordStr = Field(..., examples=["password123"])
    display_name: str = Field("", max_length=255)
    role: str = Field("viewer", pattern=r"^(admin|editor|viewer)$")
class AdminUpdateUserRequest(BaseModel):
    email: str | None = Field(None, max_length=255)
    username: str | None = Field(None, min_length=2, max_length=100)
    password: PasswordStr | None = Field(None, examples=["password123"])
    display_name: str | None = Field(None, max_length=255)
    role: str | None = Field(None, pattern=r"^(admin|editor|viewer)$")
    is_active: bool | None = None
class UserListResponse(BaseModel):
    users: list[dict]
    total: int
    page: int
    page_size: int
class GlobalViewRequest(BaseModel):
    enabled: bool
@router.get("/global-view")
async def get_global_view(
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    admin_id, _ = _admin
    return {"enabled": await is_global_view_enabled(db, admin_id)}
@router.post("/global-view")
async def update_global_view(
    req: GlobalViewRequest,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    admin_id, _ = _admin
    await set_global_view_enabled(db, admin_id, req.enabled)
    await record_operator_audit(
        db,
        admin_id=admin_id,
        action="global_view_on" if req.enabled else "global_view_off",
        target=f"user_id={admin_id}",
    )
    logger.info("全局运维视图开关: admin=%s enabled=%s", admin_id, req.enabled)
    return {"status": "ok", "enabled": req.enabled}
@router.get("/audit")
async def list_operator_audit(
    limit: int = Query(50, ge=1, le=200),
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    return {"entries": await recent_operator_audit(db, limit)}
_USER_SORT_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    "id": User.id,
    "email": User.email,
    "username": User.username,
    "display_name": User.display_name,
    "role": User.role,
    "is_active": User.is_active,
    "created_at": User.created_at,
}
@router.get("/users", response_model=UserListResponse)
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None, max_length=100),
    role: str | None = Query(None, pattern=r"^(admin|editor|viewer)$"),
    sort: Literal[
        "id", "email", "username", "display_name", "role", "is_active", "created_at"
    ] = Query("created_at"),
    sort_dir: Literal["asc", "desc"] = Query("desc"),
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    query = select(User)
    count_query = select(func.count(User.id))
    if search:
        like_pattern = f"%{search}%"
        query = query.where(
            (User.email.ilike(like_pattern)) |
            (User.username.ilike(like_pattern)) |
            (User.display_name.ilike(like_pattern))
        )
        count_query = count_query.where(
            (User.email.ilike(like_pattern)) |
            (User.username.ilike(like_pattern)) |
            (User.display_name.ilike(like_pattern))
        )
    if role:
        query = query.where(User.role == role)
        count_query = count_query.where(User.role == role)
    result = await db.execute(count_query)
    total = result.scalar() or 0
    offset = (page - 1) * page_size
    sort_column = _USER_SORT_COLUMNS[sort]
    primary_order = sort_column.asc() if sort_dir == "asc" else sort_column.desc()
    query = query.order_by(primary_order, User.id.desc()).offset(offset).limit(page_size)
    result = await db.execute(query)
    users = result.scalars().all()
    user_rows = [u for u in users if isinstance(u, User)]
    return UserListResponse(
        users=[u.to_dict() for u in user_rows],
        total=total,
        page=page,
        page_size=page_size,
    )
@router.get("/users/{user_id}")
async def get_user(
    user_id: int,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user.to_dict()
@router.post("/users")
async def create_user(
    req: AdminCreateUserRequest,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    ensure_password_strength(req.password)
    result = await db.execute(select(User).where(User.email == req.email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered")
    result = await db.execute(select(User).where(User.username == req.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Username already taken")
    user = User(
        email=req.email,
        username=req.username,
        hashed_password=await asyncio.to_thread(hash_password, req.password),
        display_name=req.display_name or req.username,
        role=req.role,
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    admin_id, _ = _admin
    await record_operator_audit(
        db, admin_id=admin_id, action="user_create",
        target=f"user_id={user.id}", detail={"email": user.email, "role": user.role},
    )
    logger.info("管理员创建用户: %s (%s, role=%s)", user.email, user.username, user.role)
    return user.to_dict()
@router.put("/users/{user_id}")
async def update_user(
    user_id: int,
    req: AdminUpdateUserRequest,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if req.email and req.email != user.email:
        result = await db.execute(select(User).where(User.email == req.email))
        if result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Email already taken")
        user.email = req.email
    if req.username and req.username != user.username:
        result = await db.execute(select(User).where(User.username == req.username))
        if result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Username already taken")
        user.username = req.username
    if req.password:
        ensure_password_strength(req.password)
        user.hashed_password = await asyncio.to_thread(hash_password, req.password)
    if req.display_name is not None:
        user.display_name = req.display_name
    if req.role is not None:
        if user.role == "admin" and req.role != "admin":
            active_admins = (
                await db.execute(
                    select(func.count(User.id)).where(
                        User.role == "admin", User.is_active.is_(True)
                    )
                )
            ).scalar() or 0
            if active_admins <= 1:
                raise HTTPException(
                    400, "至少保留一个启用中的管理员：请先把其他账号提升为管理员再降级该账号"
                )
        user.role = req.role
    if req.is_active is not None:
        was_active = bool(user.is_active)
        if was_active and not req.is_active and user.role == "admin":
            active_admins = (
                await db.execute(
                    select(func.count(User.id)).where(
                        User.role == "admin", User.is_active.is_(True)
                    )
                )
            ).scalar() or 0
            if active_admins <= 1:
                raise HTTPException(
                    400, "至少保留一个启用中的管理员：不能停用唯一的 active 管理员"
                )
        user.is_active = req.is_active
        if was_active and not req.is_active:
            bump_token_version(user)
    await db.commit()
    await db.refresh(user)
    admin_id, _ = _admin
    await record_operator_audit(
        db, admin_id=admin_id, action="user_update",
        target=f"user_id={user.id}",
        detail={
            "email": user.email,
            "role": user.role,
            "is_active": bool(user.is_active),
            "changed": [k for k in ("email", "username", "password", "display_name", "role", "is_active") if getattr(req, k) is not None],
        },
    )
    logger.info("管理员更新用户: %s (id=%d, role=%s, active=%s)",
                user.email, user.id, user.role, user.is_active)
    return user.to_dict()
@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    admin_user_id, _ = _admin
    if user_id == admin_user_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "admin" and bool(user.is_active):
        active_admins = (
            await db.execute(
                select(func.count(User.id)).where(
                    User.role == "admin", User.is_active.is_(True)
                )
            )
        ).scalar() or 0
        if active_admins <= 1:
            raise HTTPException(
                400, "至少保留一个启用中的管理员：不能删除唯一的 active 管理员"
            )
    email = user.email
    from api import lifecycle
    job = await lifecycle.delete_account_everywhere(user_id)
    await record_operator_audit(
        db, admin_id=admin_user_id, action="user_delete",
        target=f"user_id={user_id}", detail={"email": email, "completed": bool(job.get("completed"))},
    )
    if job.get("completed"):
        logger.info("管理员删除用户（跨存储清除完成）: %s (id=%d)", email, user_id)
        return {"detail": f"User {email} deleted", "job": job}
    logger.error("管理员删除用户未完成跨存储清除: %s (id=%d) job=%s", email, user_id, job.get("job_id"))
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"User {email} deletion incomplete; retry to resume",
            "job": job,
        },
    )
