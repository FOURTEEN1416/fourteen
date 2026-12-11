from __future__ import annotations

import hmac
import logging
import threading
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import get_db
from api.runtime_config import is_production

logger = logging.getLogger("api.auth")
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_auth_config: dict[str, Any] = {
    "enabled": False,
    "api_key": "",
}
_auth_lock = threading.Lock()
def configure_auth(enabled: bool, api_key: str) -> None:
    with _auth_lock:
        _auth_config["enabled"] = enabled
        _auth_config["api_key"] = api_key
def update_auth_key(api_key: str) -> None:
    with _auth_lock:
        _auth_config["api_key"] = api_key
def verify_machine_api_key(candidate: str | None) -> bool:
    with _auth_lock:
        key = str(_auth_config["api_key"] or "")
    if not key or not candidate:
        return False
    try:
        return hmac.compare_digest(str(candidate), key)
    except TypeError:
        return False
async def verify_api_key_dep(
    request: Request,
    db: AsyncSession = Depends(get_db),
    api_key: str | None = Security(_api_key_header),
) -> bool:
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.startswith("Bearer "):
        try:
            from api.auth_jwt import resolve_principal_from_request
            principal = await resolve_principal_from_request(request, db)
            if principal is not None:
                return True
        except HTTPException:
            pass
        except Exception as e:  # noqa: BLE001
            logger.debug("JWT 主体校验失败，回落 API Key: %s", e)
    with _auth_lock:
        enabled = _auth_config["enabled"]
        key = _auth_config["api_key"]
    if not enabled:
        if is_production():
            logger.warning(
                "API 认证未启用，生产环境存在安全风险，"
                "请设置 API_KEY_ENABLED=true 并配置 API_KEY（见 .env.example）"
            )
        return True
    candidate = api_key or ""
    if key and hmac.compare_digest(candidate, key):
        return True
    raise HTTPException(
        status_code=401,
        detail="Invalid or missing API key",
        headers={"X-Error-Code": "AUTH_ERROR"},
    )
_BF_IP_WINDOW_SECONDS = 60.0
_BF_IP_MAX_FAILURES = 5
_BF_FAIL_MAX = 5
_BF_LOCK_SECONDS = 15 * 60.0
_BF_MAX_KEYS = 50_000
_bf_ip_hits: dict[str, list[float]] = {}
_bf_account_fails: dict[str, list[float]] = {}
_bf_account_locked_until: dict[str, float] = {}
_bf_lock = threading.Lock()
_bf_last_cleanup: list[float] = [time.time()]
def _bf_now() -> float:
    return time.time()
def _bf_account_key(account: str) -> str:
    return account.strip().lower()
def _bf_client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
def _bf_prune(now: float) -> None:
    if now - _bf_last_cleanup[0] <= 300 and len(_bf_ip_hits) <= _BF_MAX_KEYS:
        return
    _bf_last_cleanup[0] = now
    for ip, hits in list(_bf_ip_hits.items()):
        if not hits or now - hits[-1] >= _BF_IP_WINDOW_SECONDS:
            _bf_ip_hits.pop(ip, None)
    for key, fails in list(_bf_account_fails.items()):
        if not fails or now - fails[-1] >= _BF_LOCK_SECONDS:
            _bf_account_fails.pop(key, None)
    for key, until in list(_bf_account_locked_until.items()):
        if until <= now:
            _bf_account_locked_until.pop(key, None)
def auth_rate_limit_ip(request: Request) -> None:
    ip = _bf_client_ip(request)
    now = _bf_now()
    with _bf_lock:
        _bf_prune(now)
        hits = [t for t in _bf_ip_hits.get(ip, []) if now - t < _BF_IP_WINDOW_SECONDS]
        _bf_ip_hits[ip] = hits
        if len(hits) >= _BF_IP_MAX_FAILURES:
            raise HTTPException(
                status_code=429,
                detail="Too many requests",
                headers={"X-Error-Code": "RATE_LIMIT"},
            )
def auth_assert_account_unlocked(
    *accounts: str, detail: str = "Invalid login credentials"
) -> None:
    now = _bf_now()
    with _bf_lock:
        for account in accounts:
            if _bf_account_locked_until.get(_bf_account_key(account), 0.0) > now:
                raise HTTPException(
                    status_code=401,
                    detail=detail,
                    headers={"X-Error-Code": "AUTH_LOCKED"},
                )
def auth_record_failure(request: Request, *accounts: str) -> None:
    ip = _bf_client_ip(request)
    now = _bf_now()
    with _bf_lock:
        hits = [t for t in _bf_ip_hits.get(ip, []) if now - t < _BF_IP_WINDOW_SECONDS]
        hits.append(now)
        _bf_ip_hits[ip] = hits
        for account in accounts:
            key = _bf_account_key(account)
            fails = [
                t for t in _bf_account_fails.get(key, [])
                if now - t < _BF_LOCK_SECONDS
            ]
            fails.append(now)
            if len(fails) >= _BF_FAIL_MAX:
                _bf_account_locked_until[key] = now + _BF_LOCK_SECONDS
                _bf_account_fails.pop(key, None)
            else:
                _bf_account_fails[key] = fails
def auth_record_success(*accounts: str) -> None:
    with _bf_lock:
        for account in accounts:
            _bf_account_fails.pop(_bf_account_key(account), None)
_REG_ATT_WINDOW_SECONDS = 60.0
_REG_ATT_MAX = 15
def _register_bucket(request: Request) -> dict[str, list[float]]:
    bucket = getattr(request.app.state, "bf_register_attempts", None)
    if bucket is None:
        bucket = {}
        request.app.state.bf_register_attempts = bucket
    return bucket
def _register_prune(bucket: dict[str, list[float]], now: float) -> None:
    if len(bucket) <= _BF_MAX_KEYS:
        return
    for ip, hits in list(bucket.items()):
        if not hits or now - hits[-1] >= _REG_ATT_WINDOW_SECONDS:
            bucket.pop(ip, None)
def auth_rate_limit_register(request: Request) -> None:
    bucket = _register_bucket(request)
    ip = _bf_client_ip(request)
    now = _bf_now()
    with _bf_lock:
        _register_prune(bucket, now)
        hits = [t for t in bucket.get(ip, []) if now - t < _REG_ATT_WINDOW_SECONDS]
        if len(hits) >= _REG_ATT_MAX:
            raise HTTPException(
                status_code=429,
                detail="Too many requests",
                headers={"X-Error-Code": "RATE_LIMIT"},
            )
        hits.append(now)
        bucket[ip] = hits
__all__ = [
    "auth_assert_account_unlocked",
    "auth_rate_limit_ip",
    "auth_rate_limit_register",
    "auth_record_failure",
    "auth_record_success",
    "configure_auth",
    "update_auth_key",
    "verify_api_key_dep",
    "verify_machine_api_key",
]
