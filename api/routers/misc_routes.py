"""
杂项路由 — 系统查询/管理/看板/通道列表

来源：原 api.main_routes.py L144/152/191/344/387/395/431/442/935/985/1307 共 10 端点

依赖：
- deps.health / deps.training_mgr / deps.config / deps.sessions
- 共享常量/Helper/ConfigUpdateRequest 模型来自 api.main_routes
"""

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

# 角色资源归属唯一 owner 在 character_routes（角色域）；此处只挂同一依赖，
# 不实现其业务（W1 任务 3：其他域路由仅添加同一授权依赖）。
from api.routers.character_routes import require_character_access
from llm_provider import reconfigure_llm
from observability.logging_setup import ring_buffer
from utils.local_time import to_api_utc

logger = logging.getLogger("api.routers.misc_routes")

router = APIRouter(tags=["misc"])


def _memory_scope_prefix(request: Request) -> str | None:
    """普通 JWT 用户的数据面归属前缀（user_key 以 "user_id:" 开头）。

    返回 None = 不限制：管理员主体，或机器侧纯 API Key（无 Bearer）。

    角色判定只认 `request.state.auth_principal`（由 `memory_scope` /
    `get_optional_principal` 一次校验写入的**库内**主体）；**不再**独立解码
    token 取 role 声明——降权后 token 里的 role 只是陈旧副本，据此放行等于
    降权无效（W1 缺陷 A）。有 Bearer 却没有主体 = 依赖未接线，fail-closed。
    """
    auth = str(request.headers.get("Authorization") or "")
    if not auth.startswith("Bearer "):
        return None
    principal = getattr(request.state, "auth_principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="无效的登录凭证")
    if principal.role == "admin":
        # V2-1（D20-⑥ 2026-10-29）：admin 默认**收窄**到本人前缀；仅显式开启
        # 「全局运维视图」（operator_prefs 开关，由 resolve_principal_from_request
        # 落 request.state.admin_global_view）才放行全库。开关读失败按收窄处理。
        if getattr(request.state, "admin_global_view", False):
            return None
        return f"{principal.user_id}:"
    return f"{principal.user_id}:"


async def memory_scope(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> str | None:
    """数据面归属前缀依赖（唯一 owner）：一次校验主体后由 `_memory_scope_prefix` 投影。

    停用 / 删除 / 改密后的旧 token 在这里直接 401（不进入业务读域）。
    """
    request.state.auth_principal = await resolve_principal_from_request(request, db)
    return _memory_scope_prefix(request)


# ═══════════════════════════════════════════════════════
# Stats / Dashboard
# 健康检查路由 (/api/health, /api/ready) 已迁移至 api/health_routes.py
# ═══════════════════════════════════════════════════════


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
        # SEC-P0 读面收缩：普通用户只保留无害全局计数 —— 前端 StatusCenter
        # （MemorySystemCard 直连 /stats）仅消费 working_count；引擎健康详情
        # （emotion）与全局活跃会话数不外泄。admin / 机器 key 走全量（scope=None）。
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
        # P1-审查 item32：旧实现 `await get_wechat_status()` 绕过 FastAPI DI 直调
        # 路由函数 —— credentials 默认 None → 内部抛 401 被 except 吞 →
        # 恒 disconnected，且失败值还被写入缓存毒一个 TTL 周期。
        # 管理台语义改读真源：遗留全局通道状态 + 注册表在线通道数。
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
                # NEW-5①：好感度真源是 0-8 档位序数，前端按 0-100 刻度解读恒「陌生」。
                # 回引擎档名（「朋友/恋人/…」）让前端直读，不再自行换算刻度。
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
                        # P1-10（2026-09-21 审查修复）：count_* 是同步 SQLite 查询，
                        # 走记忆**共享连接**——旧实现直接在事件循环上跑，与聊天路径
                        # 的 DB 写争锁时会阻塞整条循环。挪到线程池。
                        chats_today = await asyncio.to_thread(structured.count_chats_today)
                        if hasattr(structured, "count_facts"):
                            # NEW-5②：普通用户按数据面前缀计数（隔离口径），admin 全库。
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
        # SEC-P0 读面收缩：普通用户只保留陪伴态计数（StatusCenter 消费
        # current_emotion/affinity/recent_memories）；wechat 块（bot_id/消息量/
        # 重连计数/在线通道）、训练管线与系统运行面（status/uptime）不外泄。
        # admin / 机器 key 走全量（scope=None）。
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


# ═══════════════════════════════════════════════════════
# Memory Facts
# ═══════════════════════════════════════════════════════


class DiarySeedRequest(BaseModel):
    date: str  # YYYY-MM-DD
    summary: str = Field(min_length=1, max_length=8000)


@router.post("/api/memory/diary/seed")
async def seed_diary(
    req: DiarySeedRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    """注入/覆盖某日角色日记（T3：补 W4 冒烟降级缺口——日记此前只能由每日维护自动生成）。"""
    import re as _re

    if not _re.match(r"^\d{4}-\d{2}-\d{2}$", req.date):
        raise HTTPException(status_code=400, detail="date 格式须为 YYYY-MM-DD")
    orch = deps.orch
    mem = orch.components.get("memory") if orch and orch.components else None
    ds = getattr(mem, "ds", None)
    if ds is None:
        raise HTTPException(status_code=503, detail="Diary summarizer not initialized")

    # 只调用一次：若 ds 为 _legacy 版（带 _structured_memory），save_summary 内部已落
    # DB（INSERT OR REPLACE）；若为生产版（仅存内存 _daily_summaries），此处也无 DB
    # 连接可补写。旧实现先调一次、再在 _legacy 分支又调一次造成**重复落库**。
    ds.save_summary(req.date, req.summary.strip())
    return {"status": "seeded", "date": req.date}


@router.get("/api/characters/{character_id}/important-dates")
async def get_important_dates(
    character_id: str,
    _auth: bool = Security(verify_api_key_dep),
    _owned: dict | None = Depends(require_character_access),
):
    """重要日期（生日/纪念日/自定义；候选 D）。"""
    from utils.important_dates import load_dates

    return {"dates": load_dates(character_id)}


class ImportantDateItem(BaseModel):
    name: str
    date: str  # MM-DD 或 YYYY-MM-DD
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
    """admin 操作员的全局读留痕（NEW-21：审计先行；机器 key 无主体不留）。"""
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
    """角色日记（每日摘要，daily_summaries 表；候选 B）。"""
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
            # 日记键形如 user_key|date，user_key 形如 "4:peer" —— 按归属前缀过滤
            items = [kv for kv in items if str(kv[0]).startswith(prefix)]
        entries = []
        for d, s in items[:limit]:
            key = str(d)
            # V2-6③：只回纯日期，内部键不外泄。
            entry: dict[str, Any] = {"date": key.rsplit("|", 1)[-1], "summary": s}
            if prefix is None:
                # V2-1①：admin 全局视图需要归属标注——只给数字 owner id（不回原始键），
                # 前端用 adminListUsers 映射用户名；普通用户路径不附该字段。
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
        # 2026-11-21 时间口径统一批：user_facts 三列均为 UTC naive，API 边界补 +00:00。
        out = []
        for row in rows:
            item = dict(row)
            for key in ("created_at", "updated_at", "last_seen_at"):
                if item.get(key):
                    item[key] = to_api_utc(item[key])
            out.append(item)
        return {"facts": out}
    return {"facts": []}


# ═══════════════════════════════════════════════════════
# Logs (admin only)
# ═══════════════════════════════════════════════════════


def _logs_user_id(current_user: User) -> int | None:
    """管理员可查看全量日志，普通用户只能查看本账号相关日志。"""
    return None if current_user.role == "admin" else current_user.id


@router.get("/api/logs")
async def get_logs(
    limit: int = Query(default=100, le=200),
    level: str = Query(default="all"),
    search: str = Query(default=""),
    _auth: bool = Security(verify_api_key_dep),
    current_user: User = Security(get_current_user),
):
    # 非管理员仅返回本账号相关的日志条目（依赖 UserContextMiddleware 注入 user_id）
    return {
        "logs": ring_buffer.get_recent(
            limit=limit,
            level=level,
            search=search,
            user_id=_logs_user_id(current_user),
        )
    }


# ═══════════════════════════════════════════════════════
# Config (read for all authenticated users; write admin only)
# ═══════════════════════════════════════════════════════


@router.get("/api/config")
async def get_config(
    _auth: bool = Security(verify_api_key_dep),
    _user: int = Security(get_current_user_id),
    scope: str | None = Depends(memory_scope),
):
    if scope is not None:
        # SEC-P0 读面收缩：全局配置是 admin 面 —— 前端普通用户页走
        # /api/user/llm-config（SettingsLLM 按 isAdmin 分流拉取）。不 403 而是
        # 200 收缩：W1 契约把 viewer 的 200 钉为停用账号检测依赖面，一刀切
        # 403 会打断该检测链。机器 key（无 Bearer）仍被 get_current_user_id 401。
        return {"scope": "user"}
    cfg = deps.config
    if cfg:
        if hasattr(cfg, "get_config_dict"):
            resp = _sanitize_config(cfg.get_config_dict())
        else:
            resp = _sanitize_config(cfg.config.model_dump())
        # W6 缺陷 A：版本可说明——磁盘持久版本 vs 本 worker 已应用版本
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
        # W6 缺陷 A 根治：保存基于锁内磁盘最新版本（多 worker 不再互相覆盖）；
        # live 字段保存即应用本进程组件，回执如实区分 persisted/effective。
        components = getattr(deps.orch, "components", None) if deps.orch else None
        receipt = cfg.save_with_receipt(req.config, live_components=components)
        updated = receipt["config"]
        if "llm" in req.config and hasattr(updated, "llm"):
            await reconfigure_llm(updated.llm)
            receipt["applied_live"].append("llm")
            # 2026-12-10：缓存开关/时长保存后立即应用到运行中的单例，无需重启。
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
        # 保存失败：磁盘未写入、本进程未应用——绝不返回「已生效」形态
        logger.exception("Config save failed")
        raise HTTPException(400, "Invalid config") from None


# ═══════════════════════════════════════════════════════
# 用户级 LLM 配置（多用户 API Key 隔离）
# ═══════════════════════════════════════════════════════


def _sanitize_llm_config(cfg: dict | None) -> dict | None:
    """脱敏用户级 LLM 配置。

    SEC-P0：旧实现只掩顶层 ``api_key``，``providers.<name>.api_key`` 等任意
    层级敏感键会明文回显。改复用 main_routes 的递归掩码真源 ``_sanitize_config``
    （SENSITIVE_FIELDS/SENSITIVE_SUFFIXES 全层级生效），非敏感字段不受波及。
    """
    if not cfg:
        return None
    return _sanitize_config(cfg)


@router.get("/api/user/llm-config")
async def get_user_llm_config(
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """读取当前用户的 LLM 配置。若用户未配置，回退到全局默认（admin 配置）。"""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")

    user_cfg = _sanitize_llm_config(user.llm_config)
    if user_cfg:
        return {"source": "user", "llm": user_cfg}

    # 回退到全局默认
    cfg = deps.config
    if cfg:
        if hasattr(cfg, "get_config_dict"):
            global_llm = cfg.get_config_dict().get("llm", {})
        else:
            global_llm = cfg.config.model_dump().get("llm", {})
        return {"source": "global", "llm": _sanitize_config(global_llm)}
    return {"source": "none", "llm": {}}


def _validate_llm_config_payload(llm_cfg: dict) -> None:
    """用户 LLM 配置写入钳制（2026-10-13 BYOK 红队 H3）。

    探针实证：save_user_llm_config 此前对 req.config 任意 JSON 全收——
    5120KB junk 可直落 users.llm_config 行（SQLite 行放大 + 读侧脱敏开销）。
    钳制：总序列化 ≤64KB、嵌套 ≤8 层。违规 raise ValueError（端点转 400）。
    """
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
    """保存当前用户的 LLM 配置。普通用户可读写自己的配置，不再 403。"""
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")

    # 提取 LLM 配置块
    llm_cfg = req.config.get("llm") if isinstance(req.config, dict) else None
    if not llm_cfg or not isinstance(llm_cfg, dict):
        raise HTTPException(400, "Missing 'llm' in config")

    # BYOK 红队 H3：写入前钳制（大小/嵌套），违规 400
    try:
        _validate_llm_config_payload(llm_cfg)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    # 合并：若新配置未提供 api_key（空字符串），保留原配置中的 api_key
    existing = user.llm_config or {}
    if not llm_cfg.get("api_key") and existing.get("api_key"):
        llm_cfg["api_key"] = existing["api_key"]

    user.llm_config = llm_cfg
    await db.commit()

    # 清除用户 LLM gateway 缓存，下次对话时按新配置重建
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
    """BYOK 连通性测试（NEW-13①，2026-10-29）：错 Key 当场报错，不再延迟到聊天才爆。

    走与真实对话完全相同的构造路径（``llm_provider._build_backend``，BYOK 全部
    fail-closed 校验——SSRF/幽灵链/凭证借用拦截原样生效），再发一次最小
    completion。**不触碰用户 gateway 缓存**（测试配置 ≠ 已保存配置）。
    错误一律 200 + ok=false（前端就地展示），不抛 4xx/5xx。
    """
    user = await db.get(User, user_id)
    llm_cfg = req.config.get("llm") if isinstance(req.config, dict) else None
    if not llm_cfg or not isinstance(llm_cfg, dict):
        raise HTTPException(400, "Missing 'llm' in config")
    # 未填新 Key 时用已保存的 Key 测试（与保存合并语义一致：空 = 保留原值）
    existing = (user.llm_config or {}) if user else {}
    if not str(llm_cfg.get("api_key") or "").strip() and existing.get("api_key"):
        llm_cfg = {**llm_cfg, "api_key": existing["api_key"]}

    provider = str(llm_cfg.get("provider") or "").strip() or "auto"
    if provider == "auto":
        # “自动回退”不是错误：它代表使用平台供应商链。直接对平台链发一次
        # 最小 ping，返回真实可用性与实际命中的供应商，避免旧实现让用户
        # 在默认选项上只看到一句“需要明确指定供应商”（截图里的 1 个错误）。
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


# ═══════════════════════════════════════════════════════
# Channels list (mixed web/api/wechat + active sessions)
# ═══════════════════════════════════════════════════════


@router.get("/api/channels")
async def list_channels(
    _auth: bool = Security(verify_api_key_dep),
    current_user: User = Security(get_current_user),
):
    """通道列表：微信项只反映**当前登录用户**自己的通道，不再广播全局 bot。

    SEC-P0：活跃会话列表同样按本人过滤（旧 ``get_active_sessions()`` 无
    user_id 条件，非静态通道类型的他人会话 id 前缀会进响应）；admin 全量
    （既有管理面契约）。角色取库内现值，不受 token 声明影响。
    """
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
        # 本人过滤：admin 不过滤（chat_routes 既有 str(user_id) 先例同型）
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


# ═══════════════════════════════════════════════════════
# Route introspection
# ═══════════════════════════════════════════════════════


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
            # FastAPI 0.139+ wraps included routers in _IncludedRouter
            for sub in route.original_router.routes:
                if hasattr(sub, "path") and hasattr(sub, "methods"):
                    routes.append({"path": sub.path, "methods": list(sub.methods)})
    return {"routes": routes, "total": len(routes)}
