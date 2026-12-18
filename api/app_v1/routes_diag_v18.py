"""1.8.0 设置进阶 BFF（P1-10、P2-6）。

覆盖：LLM 供应商配置（掩码 / BYOK 只写本地 overlay）、语音供应商、运行日志摘要、
反馈落库、版本与健康探活。

硬约束：
* LLM 密钥一律不回显——响应只给 `has_key: bool`，`api_key` 恒为空串；
* BYOK 只写 `config/llm_providers.local.json`（gitignored），绝不改 tracked
  `config/llm_providers.json`；
* 连通测试如实返回超时 / 错误，不伪成功；
* 日志摘要脱敏：不泄露 key / token / 手机号。
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import deps, store_v18_feedback
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT, ERR_OFFLINE, AppError
from api.database import User, get_db

logger = logging.getLogger("api.app_v1.routes_diag_v18")

router = APIRouter(tags=["app-v1"])


# ── LLM 供应商配置 ────────────────────────────────────


def _provider_config(data: dict[str, Any], key: str) -> dict[str, Any] | None:
    providers = data.get("providers") or {}
    special = data.get("special_options") or {}
    if key in providers:
        return dict(providers[key])
    if key in special:
        return dict(special[key])
    return None


def _is_special(data: dict[str, Any], key: str) -> bool:
    return key in (data.get("special_options") or {})


def _probe_client(timeout: float):
    """连通测试 HTTP 客户端（测试可替换 seam）。"""
    import httpx

    return httpx.AsyncClient(timeout=timeout)


def _mask_entry(key: str, cfg: dict[str, Any], *, is_special: bool) -> dict[str, Any]:
    has_key = bool(cfg.get("api_key"))
    return {
        "key": key,
        "name": str(cfg.get("name") or key),
        "model": str(cfg.get("model") or ""),
        "api_base": str(cfg.get("api_base") or cfg.get("base_url") or ""),
        "enabled": bool(cfg.get("enabled", True)),
        "is_special": is_special,
        "is_preset": key in {"agnes", "zhipu", "xunfei", "baidu", "deepseek"},
        "has_key": has_key,
        "api_key": "",
    }


def _load_merged_config() -> dict[str, Any]:
    from api.routers import llm_providers_routes as lp

    return lp._load_config()


@router.get("/settings/llm")
async def list_llm_settings(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """当前供应商链与可用模型；密钥掩码，绝不回显明文。"""
    data = _load_merged_config()
    providers: list[dict[str, Any]] = []
    for key, cfg in (data.get("special_options") or {}).items():
        providers.append(_mask_entry(str(key), cfg, is_special=True))
    for key, cfg in (data.get("providers") or {}).items():
        providers.append(_mask_entry(str(key), cfg, is_special=False))
    return {
        "default_provider": str(data.get("default_provider", "auto")),
        "fallback_chain": list(data.get("fallback_chain") or []),
        "providers": providers,
    }


class LlmSettingsBody(BaseModel):
    provider: str = Field(..., min_length=2, max_length=50)
    api_key: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=500)
    model: str | None = Field(None, max_length=100)


@router.put("/settings/llm")
async def put_llm_settings(
    body: LlmSettingsBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """写本地 overlay（gitignored）：密钥 / base_url / 模型；不碰 tracked 配置。"""
    from api.routers import llm_providers_routes as lp

    provider = body.provider.strip()
    data = _load_merged_config()
    if _provider_config(data, provider) is None:
        raise AppError(ERR_CHARACTER, "供应商不存在", retryable=False)
    if _is_special(data, provider):
        raise AppError(ERR_INPUT, "该供应商不支持自定义密钥", retryable=False)

    if body.base_url and not re.match(r"^https?://", body.base_url.strip()):
        raise AppError(ERR_INPUT, "base_url 须为 http(s) 地址", retryable=False)
    if body.api_key is not None and body.api_key.strip() and len(body.api_key.strip()) < 8:
        raise AppError(ERR_INPUT, "api_key 长度不足", retryable=False)

    overlay = lp._load_local_secrets()
    providers_overlay = overlay.setdefault("providers", {})
    entry = providers_overlay.setdefault(provider, {})
    if body.api_key is not None:
        secret = body.api_key.strip()
        if secret:
            entry["api_key"] = secret
        elif "api_key" in entry:
            del entry["api_key"]
    if body.base_url:
        entry["api_base"] = body.base_url.strip()
    if body.model:
        entry["model"] = body.model.strip()
    lp._save_local_secrets(overlay)

    merged = _provider_config(_load_merged_config(), provider) or {}
    return {"provider": _mask_entry(provider, merged, is_special=False), "saved": True}


class LlmTestBody(BaseModel):
    provider: str = Field(..., min_length=2, max_length=50)


@router.post("/settings/llm/test")
async def test_llm_connection(
    body: LlmTestBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """真实连通测试：探测 `/models` 端点；超时 / 错误如实返回，不伪成功。"""
    import httpx

    provider = body.provider.strip()
    cfg = _provider_config(_load_merged_config(), provider)
    if cfg is None:
        raise AppError(ERR_CHARACTER, "供应商不存在", retryable=False)

    base_url = str(cfg.get("api_base") or cfg.get("base_url") or "").rstrip("/")
    key = str(cfg.get("api_key") or "")
    if not base_url:
        raise AppError(ERR_INPUT, "缺少 base_url", retryable=False)

    headers: dict[str, str] = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    started = time.monotonic()
    ok = False
    error = ""
    try:
        async with _probe_client(8.0) as client:
            resp = await client.get(f"{base_url}/models", headers=headers)
        latency_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code == 200:
            ok = True
        elif resp.status_code in (401, 403):
            error = "认证失败（密钥无效或无权限）"
        else:
            error = f"HTTP {resp.status_code}"
    except httpx.TimeoutException:
        latency_ms = int((time.monotonic() - started) * 1000)
        error = "连接超时"
    except Exception as exc:  # noqa: BLE001
        latency_ms = int((time.monotonic() - started) * 1000)
        error = f"连接失败：{type(exc).__name__}"
        logger.warning("LLM 连通测试失败 %s: %s", provider, exc)

    return {
        "provider": provider,
        "ok": ok,
        "latency_ms": latency_ms,
        "error": error,
    }


# ── 语音供应商 ────────────────────────────────────────


def _voice_status(manager: Any) -> dict[str, Any]:
    if manager is None:
        return {"enabled": False, "current_engine": None, "available_engines": [], "health": None}
    health: dict[str, Any] | None = None
    current = getattr(manager, "current_engine", None)
    if current:
        provider = manager.get_engine(current) if hasattr(manager, "get_engine") else None
        if provider is not None and hasattr(provider, "health_check"):
            try:
                health = provider.health_check()
            except Exception:  # noqa: BLE001
                health = None
    return {
        "enabled": bool(getattr(manager, "enabled", False)),
        "current_engine": current,
        "available_engines": list(getattr(manager, "available_engines", []) or []),
        "health": health,
    }


@router.get("/settings/voice-provider")
async def get_voice_provider(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """语音供应商当前配置（读 TTS 管理器真实状态）。"""
    return {"voice": _voice_status(deps.get_tts_manager_soft())}


class VoiceProviderBody(BaseModel):
    engine: str | None = Field(None, max_length=64)
    model: str | None = Field(None, max_length=64)


@router.put("/settings/voice-provider")
async def put_voice_provider(
    body: VoiceProviderBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """切换语音引擎；MiMo 模型按白名单重建 provider。管理器未装配 → 503。"""
    manager = deps.get_tts_manager_soft()
    if manager is None:
        raise AppError(ERR_OFFLINE, "语音服务未装配", retryable=True, retry_after_sec=5)

    if body.engine:
        switched = await manager.switch_engine(body.engine.strip())
        if not switched:
            raise AppError(ERR_INPUT, f"不可用的语音引擎：{body.engine}", retryable=False)

    if body.model:
        from voice.mimo_tts_provider import MiMoTTSProvider

        provider = manager.get_engine("mimo-tts")
        if not isinstance(provider, MiMoTTSProvider):
            raise AppError(ERR_INPUT, "当前引擎不支持切换模型", retryable=False)
        model = body.model.strip()
        if model not in MiMoTTSProvider.SUPPORTED_MODELS:
            raise AppError(
                ERR_INPUT,
                f"不支持的模型：{model}，可选：{MiMoTTSProvider.SUPPORTED_MODELS}",
                retryable=False,
            )
        new_provider = MiMoTTSProvider(
            api_key=provider._api_key,  # noqa: SLF001
            model=model,
            voice_id=provider._voice_id,  # noqa: SLF001
            timeout=provider._timeout,  # noqa: SLF001
            fallback_local=provider._fallback_local,  # noqa: SLF001
            base_url=getattr(provider, "_api_base", MiMoTTSProvider.API_BASE),
        )
        manager._providers["mimo-tts"] = new_provider  # noqa: SLF001

    return {"voice": _voice_status(manager)}


# ── 运行日志摘要 ────────────────────────────────────────

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_\-]+"), "sk-****"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]+", re.I), "Bearer ****"),
    (re.compile(r"1[3-9]\d{9}"), "****"),
    (re.compile(r"(api_key|token|secret|password|key)\s*=\s*[^\s,&]+", re.I), r"\1=****"),
)


def _redact(text: str) -> str:
    out = str(text or "")
    for pattern, repl in _REDACT_PATTERNS:
        out = pattern.sub(repl, out)
    return out


@router.get("/settings/logs")
async def runtime_logs(
    lines: int = Query(50, ge=1, le=200),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """运行日志摘要（脱敏；不泄露 key / token / 手机号）。"""
    from observability.logging_setup import ring_buffer

    rows = ring_buffer.get_recent(limit=lines)
    items = [
        {
            "time": str(r.get("time") or ""),
            "level": str(r.get("level") or ""),
            "module": str(r.get("module") or ""),
            "msg": _redact(r.get("msg") or ""),
        }
        for r in rows
    ]
    return {"items": items}


# ── 反馈 ──────────────────────────────────────────────


class FeedbackBody(BaseModel):
    kind: str = Field(..., min_length=1, max_length=40)
    content: str = Field(..., min_length=1, max_length=2000)
    contact: str = Field("", max_length=200)


@router.post("/support/feedback")
async def submit_feedback(
    body: FeedbackBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """反馈落库（`app_v18_feedback`），返回回执。"""
    record = store_v18_feedback.add_feedback(
        int(user.id),
        body.kind.strip(),
        body.content.strip(),
        body.contact.strip(),
    )
    return {
        "receipt_id": record["feedback_id"],
        "status": record["status"],
        "created_at": record["created_at"],
    }


# ── 版本 / 健康汇总 ─────────────────────────────────────


async def _probe_db(db: AsyncSession) -> bool:
    try:
        await db.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False


def _probe_llm() -> bool:
    from api.deps import deps as core_deps

    orch = core_deps.orch
    if orch is None:
        return False
    llm = orch.components.get("llm") if getattr(orch, "components", None) else None
    return llm is not None


@router.get("/version")
async def version_info(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """版本号 + 服务器时间 + db / llm / voice 真实探活汇总。"""
    from api.app_v1 import VERSION

    db_ok = await _probe_db(db)
    llm_ok = _probe_llm()
    voice_ok = deps.get_tts_manager_soft() is not None
    return {
        "version": VERSION,
        "build": os.environ.get("BUILD_ID", ""),
        "server_time": int(time.time()),
        "health": {"db": db_ok, "llm": llm_ok, "voice": voice_ok},
    }
