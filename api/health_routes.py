from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request, Security
from fastapi.responses import JSONResponse, Response

from api.auth import verify_api_key_dep
from api.deps import deps
from api.runtime_config import is_production

logger = logging.getLogger("health_routes")
health_router = APIRouter(tags=["health"])
_PROJECT_ROOT = Path(__file__).parent.parent
MEMORY_DB_PATH = _PROJECT_ROOT / "data" / "sqlite.db"
PROBE_TIMEOUT_SECONDS = 3.0
DEGRADABLE_COMPONENTS = frozenset({
    "model_config",
    "memory_store",
    "tone_mimic",
    "scheduler",
    "ase_engine",
})
REQUIRED_ROUTE_PROBES: tuple[tuple[str, str, str], ...] = (
    ("auth", "POST", "/api/auth/login"),
    ("agent_plane", "GET", "/api/agent-plane/events"),
    ("llm_providers", "GET", "/api/llm-providers"),
    ("mimo_voice", "GET", "/api/mimo/status"),
    ("admin", "GET", "/api/admin/users"),
    ("invites", "GET", "/api/admin/invites"),
)
def _flatten_routes(app) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    stack = list(getattr(app, "routes", []))
    while stack:
        r = stack.pop()
        if hasattr(r, "path") and hasattr(r, "methods"):
            for m in r.methods:
                if m != "HEAD":
                    out.add((m, r.path))
        if hasattr(r, "original_router"):
            stack.extend(getattr(r.original_router, "routes", []))
    return out
async def _probe_users_db() -> dict:
    from sqlalchemy import text

    import api.database as database_mod
    engine = database_mod._engine
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    return {"connected": True}
async def _probe_memory_store() -> dict:
    if not MEMORY_DB_PATH.is_file():
        return {"connected": True, "degraded": True, "detail": "memory db not initialized yet"}
    def _q() -> None:
        con = sqlite3.connect(f"{MEMORY_DB_PATH.as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        finally:
            con.close()
    await asyncio.to_thread(_q)
    return {"connected": True}
async def _probe_model_config() -> dict:
    orch = deps.orch
    llm = (getattr(orch, "components", {}) or {}).get("llm") if orch is not None else None
    if llm is None:
        return {"connected": True, "degraded": True, "detail": "llm component missing"}
    hc = getattr(llm, "health_check", None)
    if not callable(hc):
        return {"connected": True}
    info = hc()
    if isinstance(info, dict) and info.get("configured") is False:
        return {"connected": True, "degraded": True, "detail": "platform llm not configured (BYOK-only?)"}
    return {"connected": True}
async def _bounded_probe(checks: dict, details: dict, name: str, factory) -> None:
    try:
        result = await asyncio.wait_for(factory(), timeout=PROBE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        checks[name] = "fail"
        details[name] = f"probe timeout after {PROBE_TIMEOUT_SECONDS}s"
        return
    except Exception as exc:  # noqa: BLE001 — 探测失败必须显性化为 fail
        checks[name] = "fail"
        details[name] = f"{type(exc).__name__}: {exc}"[:300]
        return
    if result.get("degraded"):
        checks[name] = "degraded" if name in DEGRADABLE_COMPONENTS else "fail"
        details[name] = str(result.get("detail", "degraded"))
    elif result.get("connected", result.get("available", False)):
        checks[name] = "ok"
    else:
        checks[name] = "fail"
        details[name] = str(result.get("error", "probe reported not connected"))[:300]
@health_router.get("/api/health")
async def health_check():
    return JSONResponse({
        "status": "ok",
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "service": "unique-you-api",
        "version": "3.1.0",
        "environment": "production" if is_production() else "development",
    })
@health_router.get("/api/ready")
async def readiness_check(request: Request):
    checks: dict[str, str] = {}
    details: dict[str, str] = {}
    orch = deps.orch
    checks["orchestrator"] = "ok" if orch is not None else "fail"
    if orch is not None:
        components = getattr(orch, "components", {}) or {}
        if components:
            for comp in ("llm", "memory", "emotion", "persona"):
                checks[comp] = "ok" if components.get(comp) is not None else "fail"
        elif hasattr(orch, "_initialized"):
            checks["orchestrator_initialized"] = "ok" if getattr(orch, "_initialized", False) else "fail"
    await asyncio.gather(
        _bounded_probe(checks, details, "db_users", _probe_users_db),
        _bounded_probe(checks, details, "memory_store", _probe_memory_store),
        _bounded_probe(checks, details, "model_config", _probe_model_config),
    )
    mounted = _flatten_routes(request.app)
    for group, method, path in REQUIRED_ROUTE_PROBES:
        checks[f"routes_{group}"] = "ok" if (method, path) in mounted else "fail"
    for route_group, is_mounted in deps.route_mounts.items():
        checks[f"routes_{route_group}"] = "ok" if is_mounted else "fail"
    if deps.health is not None:
        try:
            checker = deps.health
            probe = getattr(checker, "async_check", None)
            if not callable(probe):
                probe = checker.check
            health_data = await asyncio.wait_for(probe(), timeout=PROBE_TIMEOUT_SECONDS)
            _absorb_health_checker(checks, details, health_data)
        except asyncio.TimeoutError:
            checks["health_checker"] = "fail"
            details["health_checker"] = f"health check timeout after {PROBE_TIMEOUT_SECONDS}s"
        except Exception as exc:  # noqa: BLE001
            checks["health_checker"] = "fail"
            details["health_checker"] = f"{type(exc).__name__}: {exc}"[:300]
    has_fail = any(v == "fail" for v in checks.values())
    has_degraded = any(v == "degraded" for v in checks.values())
    status_code = 503 if has_fail else 200
    overall = "not_ready" if has_fail else ("degraded" if has_degraded else "ready")
    return JSONResponse({
        "status": overall,
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "service": "unique-you-api",
        "version": "3.1.0",
        "environment": "production" if is_production() else "development",
        "checks": {
            k: ({"status": v, "detail": details[k]} if k in details else {"status": v})
            for k, v in checks.items()
        },
    }, status_code=status_code)
def _absorb_health_checker(checks: dict[str, str], details: dict[str, str], health_data: dict) -> None:
    from observability.health import HealthStatus, normalize_status
    overall = normalize_status(health_data.get("status"))
    component_results: dict = health_data.get("checks", {}) or {}
    if overall == HealthStatus.HEALTHY.value:
        checks["health_checker"] = "ok"
        return
    if overall != HealthStatus.DEGRADED.value:
        checks["health_checker"] = "fail"
        details["health_checker"] = f"health checker overall={overall}"
        return
    degraded_names = [
        name for name, result in component_results.items()
        if isinstance(result, dict) and (
            not result.get("connected", result.get("available", True)) or result.get("degraded")
        )
    ]
    unattributed = [n for n in degraded_names if n not in DEGRADABLE_COMPONENTS]
    if unattributed or not degraded_names:
        checks["health_checker"] = "fail"
        details["health_checker"] = f"required components degraded: {sorted(unattributed) or 'unattributed'}"
        return
    for n in degraded_names:
        checks[f"health_{n}"] = "degraded"
        details[f"health_{n}"] = str(component_results[n].get("error", "degraded"))[:200]
@health_router.get("/api/metrics")
async def prometheus_metrics(_auth: bool = Security(verify_api_key_dep)):
    from observability.metrics import collect_metrics_text
    return Response(
        content=collect_metrics_text(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
