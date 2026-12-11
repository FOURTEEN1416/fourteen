from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import verify_api_key_dep
from api.auth_jwt import get_current_user_id, require_role
from api.database import User, WechatBinding, get_db
from api.deps import deps
from api.main_routes import ProactiveConfigRequest
from utils.humanize_config import DELAY_MODE_PATTERN

logger = logging.getLogger("api.routers.training_routes")
router = APIRouter(tags=["training"])
@router.get("/api/training/status")
async def training_status(_auth: bool = Security(verify_api_key_dep)):
    try:
        import clone_training  # noqa: F401
        available = True
        desc = "风格提取管线已就绪（训练管线：提示词注入模式，无 LoRA 微调）"
    except ImportError:
        available = False
        desc = "风格提取模块未安装"
    return {"available": available, "description": desc, "steps": [
        "style_analyze", "tone_mimic_inject",
    ]}
@router.get("/api/training/progress")
async def get_training_progress(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    return deps.training_mgr.get_state()
def _live_tone_mimic():
    orch = deps.orch
    tone = orch.components.get("tone") if orch and orch.components else None
    if tone is not None:
        return tone
    from my_character.tone_mimic import ToneMimic
    chroma_path = str(Path(__file__).parent.parent.parent / "data" / "chroma_db")
    return ToneMimic(chroma_path=chroma_path)
def _training_dir() -> Path:
    return Path(__file__).parent.parent.parent / "data" / "training"
def _apply_cleaned_sync() -> dict:
    data_dir = _training_dir()
    cleaned_files = sorted(data_dir.glob("*_cleaned.json"))
    if not cleaned_files:
        raise FileNotFoundError("No cleaned dataset found; run /api/training/clean first")
    latest = cleaned_files[-1]
    with open(latest, encoding="utf-8") as f:
        cleaned = json.load(f)
    if not isinstance(cleaned, list):
        raise ValueError(f"清洗结果格式异常: {type(cleaned).__name__}")
    mimic = _live_tone_mimic()
    added = 0
    for conv in cleaned:
        if not isinstance(conv, dict):
            continue
        user_msg = (conv.get("user_msg") or conv.get("user") or "").strip()
        reply_msg = (conv.get("reply_msg") or conv.get("reply") or "").strip()
        if not user_msg or not reply_msg:
            continue
        mimic.add_conversation(
            user_msg, reply_msg,
            metadata={"source": "training_apply", "file": latest.name},
        )
        added += 1
    return {"status": "applied", "path": str(latest), "applied": added}
@router.post("/api/training/apply")
async def apply_clone(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    try:
        result = await asyncio.to_thread(_apply_cleaned_sync)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except (ValueError, OSError):
        logger.exception("Apply clone failed")
        raise HTTPException(status_code=500, detail="internal_error") from None
    deps.training_mgr.update(status="applied", step_name="克隆应用", progress=1.0)
    return result
@router.get("/api/proactive/state")
async def proactive_state(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    orch = deps.orch
    state: dict = {}
    if orch and orch._ase:
        state = orch._ase.health_check()
        from proactive.scheduler import ProactiveScheduler
        blk = (ProactiveScheduler._read_config_file() or {}).get("proactive") or {}
        state["paused"] = bool(blk.get("paused", getattr(orch._ase, "_paused", False)))
    rp = _plane()
    if rp is not None:
        state["runtime"] = rp.runtime_status("scheduler")
    return state
def _scheduler_or_none():
    return deps.orch.components.get("scheduler") if deps.orch else None
def _plane():
    try:
        from proactive import runtime_plane
        return runtime_plane
    except Exception as e:  # noqa: BLE001
        logger.debug("控制面不可用: %s", e)
        return None
def _file_quiet_hours() -> tuple[int, int]:
    from proactive.scheduler import ProactiveScheduler
    qh = (ProactiveScheduler._read_config_file() or {}).get("quiet_hours") or {}
    try:
        return (int(qh.get("start", 23)), int(qh.get("end", 7)))
    except (TypeError, ValueError):
        return (23, 7)
def _file_vault_config() -> dict:
    from proactive.scheduler import ProactiveScheduler
    vault = (ProactiveScheduler._read_config_file() or {}).get("vault") or {}
    return {
        "enabled": bool(vault.get("enabled", False)),
        "interval_minutes": int(vault.get("interval_minutes", 60)),
    }
def _hub_global_engine_values() -> dict:
    from utils.proactive_config import global_engine_values
    replay = None
    try:
        ase = getattr(deps.orch, "_ase", None) if deps.orch else None
        replay = (getattr(ase, "_replay", None) or {}).get("runtime_config")
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取 hub 全局运行时记账失败（用部署默认）: %s", exc)
        replay = None
    return global_engine_values(replay)
@router.get("/api/proactive/config")
async def get_proactive_config(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    orch = deps.orch
    if not orch or not orch._ase:
        raise HTTPException(503, "Proactive engine not initialized")
    config = orch._ase.get_runtime_config()
    global_engine = _hub_global_engine_values()
    for _key in (
        "threshold", "max_daily_messages",
        "min_interval_minutes", "cooldown_after_reply_minutes",
    ):
        config[_key] = global_engine[_key]
    scheduler = _scheduler_or_none()
    if scheduler is not None and hasattr(scheduler, "get_quiet_hours"):
        start, end = scheduler.get_quiet_hours()
    else:
        start, end = _file_quiet_hours()
    config["quiet_hours_start"] = start
    config["quiet_hours_end"] = end
    from utils.reply_mode import read_reply_mode, reply_mode_label
    _mode = read_reply_mode()
    config["reply_mode"] = _mode
    config["reply_mode_label"] = reply_mode_label(_mode)
    scheduler2 = _scheduler_or_none()
    if scheduler2 is not None and hasattr(scheduler2, "get_llm_proactive_config"):
        config["llm_proactive"] = scheduler2.get_llm_proactive_config()
    else:
        from proactive.llm_proactive import read_web_proactive_config
        config["llm_proactive"] = read_web_proactive_config()
    from proactive.frequency import (
        DICE_GATE_PRODUCTION_WIRED,
        empty_dice_gate_state,
        read_dice_gate_config,
    )
    config["dice_gate"] = read_dice_gate_config()
    config["dice_gate_effective"] = DICE_GATE_PRODUCTION_WIRED
    config.setdefault("dice_gate_state", empty_dice_gate_state())
    return config
@router.post("/api/proactive/config")
async def update_proactive_config(
    req: ProactiveConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    orch = deps.orch
    if not orch or not orch._ase:
        raise HTTPException(503, "Proactive engine not initialized")
    ase = orch._ase
    _engine_partial = {
        "threshold": req.threshold,
        "max_daily_messages": req.max_daily,
        "min_interval_minutes": req.min_interval_minutes,
        "cooldown_after_reply_minutes": req.cooldown_after_reply_minutes,
    }
    if any(v is not None for v in _engine_partial.values()):
        from utils.proactive_config import write_engine_globals
        try:
            write_engine_globals(**_engine_partial)
        except ValueError as exc:
            raise HTTPException(400, f"proactive 引擎参数非法: {exc}") from exc
        logger.info("主动消息引擎全局参数已持久化: %s", {
            k: v for k, v in _engine_partial.items() if v is not None
        })
    ase.apply_runtime_config(
        threshold=req.threshold,
        max_daily_messages=req.max_daily,
        min_interval_minutes=req.min_interval_minutes,
        cooldown_after_reply_minutes=req.cooldown_after_reply_minutes,
    )
    if req.quiet_hours_start is not None or req.quiet_hours_end is not None:
        from proactive.scheduler import ProactiveScheduler
        scheduler = _scheduler_or_none()
        if scheduler is not None and hasattr(scheduler, "get_quiet_hours"):
            cur_start, cur_end = scheduler.get_quiet_hours()
        else:
            cur_start, cur_end = _file_quiet_hours()
        new_start = req.quiet_hours_start if req.quiet_hours_start is not None else cur_start
        new_end = req.quiet_hours_end if req.quiet_hours_end is not None else cur_end
        if scheduler is not None and hasattr(scheduler, "set_quiet_hours"):
            scheduler.set_quiet_hours(new_start, new_end)
        else:
            ProactiveScheduler.write_config_file(quiet_hours=(new_start, new_end))
    reply_mode_written: dict[str, object] = {}
    if req.reply_mode is not None:
        from utils.reply_mode import write_reply_mode
        try:
            write_reply_mode(req.reply_mode)
        except (ValueError, OSError) as exc:
            logger.warning("回复模式写入失败: %s", exc)
            raise HTTPException(500, f"reply_mode 写入失败: {exc}") from exc
        reply_mode_written = {"reply_mode": req.reply_mode, "reply_mode_scope": "global"}
        logger.info("全局默认回复模式已切换: %s", req.reply_mode)
    if any(
        v is not None
        for v in (
            req.llm_proactive_enabled,
            req.llm_proactive_style_hint,
            req.llm_proactive_intensity,
            req.llm_proactive_respect_quiet,
            req.llm_proactive_character_hint,
            req.llm_proactive_jitter_seconds,
        )
    ):
        from proactive.scheduler import ProactiveScheduler
        payload = {
            "enabled": req.llm_proactive_enabled,
            "style_hint": req.llm_proactive_style_hint,
            "intensity": req.llm_proactive_intensity,
            "respect_quiet_hours": req.llm_proactive_respect_quiet,
            "character_hint": req.llm_proactive_character_hint,
            "jitter_seconds": req.llm_proactive_jitter_seconds,
        }
        ProactiveScheduler.write_config_file(
            llm_proactive={k: v for k, v in payload.items() if v is not None}
        )
        logger.info("LLM 主动决策配置已更新: %s", {k: v for k, v in payload.items() if v is not None})
    if req.dice_gate is not None:
        from proactive.frequency import write_dice_gate_config
        dice_payload = req.dice_gate.model_dump(exclude_none=True)
        if dice_payload:
            try:
                write_dice_gate_config(**dice_payload)
            except ValueError as exc:
                raise HTTPException(400, f"dice_gate 配置非法: {exc}") from exc
            logger.info("零 token 骰子闸配置已更新: %s", dice_payload)
    _rt_now = ase.get_runtime_config()
    logger.info(
        "Proactive config updated: threshold=%s max_daily=%s",
        _rt_now.get("threshold"), _rt_now.get("max_daily_messages"),
    )
    payload = {"status": "ok", "config": await get_proactive_config(_auth=True, _admin=_admin)}
    if reply_mode_written:
        payload.update(reply_mode_written)
    return payload
async def _user_session_key_for(user_id: int, db) -> str:
    from sqlalchemy import select
    uid = int(user_id)
    if db is None:
        return ""
    try:
        result = await db.execute(
            select(WechatBinding.wxid)
            .where(WechatBinding.user_id == uid)
            .order_by(WechatBinding.bound_at.desc())
        )
        wxid = str(result.scalars().first() or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("查询用户微信绑定失败 user=%s: %s", user_id, exc)
        return ""
    if wxid:
        return f"{uid}:{wxid}"
    try:
        from shisi.memory.legacy.structured_memory import StructuredMemory
        from utils.session_key import parse as parse_session_key
        memory = StructuredMemory()
        try:
            candidates = memory.identity_keys_by_prefix(f"{uid}:")
        finally:
            memory.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("身份组兜底解析失败 user=%s: %s", user_id, exc)
        return ""
    if not candidates:
        return ""
    owners = {
        parsed.owner
        for parsed in (parse_session_key(key) for key in candidates)
        if parsed.owner is not None
    }
    if not owners:
        return ""
    try:
        result = await db.execute(
            select(WechatBinding.user_id, WechatBinding.wxid).where(
                WechatBinding.user_id.in_(owners)
            )
        )
        bound = {(int(u), str(w).strip()) for u, w in result.all()}
    except Exception as exc:  # noqa: BLE001
        logger.debug("身份组兜底查绑定失败 user=%s: %s", user_id, exc)
        return ""
    for key in sorted(candidates):
        parsed = parse_session_key(key)
        if parsed.owner is not None and (parsed.owner, parsed.peer) in bound:
            return key
    return ""
async def _normalize_admin_target_key(raw: str, db) -> str:
    target = str(raw or "").strip()
    if not target:
        raise HTTPException(400, "会话键不能为空")
    if ":" in target:
        return target
    if target.isdigit():
        resolved = await _user_session_key_for(int(target), db)
        if not resolved:
            raise HTTPException(
                400,
                f"user_id={target} 未绑定微信通道，无法确定会话键（不猜键）",
            )
        return resolved
    raise HTTPException(
        400,
        f"会话键形态非法: {target!r}（应为数字 user_id 或完整会话键 N:wxid）",
    )
class HumanizeConfigRequest(BaseModel):
    delay_mode: str | None = Field(
        default=None,
        pattern=DELAY_MODE_PATTERN,
        description="段间延时模式：dynamic=逐字按字数 / fixed=固定 / random=区间随机 / off=不延时",
    )
    per_char_ms: int | None = Field(default=None, ge=5, le=200, description="dynamic 每字毫秒（默认 45）")
    fixed_ms: int | None = Field(default=None, ge=0, le=5000, description="fixed 固定延时（默认 600）")
    random_min_ms: int | None = Field(default=None, ge=0, le=10000, description="random 下界（默认 400）")
    random_max_ms: int | None = Field(default=None, ge=0, le=10000, description="random 上界（默认 1600）")
    delay_floor_ms: int | None = Field(default=None, ge=0, le=10000, description="延时下钳（默认 400）")
    delay_ceil_ms: int | None = Field(default=None, ge=0, le=60000, description="延时上钳（默认 1600）")
    bracket_delay_ms: int | None = Field(
        default=None, ge=0, le=5000, description="括号段 (...) 覆盖延时；0=不启用（默认 0）",
    )
    max_segments: int | None = Field(
        default=None, ge=2, le=4,
        description="单次拆条上限（2/3/4，默认 2；2026-10-27 Q6 裁决可放宽）",
    )
    proactive_split: bool | None = Field(
        default=None, description="主动消息是否也拆条发送（默认 false=整段直发）",
    )
    typo_rate: int | None = Field(
        default=None, ge=0, le=100,
        description="沉浸式可选口误概率（百分比，0=关闭；仅 immersive 生效）",
    )
    @model_validator(mode="after")
    def _check_cross_field(self) -> HumanizeConfigRequest:
        if (
            self.random_min_ms is not None
            and self.random_max_ms is not None
            and self.random_min_ms > self.random_max_ms
        ):
            raise ValueError("random_min_ms 不得大于 random_max_ms")
        if (
            self.delay_floor_ms is not None
            and self.delay_ceil_ms is not None
            and self.delay_floor_ms > self.delay_ceil_ms
        ):
            raise ValueError("delay_floor_ms 不得大于 delay_ceil_ms")
        return self
class HumanizeConfigResponse(BaseModel):
    status: str
    config: dict
    scope: str = "global"
def _humanize_payload() -> dict:
    from utils.humanize_config import delay_mode_label, read_humanize
    cfg = read_humanize()
    return {**cfg.as_dict(), "delay_mode_label": delay_mode_label(cfg.delay_mode)}
@router.get("/api/humanize/config", response_model=HumanizeConfigResponse)
async def get_humanize_config(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    return {"status": "ok", "config": _humanize_payload(), "scope": "global"}
@router.post("/api/humanize/config", response_model=HumanizeConfigResponse)
@router.put("/api/humanize/config", response_model=HumanizeConfigResponse)
async def update_humanize_config(
    req: HumanizeConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from utils.humanize_config import write_humanize
    payload = req.model_dump(exclude_none=True)
    if payload:
        try:
            write_humanize(**payload)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        logger.info("全局拟人度配置已更新: %s", payload)
    return {"status": "ok", "config": _humanize_payload(), "scope": "global"}
class KnowledgeCollectConfigRequest(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=10, le=1440)
@router.get("/api/knowledge/collect-config")
async def get_knowledge_collect_config(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    scheduler = _scheduler_or_none()
    if scheduler is not None and hasattr(scheduler, "get_vault_config"):
        return {**scheduler.get_vault_config(), "available": True}
    return {**_file_vault_config(), "available": True}
@router.post("/api/knowledge/collect-config")
async def update_knowledge_collect_config(
    req: KnowledgeCollectConfigRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    scheduler = _scheduler_or_none()
    if scheduler is not None and hasattr(scheduler, "set_vault_collect"):
        result = scheduler.set_vault_collect(
            enabled=bool(req.enabled),
            interval_minutes=req.interval_minutes,
        )
    else:
        from proactive.scheduler import ProactiveScheduler
        if req.enabled is None:
            current = _file_vault_config()
            req.enabled = current["enabled"]
        ProactiveScheduler.write_config_file(
            vault_enabled=bool(req.enabled),
            vault_interval=req.interval_minutes,
        )
        result = _file_vault_config()
    return {"status": "ok", "config": result}
class ProactivePauseRequest(BaseModel):
    paused: bool
@router.post("/api/proactive/pause")
async def pause_proactive(
    req: ProactivePauseRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from proactive.scheduler import ProactiveScheduler
    scheduler = _scheduler_or_none()
    if scheduler is not None and hasattr(scheduler, "set_paused"):
        paused = bool(scheduler.set_paused(req.paused))
    else:
        ProactiveScheduler.write_config_file(proactive_paused=bool(req.paused))
        paused = bool(req.paused)
    orch = deps.orch
    if orch and orch._ase and hasattr(orch._ase, "apply_runtime_config"):
        orch._ase.apply_runtime_config(paused=paused)
    logger.info("Proactive scheduler paused=%s", paused)
    return {"status": "ok", "paused": paused}
class ProactiveSendRequest(BaseModel):
    message_type: str | None = None
    session_key: str | None = None
_MANUAL_SEND_WAIT_SECONDS = 45.0
def _resolve_manual_target(hub, explicit: str | None) -> str:
    key = str(explicit or "").strip()
    if key:
        return key
    keys = [str(k) for k in (getattr(hub, "known_user_keys", lambda: [])() or []) if str(k).strip()]
    if len(keys) == 1:
        return keys[0]
    if not keys:
        raise HTTPException(503, "无可用的主动消息会话（暂无用户绑定）")
    raise HTTPException(
        400,
        f"存在 {len(keys)} 路会话，手动发送必须显式指定 session_key（避免发给他人）",
    )
@router.post("/api/proactive/send")
async def send_proactive_now(
    req: ProactiveSendRequest | None = None,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    orch = deps.orch
    if not orch or not orch._ase:
        raise HTTPException(503, "Proactive engine not initialized")
    hub = orch._ase
    target = _resolve_manual_target(hub, req.session_key if req else None)
    msg_type = req.message_type if req else None
    scheduler = orch.components.get("scheduler") if orch.components else None
    if scheduler is not None and hasattr(scheduler, "manual_send_now"):
        result = await asyncio.to_thread(scheduler.manual_send_now, target, msg_type)
        logger.info(
            "Proactive manual send(本机): session=%s delivered=%s",
            target, result.get("delivered"),
        )
        return result
    rp = _plane()
    if rp is None:
        raise HTTPException(503, "本 worker 无调度器且控制面不可用，无法投递主动消息")
    cmd_id = rp.enqueue_control(
        "proactive_manual", target,
        json.dumps({"message_type": msg_type}, ensure_ascii=False),
    )
    receipt = await asyncio.to_thread(
        rp.wait_for_control, cmd_id, _MANUAL_SEND_WAIT_SECONDS
    )
    raw = str((receipt or {}).get("result") or "")
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001
        payload = {}
    if not isinstance(payload, dict) or not payload:
        status = str((receipt or {}).get("status") or "no_receipt")
        payload = {
            "status": "pending" if status == "pending" else "not_delivered",
            "delivered": False,
            "reason": str((receipt or {}).get("fail_reason") or f"master_{status}"),
        }
    payload.setdefault("session_key", target)
    payload.setdefault("delivered", False)
    logger.info(
        "Proactive manual send(转投 master): session=%s cmd=%s delivered=%s",
        target, cmd_id, payload.get("delivered"),
    )
    return payload
@router.get("/api/proactive/history")
async def proactive_history(
    limit: int = Query(default=50, le=200),
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    from api.audit import record_operator_audit
    await record_operator_audit(
        db, admin_id=_admin[0], action="read_proactive_history_all",
        detail={"limit": int(limit)},
    )
    rp = _plane()
    if rp is not None:
        rows = rp.recent_sends("", int(limit))
        history = [
            {
                "id": r.get("id"),
                "kind": r.get("kind"),
                "channel": r.get("channel"),
                "session_key": r.get("session_key"),
                "message": r.get("message"),
                "status": r.get("status"),
                "created_at": r.get("created_at"),
                "fail_reason": r.get("fail_reason"),
            }
            for r in rows
        ]
        return {"history": history, "total": len(history)}
    orch = deps.orch
    if orch and orch._ase:
        history = list(getattr(orch._ase, "sent_history", []) or [])
        return {"history": history[-limit:], "total": len(history)}
    return {"history": [], "total": 0}
@router.get("/api/user/proactive/history")
async def my_proactive_history(
    character_id: str = Query(default=""),
    limit: int = Query(default=20, le=50),
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    uk = await _user_session_key_for(int(user_id), db)
    if not uk:
        return {"history": [], "total": 0, "bound": False}
    rp = _plane()
    rows = (
        rp.recent_sends_for_session(uk, str(character_id or ""), int(limit))
        if rp is not None
        else []
    )
    history = [
        {
            "id": r.get("id"),
            "kind": r.get("kind"),
            "channel": r.get("channel"),
            "character_id": r.get("character_id"),
            "message": r.get("message"),
            "status": r.get("status"),
            "created_at": r.get("created_at"),
            "fail_reason": r.get("fail_reason"),
        }
        for r in rows
    ]
    return {"history": history, "total": len(history), "bound": True}
class SelfProfileRequest(BaseModel):
    self_intro: str = Field(
        default="",
        max_length=600,
        description="用户本人的自我介绍（≤600 字；空串 = 清空）",
    )
@router.get("/api/user/self-profile")
async def get_my_self_profile(
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    uk = await _user_session_key_for(int(user_id), db)
    if not uk:
        return {"status": "ok", "user_key_present": False, "self_intro": ""}
    try:
        from shisi.agent_plane.runtime import project_profile_for
        projection = project_profile_for(uk)
        return {
            "status": "ok",
            "user_key_present": True,
            "self_intro": str(projection.get("self_intro") or ""),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取自我介绍失败 user=%s: %s", uk, exc)
        return {"status": "ok", "user_key_present": True, "self_intro": ""}
@router.put("/api/user/self-profile")
async def put_my_self_profile(
    req: SelfProfileRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(get_current_user_id),
    db=Depends(get_db),
):
    uk = await _user_session_key_for(int(user_id), db)
    if not uk:
        raise HTTPException(
            status_code=409,
            detail="尚未绑定微信，无法确定你的会话键（不猜键）；请先在微信扫码绑定",
        )
    text = str(req.self_intro or "").strip()
    try:
        from shisi.agent_plane.profile_projection import write_profile_event
        from shisi.agent_plane.runtime import (
            get_ledger,
            materialize_profile_cache,
            project_profile_for,
        )
        projection = write_profile_event(
            get_ledger(),
            session_key=uk,
            payload={"self_intro": text},
            correct=True,
            actor="user",
        )
        materialize_profile_cache(uk, projection)
        return {
            "status": "ok",
            "self_intro": str(project_profile_for(uk).get("self_intro") or ""),
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("保存自我介绍失败 user=%s: %s", uk, exc)
        raise HTTPException(status_code=500, detail="自我介绍保存失败，请重试") from exc
