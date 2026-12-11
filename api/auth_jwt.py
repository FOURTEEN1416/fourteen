from __future__ import annotations

import hashlib
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt as _bcrypt
from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import ExpiredSignatureError, JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import User, get_db

logger = logging.getLogger("auth_jwt")
_DEV_ONLY_JWT_SECRET = "dev-only-DO-NOT-USE-IN-PRODUCTION-32chars-ok-ok!"
_MIN_SECRET_LEN = 32
JWT_SECRET = os.environ.get("JWT_SECRET", "").strip()
from api.runtime_config import is_explicit_dev as _is_explicit_dev  # noqa: E402, I001
from api.runtime_config import is_production as _is_production  # noqa: E402
_IS_PROD = _is_production()
_IS_EXPLICIT_DEV = _is_explicit_dev()
_JWT_SETUP_MSG = (
    "JWT_SECRET is required. Generate with: openssl rand -base64 48 "
    "and export JWT_SECRET before start. "
    "Outside explicit dev/development (AI_GF_ENV|APP_ENV|ENV=dev|development) "
    "the process refuses to fall back to the public DEV secret. "
    f"Minimum length: {_MIN_SECRET_LEN} characters."
)
if not JWT_SECRET:
    if _IS_EXPLICIT_DEV:
        JWT_SECRET = _DEV_ONLY_JWT_SECRET
        _warn = (
            "🚨🚨🚨 SECURITY WARNING 🚨🚨🚨\n"
            "JWT_SECRET is NOT set. Using PUBLIC DEV-ONLY signing key.\n"
            "This key is readable in the public repository — anyone can forge\n"
            "access/refresh tokens (including role=admin).\n"
            "Allowed ONLY because AI_GF_ENV/APP_ENV/ENV is explicitly dev/development.\n"
            "Production/staging MUST set JWT_SECRET (>=32 chars). "
            "Generate: openssl rand -base64 48"
        )
        print(_warn, flush=True)
        logger.warning(_warn)
    else:
        raise RuntimeError(
            f"Refusing to start: JWT_SECRET missing and env is not explicit dev/development "
            f"(AI_GF_ENV/APP_ENV/ENV). production={_IS_PROD} explicit_dev={_IS_EXPLICIT_DEV}. "
            + _JWT_SETUP_MSG
        )
elif len(JWT_SECRET) < _MIN_SECRET_LEN:
    raise ValueError(
        f"JWT_SECRET too short ({len(JWT_SECRET)} chars); minimum {_MIN_SECRET_LEN} chars required. "
        + _JWT_SETUP_MSG
    )
elif _IS_PROD and JWT_SECRET == _DEV_ONLY_JWT_SECRET:
    raise RuntimeError(
        "Refusing to start: JWT_SECRET equals the public DEV-ONLY constant in production. "
        + _JWT_SETUP_MSG
    )
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("JWT_ACCESS_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.environ.get("JWT_REFRESH_EXPIRE_DAYS", "7"))
def hash_password(password: str) -> str:
    return _bcrypt.hashpw(password.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")
def verify_password(plain_password: str, hashed_password: str) -> bool:
    return _bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
def create_access_token(data: dict[str, Any], expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)
def create_refresh_token(data: dict[str, Any], expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS))
    to_encode.update({"exp": expire, "type": "refresh", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)
def verify_token(token: str, expected_type: str = "access") -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        token_type = payload.get("type")
        if token_type != expected_type:
            raise HTTPException(status_code=401, detail=f"Invalid token type (expected {expected_type})")
        return payload
    except ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired") from None
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token") from None
def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
_bearer_scheme = HTTPBearer(auto_error=False)
_TV_CLAIM = "tv"
def token_claims(user: User) -> dict[str, Any]:
    return {
        "sub": str(user.id),
        "email": user.email,
        _TV_CLAIM: int(user.token_version or 0),
    }
def bump_token_version(user: User) -> int:
    user.token_version = int(user.token_version or 0) + 1
    return user.token_version
def _assert_token_version(payload: dict[str, Any], user: User) -> None:
    if int(payload.get(_TV_CLAIM, 0) or 0) != int(user.token_version or 0):
        raise HTTPException(
            status_code=401,
            detail="Token has been revoked (credentials changed after it was issued)",
        )
async def _load_enabled_user(db: AsyncSession, user_id: int) -> User:
    result = await db.execute(
        select(User).where(User.id == user_id, User.is_active.is_(True))
    )
    user = result.scalar_one_or_none()
    if user is not None:
        return user
    exists = await db.execute(select(User.id).where(User.id == user_id))
    if exists.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="User not found")
    raise HTTPException(status_code=401, detail="Account is disabled")
@dataclass(frozen=True)
class AuthPrincipal:
    user_id: int
    role: str
    token_version: int
    user: User
async def authenticate_access_token(db: AsyncSession, token: str) -> AuthPrincipal:
    payload = verify_token(token, expected_type="access")
    sub = payload.get("sub")
    if sub is None:
        raise HTTPException(status_code=401, detail="Token missing 'sub' claim")
    user_id = int(sub)
    user = await _load_enabled_user(db, user_id)
    _assert_token_version(payload, user)
    return AuthPrincipal(
        user_id=user_id,
        role=user.role,
        token_version=int(user.token_version or 0),
        user=user,
    )
async def _resolve_principal(
    credentials: HTTPAuthorizationCredentials | None,
    db: AsyncSession,
) -> AuthPrincipal | None:
    if credentials is None:
        return None
    return await authenticate_access_token(db, credentials.credentials)
async def resolve_principal_from_request(
    request: Request,
    db: AsyncSession,
) -> AuthPrincipal | None:
    auth = str(request.headers.get("Authorization") or "")
    credentials: HTTPAuthorizationCredentials | None = None
    if auth.startswith("Bearer "):
        token = auth[len("Bearer "):].strip()
        if token:
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    principal = await _resolve_principal(credentials, db)
    if principal is not None and principal.role == "admin":
        from api.audit import is_global_view_enabled
        try:
            request.state.admin_global_view = await is_global_view_enabled(db, principal.user_id)
        except Exception:  # noqa: BLE001 — 开关读失败按收窄处理（fail-closed）
            request.state.admin_global_view = False
    return principal
async def get_auth_principal(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal:
    principal = await resolve_principal_from_request(request, db)
    if principal is None:
        raise HTTPException(status_code=401, detail="Missing Authorization header (Bearer token)")
    request.state.auth_principal = principal
    return principal
async def get_optional_principal(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal | None:
    principal = await resolve_principal_from_request(request, db)
    request.state.auth_principal = principal
    return principal
async def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> int:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Missing Authorization header (Bearer token)")
    payload = verify_token(credentials.credentials, expected_type="access")
    sub = payload.get("sub")
    if sub is None:
        raise HTTPException(status_code=401, detail="Token missing 'sub' claim")
    user_id = int(sub)
    _assert_token_version(payload, await _load_enabled_user(db, user_id))
    return user_id
async def get_current_user(
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> User:
    return await _load_enabled_user(db, user_id)
def require_role(required_role: str):
    async def _role_checker(
        user_id: int = Security(get_current_user_id),
        db: AsyncSession = Depends(get_db),
    ) -> tuple[int, User]:
        user = await _load_enabled_user(db, user_id)
        if user.role != required_role:
            raise HTTPException(
                status_code=403,
                detail=f"{required_role} access required",
            )
        return user_id, user
    return _role_checker
