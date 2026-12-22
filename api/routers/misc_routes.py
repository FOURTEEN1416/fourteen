from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import verify_api_key_dep
from api.auth_jwt import (
    get_current_user,
    get_current_user_id,
    require_role,
    resolve_principal_from_request,
)
from api.database import User, get_db
from api.deps import deps
from api.main_routes import ConfigUpdateRequest, _sanitize_config
from api.routers.character_routes import require_character_access
from llm_provider import reconfigure_llm
from observability.logging_setup import ring_buffer
from utils.local_time import to_api_utc

logger = logging.getLogger("api.routers.misc_routes")
router = APIRouter(tags=["misc"])
def _memory_scope_prefix(request: Request) -> str | None:
    auth = str(request.headers.get("Authorization") or "")
    if not auth.startswith("Bearer "):
        return None
    principal = getattr(request.state, "auth_principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="无效的登录凭证")
    if principal.role == "admin":
        if getattr(request.state, "admin_global_view", False):
            return None
        return f"{principal.user_id}:"
    return f"{principal.user_id}:"
async def memory_scope(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> str | None:
    request.state.auth_principal = await resolve_principal_from_request(request, db)
    return _memory_scope_prefix(request)
@router.get("/api/stats")
async def stats(
    _auth: bool = Security(verify_api_key_dep),
    scope: str | None = Depends(memory_scope),
):
    orch = deps.orch
    sessions = deps.sessions
    stats_data: dict[str, Any] = {"status": "ok"}
    if orch:
        stats_data["has_orchestrator"] = True
        if orch._emotion:
            stats_data["emotion"] = orch._emotion.health_check()
        if orch._memory:
            stats_data["working_count"] = orch._memory.working.count()
        if sessions:
            stats_data["active_sessions"] = sessions.active_count
    if scope is not None:
        shrunk: dict[str, Any] = {"status": "ok"}
        if "working_count" in stats_data:
            shrunk["working_count"] = stats_data["working_count"]
        return shrunk
    return stats_data
@router.get("/api/stats/dashboard")
async def get_dashboard_stats(
    _auth: bool = Security(verify_api_key_dep),
    scope: str | None = Depends(memory_scope),
):
    orch = deps.orch
    emotion_current = "-"
    affinity = 0
    affinity_name = ""
    energy = 0
    chats_today = 0
    facts_count = 0
    sys_status = "unknown"
    uptime = 0
    training_state = deps.training_mgr.get_state()
    training_info = {
        "status": training_state["status"],
        "progress": training_state["progress"],
        "loss": training_state["loss"],
        "extracted_turns": training_state["extracted_turns"],
        "cleaned_turns": training_state.get("cleaned_turns", 0),
    }
    now = time.time()
    cache = deps.wechat_status_cache
    wechat_info: dict[str, Any] = {"connected": False}
    if cache["data"] is not None and (now - cache["ts"]) < deps.WECHAT_STATUS_TTL:
        wechat_info = cache["data"]
    else:
        try:
            from wechat_direct.connector_registry import get_registry
            from wechat_direct.wechat_connector import get_wechat_state
            state = get_wechat_state()
            online = get_registry().online_count()
            wechat_info = {
                "connected": bool(state.get("connected")) or online > 0,
                "uptime_seconds": state.get("uptime_seconds", 0),
                "bot_id": state.get("bot_id", ""),
                "messages_today": state.get("messages_today", 0),
                "reconnect_attempts": state.get("reconnect_attempts", 0),
                "online_channels": online,
            }
            cache["data"] = wechat_info
            cache["ts"] = now
        except Exception as e:
            logger.debug("Failed to get wechat status for dashboard: %s", e)
    try:
        if orch:
            emotion = (orch.components.get("emotion") if hasattr(orch, "components")
                       else getattr(orch, "_emotion", None))
            memory = (orch.components.get("memory") if hasattr(orch, "components")
                      else getattr(orch, "_memory", None))
            if emotion:
                es = emotion.state
                emotion_current = es.primary_emotion.value if hasattr(es.primary_emotion, "value") else str(es.primary_emotion)
                affinity = getattr(es, "affinity", 0)
                energy = getattr(es, "energy", 0)
                get_level_name = getattr(emotion, "get_affinity_level_name", None)
                if callable(get_level_name):
                    try:
                        affinity_name = str(get_level_name() or "")
                    except Exception:
                        affinity_name = ""
            if memory:
                try:
                    structured = getattr(memory, "structured_memory", None)
                    if structured:
                        chats_today = await asyncio.to_thread(structured.count_chats_today)
                        if hasattr(structured, "count_facts"):
                            facts_count = await asyncio.to_thread(
                                structured.count_facts, owner_prefix=scope
                            )
                except Exception as e:
                    logger.debug("Failed to get memory stats for dashboard: %s", e)
    except Exception as e:
        logger.debug("Failed to get emotion/memory stats for dashboard: %s", e)
    if deps.health:
        try:
            health_data = deps.health.check()
            sys_status = health_data.get("status", "unknown")
            uptime = health_data.get("uptime_seconds", 0)
        except Exception as e:
            logger.debug("Failed to get health check for dashboard: %s", e)
    if scope is not None:
        return {
            "today_chats": chats_today,
            "recent_memories": facts_count,
            "affinity": affinity,
            "affinity_name": affinity_name,
            "energy": energy,
            "current_emotion": emotion_current,
        }
    return {
        "today_chats": chats_today,
        "recent_memories": facts_count,
        "affinity": affinity,
        "affinity_name": affinity_name,
        "energy": energy,
        "current_emotion": emotion_current,
        "system_status": sys_status,
        "uptime_seconds": uptime,
        "wechat_connected": wechat_info.get("connected", False),
        "wechat": wechat_info,
        "training": training_info,
    }
class DiarySeedRequest(BaseModel):
    date: str
    summary: str = Field(min_length=1, max_length=8000)
@router.post("/api/memory/diary/seed")
async def seed_diary(
    req: DiarySeedRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    import re as _re
    if not _re.match(r"^\d{4}-\d{2}-\d{2}$", req.date):
        raise HTTPException(status_code=400, detail="date 格式须为 YYYY-MM-DD")
    orch = deps.orch
    mem = orch.components.get("memory") if orch and orch.components else None
    ds = getattr(mem, "ds", None)
    if ds is None:
        raise HTTPException(status_code=503, detail="Diary summarizer not initialized")
    ds.save_summary(req.date, req.summary.strip())
    return {"status": "seeded", "date": req.date}
@router.get("/api/characters/{character_id}/important-dates")
async def get_important_dates(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict | None = Depends(require_character_access),
):
    from utils.important_dates import load_dates
    return {"dates": load_dates(character_id)}
class ImportantDateItem(BaseModel):
    name: str
    date: str
    kind: str = "custom"
class ImportantDatesUpdate(BaseModel):
    dates: list[ImportantDateItem]
@router.put("/api/characters/{character_id}/important-dates")
async def update_important_dates(
    character_id: str,
    req: ImportantDatesUpdate,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict | None = Depends(require_character_access),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from utils.important_dates import save_dates
    save_dates(character_id, [d.model_dump() for d in req.dates])
    return {"status": "saved", "count": len(req.dates)}
async def _audit_global_read(request: Request, db: AsyncSession, action: str) -> None:
    principal = getattr(request.state, "auth_principal", None)
    if principal is None or principal.role != "admin":
        return
    from api.audit import record_operator_audit
    await record_operator_audit(db, admin_id=principal.user_id, action=action)
@router.get("/api/memory/diary")
async def memory_diary(
    request: Request,
    limit: int = Query(default=10, le=60),
    _auth: bool = Security(verify_api_key_dep),
    prefix: str | None = Depends(memory_scope),
    db: AsyncSession = Depends(get_db),
):
    if prefix is None:
        await _audit_global_read(request, db, "read_global_diary")
    orch = deps.orch
    mem = orch.components.get("memory") if orch and orch.components else None
    ds = getattr(mem, "ds", None)
    if ds is None:
        return {"entries": []}
    try:
        summaries = ds.get_all_summaries() or {}
        items = sorted(summaries.items(), key=lambda kv: str(kv[0]).rsplit("|", 1)[-1], reverse=True)
        if prefix is not None:
            items = [kv for kv in items if str(kv[0]).startswith(prefix)]
        entries = []
        for d, s in items[:limit]:
            key = str(d)
            entry: dict[str, Any] = {"date": key.rsplit("|", 1)[-1], "summary": s}
            if prefix is None:
                owner_seg = key.split("|", 1)[0].split(":", 1)[0]
                entry["owner_user_id"] = int(owner_seg) if owner_seg.isdigit() else None
            entries.append(entry)
        return {"entries": entries}
    except Exception:
        logger.warning("读取日记失败", exc_info=True)
        return {"entries": []}
@router.get("/api/memory/facts")
async def memory_facts(
    request: Request,
    category: str | None = None,
    limit: int = Query(default=50, le=500),
    _auth: bool = Security(verify_api_key_dep),
    prefix: str | None = Depends(memory_scope),
    db: AsyncSession = Depends(get_db),
):
    if prefix is None:
        await _audit_global_read(request, db, "read_global_facts")
    orch = deps.orch
    if orch and orch._memory:
        if prefix is None:
            rows = orch._memory.semantic.get_facts(category, limit=limit)
        else:
            sm = getattr(orch._memory, "structured_memory", None)
            rows = sm.get_facts(category, limit=limit, owner_prefix=prefix) if sm else []
        out = []
        for row in rows:
            item = dict(row)
            for key in ("created_at", "updated_at", "last_seen_at"):
                if item.get(key):
                    item[key] = to_api_utc(item[key])
            out.append(item)
        return {"facts": out}
    return {"facts": []}
def _logs_user_id(current_user: User) -> int | None:
    return None if current_user.role == "admin" else current_user.id
@router.get("/api/logs")
async def get_logs(
    limit: int = Query(default=100, le=200),
    level: str = Query(default="all"),
    search: str = Query(default=""),
    _auth: bool = Security(verify_api_key_dep),
    current_user: User = Security(get_current_user),
):
    return {
        "logs": ring_buffer.get_recent(
            limit=limit,
            level=level,
            search=search,
            user_id=_logs_user_id(current_user),
        )
    }
@router.get("/api/config")
async def get_config(
    _auth: bool = Security(verify_api_key_dep),
    _user: int = Security(get_current_user_id),
    scope: str | None = Depends(memory_scope),
):
    if scope is not None:
        return {"scope": "user"}
    cfg = deps.config
    if cfg:
        if hasattr(cfg, "get_config_dict"):
            resp = _sanitize_config(cfg.get_config_dict())
        else:
            resp = _sanitize_config(cfg.config.model_dump())
        if hasattr(cfg, "status"):
            resp["config_status"] = cfg.status()
        if hasattr(cfg, "capability_declaration"):
            resp["field_status"] = cfg.capability_declaration()
        return resp
    return {}
@router.post("/api/config")
async def save_config(
    req: ConfigUpdateRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    cfg = deps.config
    if not cfg:
        raise HTTPException(503, "Config manager not initialized")
    try:
        components = getattr(deps.orch, "components", None) if deps.orch else None
        receipt = cfg.save_with_receipt(req.config, live_components=components)
        updated = receipt["config"]
        if "llm" in req.config and hasattr(updated, "llm"):
            await reconfigure_llm(updated.llm)
            receipt["applied_live"].append("llm")
            try:
                from cache.llm_cache import refresh_llm_cache
                cache_cfg = getattr(updated.llm, "cache", None) or {}
                refresh_llm_cache(
                    enabled=(cache_cfg.get("enabled", True) is not False),
                    ttl=int(cache_cfg.get("ttl", 604800) or 604800),
                )
            except Exception:  # noqa: BLE001
                logger.warning("apply llm.cache live config failed", exc_info=True)
        resp = _sanitize_config(cfg.get_config_dict())
        resp["save_receipt"] = {
            key: receipt[key]
            for key in (
                "persisted_version",
                "effective_version",
                "in_sync",
                "applied_live",
                "restart_required",
                "unsupported",
                "field_status",
            )
        }
        return resp
    except (ValueError, TypeError, KeyError, AttributeError):
        logger.exception("Config save failed")
        raise HTTPException(400, "Invalid config") from None
def _sanitize_llm_config(cfg: dict | None) -> dict | None:
    if not cfg:
        return None
    return _sanitize_config(cfg)
class RoleplayConfigRequest(BaseModel):
    # 新字段 mode=guard/unguarded；旧字段 tavern_mode 布尔兼容。
    mode: str | None = None
    tavern_mode: bool | None = None
def _roleplay_global_mode() -> str:
    from utils.tavern_mode import ROLEPLAY_UNGUARDED, normalize_mode
    cfg = deps.config
    roleplay = getattr(getattr(cfg, "config", None), "roleplay", None) if cfg else None
    if roleplay is not None:
        if getattr(roleplay, "mode", None):
            return normalize_mode(roleplay.mode)
        return ROLEPLAY_UNGUARDED if bool(getattr(roleplay, "tavern_mode", True)) else "guard"
    return ROLEPLAY_UNGUARDED
@router.get("/api/roleplay/config")
async def get_roleplay_config(
    _auth: bool = Security(verify_api_key_dep),
    _user: int = Security(get_current_user_id),
):
    mode = _roleplay_global_mode()
    return {"mode": mode, "tavern_mode": mode == "unguarded"}
@router.post("/api/roleplay/config")
async def save_roleplay_config(
    req: RoleplayConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from utils.tavern_mode import ROLEPLAY_UNGUARDED, normalize_mode
    cfg = deps.config
    if not cfg:
        raise HTTPException(503, "Config manager not initialized")
    if req.mode is not None:
        mode = normalize_mode(req.mode)
    elif req.tavern_mode is not None:
        mode = ROLEPLAY_UNGUARDED if req.tavern_mode else "guard"
    else:
        raise HTTPException(400, "缺少 mode 或 tavern_mode")
    try:
        receipt = cfg.save_with_receipt({
            "roleplay": {"mode": mode, "tavern_mode": mode == "unguarded"},
        })
    except (ValueError, TypeError, KeyError, AttributeError):
        logger.exception("Roleplay config save failed")
        raise HTTPException(400, "Invalid config") from None
    return {
        "status": "ok",
        "mode": mode,
        "tavern_mode": mode == "unguarded",
        "persisted_version": receipt.get("persisted_version"),
        "in_sync": receipt.get("in_sync"),
    }
@router.get("/api/user/llm-config")
async def get_user_llm_config(
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    user_cfg = _sanitize_llm_config(user.llm_config)
    if user_cfg:
        return {"source": "user", "llm": user_cfg}
    cfg = deps.config
    if cfg:
        if hasattr(cfg, "get_config_dict"):
            global_llm = cfg.get_config_dict().get("llm", {})
        else:
            global_llm = cfg.config.model_dump().get("llm", {})
        return {"source": "global", "llm": _sanitize_config(global_llm)}
    return {"source": "none", "llm": {}}
def _validate_llm_config_payload(llm_cfg: dict) -> None:
    import json as _json
    blob = _json.dumps(llm_cfg, ensure_ascii=False)
    if len(blob.encode("utf-8")) > 64 * 1024:
        raise ValueError("llm 配置过大（>64KB）")
    def _depth(o: Any, d: int = 0) -> int:
        if d > 8:
            return d
        if isinstance(o, dict):
            return max(( _depth(v, d + 1) for v in o.values()), default=d)
        if isinstance(o, list):
            return max((_depth(v, d + 1) for v in o), default=d)
        return d
    if _depth(llm_cfg) > 8:
        raise ValueError("llm 配置嵌套过深（>8 层）")
@router.post("/api/user/llm-config")
async def save_user_llm_config(
    req: ConfigUpdateRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    llm_cfg = req.config.get("llm") if isinstance(req.config, dict) else None
    if not llm_cfg or not isinstance(llm_cfg, dict):
        raise HTTPException(400, "Missing 'llm' in config")
    try:
        _validate_llm_config_payload(llm_cfg)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    existing = user.llm_config or {}
    if not llm_cfg.get("api_key") and existing.get("api_key"):
        llm_cfg["api_key"] = existing["api_key"]
    user.llm_config = llm_cfg
    await db.commit()
    try:
        from llm_provider import invalidate_user_llm
        invalidate_user_llm(user_id)
    except Exception as e:
        logger.warning("Failed to invalidate user %s LLM cache: %s", user_id, e)
    logger.info("User %s updated LLM config (provider=%s)", user_id, llm_cfg.get("provider", "auto"))
    return {"source": "user", "llm": _sanitize_llm_config(user.llm_config)}
class LlmConfigTestRequest(BaseModel):
    config: dict[str, Any]
@router.post("/api/user/llm-config/test")
async def test_user_llm_config(
    req: LlmConfigTestRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, user_id)
    llm_cfg = req.config.get("llm") if isinstance(req.config, dict) else None
    if not llm_cfg or not isinstance(llm_cfg, dict):
        raise HTTPException(400, "Missing 'llm' in config")
    existing = (user.llm_config or {}) if user else {}
    if not str(llm_cfg.get("api_key") or "").strip() and existing.get("api_key"):
        llm_cfg = {**llm_cfg, "api_key": existing["api_key"]}
    provider = str(llm_cfg.get("provider") or "").strip() or "auto"
    if provider == "auto":
        from llm_provider.multi_provider_gateway import (
            MultiProviderGateway,
            _is_error_reply,
        )
        started = time.perf_counter()
        try:
            backend = MultiProviderGateway(inherit_platform=True)
            if not backend.provider_keys:
                return {
                    "ok": False,
                    "latency_ms": 0,
                    "provider": "auto",
                    "error": "平台自动回退链没有可用供应商（未配置 API Key）",
                }
            reply = await asyncio.wait_for(
                backend.chat(
                    "ping",
                    system_prompt="连接测试，请直接回复 pong",
                    max_tokens=16,
                    temperature=0.0,
                    timeout=15.0,
                ),
                timeout=25.0,
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            text = str(reply or "").strip()
            if _is_error_reply(text):
                return {
                    "ok": False,
                    "latency_ms": latency_ms,
                    "provider": backend.current_provider_key or "auto",
                    "error": text[:300] or "平台链未返回有效内容",
                }
            return {
                "ok": bool(text),
                "latency_ms": latency_ms,
                "provider": backend.current_provider_key,
                "preview": text[:60] or "（空响应）",
            }
        except Exception as exc:  # noqa: BLE001 — 平台链失败就地回显
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "provider": "auto",
                "error": f"平台自动回退链不可用：{exc}"[:300],
            }
    from llm_provider import _build_backend
    started = time.perf_counter()
    try:
        backend = _build_backend(provider, llm_cfg, None, inherit_platform=False)
    except Exception as exc:  # noqa: BLE001 — 构造期校验失败就地回显（SSRF/缺 Key/幽灵链）
        return {"ok": False, "latency_ms": 0, "error": f"配置校验失败：{exc}"[:300]}
    try:
        reply = await asyncio.wait_for(
            backend.chat("ping", system_prompt="连接测试，请直接回复 pong", timeout=15.0),
            timeout=25.0,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        text = str(reply or "").strip()
        return {"ok": bool(text), "latency_ms": latency_ms, "preview": text[:60]}
    except Exception as exc:  # noqa: BLE001 — 供应商侧失败（超时/401/429…）就地回显
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {"ok": False, "latency_ms": latency_ms, "error": str(exc)[:300]}
@router.get("/api/channels")
async def list_channels(
    _auth: bool = Security(verify_api_key_dep),
    current_user: User = Security(get_current_user),
):
    user_id = current_user.id
    is_admin = current_user.role == "admin"
    sessions = deps.sessions
    channels = [
        {"id": "web", "name": "Web 控制台", "type": "web", "status": "connected", "desc": "当前浏览器 WebSocket", "meta": "在线"},
        {"id": "api", "name": "REST API", "type": "api", "status": "connected", "desc": "HTTP API 接口", "meta": "端口 8000"},
    ]
    try:
        from wechat_direct.wechat_connector import get_wechat_state
        state = get_wechat_state(user_id=user_id)
        if state.get("connected"):
            uptime = state.get("uptime_seconds", 0) or 0
            channels.append({
                "id": "wechat", "name": "我的微信", "type": "wechat",
                "status": "connected", "desc": "你的独立微信通道",
                "meta": f"在线 {uptime:.0f}s",
            })
        else:
            channels.append({
                "id": "wechat", "name": "我的微信", "type": "wechat",
                "status": "disconnected", "desc": "尚未连接你的微信", "meta": "",
            })
    except Exception as e:  # noqa: BLE001
        logger.debug("读取用户微信通道失败: %s", e)
        channels.append({
            "id": "wechat", "name": "我的微信", "type": "wechat",
            "status": "disconnected", "desc": "尚未连接你的微信", "meta": "",
        })
    if sessions:
        active = sessions.get_active_sessions("" if is_admin else str(user_id))
        for ses_id in active:
            ses_data = sessions.get_session(ses_id)
            if not ses_data:
                continue
            ch_type = ses_data.get("channel", ses_data.get("channel_type", "unknown"))
            if ch_type not in [c["id"] for c in channels]:
                channels.append({"id": ch_type, "name": ch_type.capitalize(),
                                 "status": "connected", "desc": f"活跃会话 {ses_id[:8]}...", "meta": "在线"})
    return {"channels": channels}
@router.get("/api/routes")
async def list_routes(
    request: Request,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    routes = []
    for route in request.app.routes:
        if hasattr(route, "path") and hasattr(route, "methods"):
            routes.append({"path": route.path, "methods": list(route.methods)})
        elif hasattr(route, "original_router"):
            for sub in route.original_router.routes:
                if hasattr(sub, "path") and hasattr(sub, "methods"):
                    routes.append({"path": sub.path, "methods": list(sub.methods)})
    return {"routes": routes, "total": len(routes)}
