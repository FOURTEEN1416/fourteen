"""插件市场后端路由：清单合并 / 安装 / 启停 / 卸载 / 配置变更 / 审计。

路径与既有 ``routes_plugin_kernel.py`` 按职责拆分：

- 本路由：``GET /plugins``、``POST /plugins/install``、``POST /plugins/{id}/enable|disable``、
  ``DELETE /plugins/{id}``、``PUT /plugins/{id}/config``；
- kernel 路由：``/plugins/kernel``（内核视角清单）、``/plugins/{id}/reload``、
  ``/plugins/{id}/capability``、``/plugins/audit``、``/extensions``。

鉴权口径照抄 routes_world.py（``deps.current_user``）。v2 插件启停按 ``user_id`` 写独立
覆盖层；内置核心插件启停按 ``user_id + character_id`` 隔离，默认启用。registry 覆盖层
变更同时双向同步到聊天门控真源（``store.plugins``，见 :func:`_mirror_gate`），保证停用后
工具不进表、不被执行。审计事件名 ``plugin.install / enable / disable / uninstall /
config``，落既有 ``agent_v2_audit`` 表，可经 ``/agent/audit`` 查询。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from agent_modules import registry as module_registry
from agent_runtime import service_registry
from agent_runtime import store as agent_store
from api.app_v1 import deps, store
from api.app_v1.contracts import ERR_INPUT, ERR_MODULE, AppError
from api.database import User

logger = logging.getLogger("api.app_v1.routes_plugins")

router = APIRouter(tags=["app-v1-plugins"])


# ── 请求模型 ──────────────────────────────────────────────


class InstallBody(BaseModel):
    """安装请求：id / kind / install_type 必填，其余为清单透传字段。"""

    id: str = Field(..., min_length=3, max_length=32)
    kind: str = Field(..., min_length=1, max_length=32)
    install_type: str = Field(..., min_length=1, max_length=32)
    source_url: str = Field("", max_length=512)
    name: str = Field("", max_length=128)
    title: Any = None
    description: str = Field("", max_length=1024)
    version: str = Field("1.0.0", max_length=32)
    permissions: list[str] = Field(default_factory=list)
    install: dict[str, Any] = Field(default_factory=dict)
    expose: dict[str, Any] = Field(default_factory=dict)
    inject: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)


class ConfigBody(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)


# ── 内部工具 ──────────────────────────────────────────────


def _audit(uid: int, plugin_id: str, action: str, detail: str = "") -> None:
    """写既有 agent_v2_audit 表；事件名落在 step_id/decision，工具名落 tool。"""
    agent_store.add_audit(
        user_id=uid,
        task_id=plugin_id,
        step_id=action,
        tool=plugin_id,
        args_preview=detail[:200],
        decision=action,
        policy="",
        status="ok",
        duration_ms=0,
    )


def _kernel_mirror(uid: int, cid: str, plugin_id: str, enabled: bool) -> None:
    """内置核心插件在 kernel 覆盖层同步状态；非内核条目跳过。"""
    from plugin_kernel import get_kernel

    kernel = get_kernel()
    if plugin_id in kernel._descriptors:  # noqa: SLF001 —— 同步内核登记表
        kernel.set_enabled(uid, cid, plugin_id, enabled)


def _gate_store_key(registry: module_registry.Registry, plugin_id: str, uid: int) -> str:
    """registry 模块 id → 门控真源（store.plugins）键名。

    内置 v1 模块在门控侧登记为 ``module_<id>``（与 routes_modules 映射一致）；
    其余 v2 市场条目 / 内核插件沿用自身 id。
    """
    if registry.by_id(plugin_id, user_id=uid) is not None:
        global_ids = {m.id for m in registry.modules}
        if plugin_id in global_ids:
            return f"module_{plugin_id}"
    return plugin_id


def _mirror_gate(
    uid: int,
    registry: module_registry.Registry,
    plugin_id: str,
    *,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
) -> None:
    """把启停 / 配置双向同步到聊天门控真源（store.plugins），保证停用时工具不进表、不被执行。"""
    store.set_plugin(uid, _gate_store_key(registry, plugin_id, uid), enabled=enabled, config=config)


def _require_plugin(plugin_id: str, user_id: int | None = None) -> None:
    registry = module_registry.get_registry()
    from plugin_kernel import get_kernel

    kernel = get_kernel()
    if (
        registry.by_id(plugin_id, user_id=user_id) is None
        and plugin_id not in kernel._descriptors  # noqa: SLF001
    ):
        raise AppError(ERR_MODULE, "这个插件还没装上", status_code=404)


def _install_payload(body: InstallBody) -> dict[str, Any]:
    title = body.title if body.title not in (None, "") else body.name or body.id
    install = dict(body.install)
    if body.source_url:
        install.setdefault("source_url", body.source_url)
    return {
        "schema": "aiy.plugin/2",
        "id": body.id,
        "kind": body.kind,
        "name": body.name or str(title),
        "title": title,
        "description": body.description or str(title),
        "version": body.version,
        "permissions": body.permissions,
        "install": install,
        "expose": body.expose,
        "inject": body.inject,
        "config": body.config,
    }


# ── 端点 ──────────────────────────────────────────────────


@router.get("/plugins")
async def list_plugins(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """合并旧 modules + 新 plugins + kernel 状态；返回统一条目 DTO。"""
    registry = module_registry.get_registry()
    svc = service_registry.get_service_registry()

    merged: dict[str, dict[str, Any]] = {}
    for entry in registry.public_items(user_id=int(user.id)):
        entry["ready"] = svc.inject_ready(entry.get("inject", []))
        merged[entry["id"]] = entry

    from plugin_kernel import get_kernel

    kernel = get_kernel()
    for k in kernel.list_plugins(int(user.id), deps.active_character_id()):
        if k["id"] in merged or registry.is_hidden(k["id"], int(user.id)):
            continue
        merged[k["id"]] = {
            "id": k["id"],
            "kind": k["kind"],
            "name": k["name"],
            "title": k.get("title") or {"zh": k["name"], "en": ""},
            "description": k.get("description") or "",
            "enabled": k["active"],
            "version": k["version"],
            "source": k["source"],
            "install_type": k.get("install_type") or "",
            "permissions": k.get("permissions", []),
            "expose": k.get("expose", {}),
            "install": k.get("install", {}),
            "ready": True,
            "installed": True,
        }

    return {"items": list(merged.values())}


@router.post("/plugins/install")
async def install_plugin(
    body: InstallBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """安装一份 v2 清单：校验 → 落盘 → 注册 → 审计。校验错误返回 400。"""
    from agent_modules.manifest import VALID_INSTALL_TYPES, VALID_KINDS_V2

    if body.kind not in VALID_KINDS_V2:
        raise AppError(ERR_INPUT, f"kind 必须是 {sorted(VALID_KINDS_V2)} 之一", status_code=400)
    if body.install_type not in VALID_INSTALL_TYPES:
        raise AppError(ERR_INPUT, f"install_type 必须是 {sorted(VALID_INSTALL_TYPES)} 之一", status_code=400)

    try:
        manifest = module_registry.install_manifest(
            _install_payload(body),
            install_type=body.install_type,
            source="market",
            config=body.config or None,
            user_id=int(user.id),
        )
    except ValueError as exc:
        raise AppError(ERR_INPUT, str(exc), status_code=400) from exc

    uid = int(user.id)
    registry = module_registry.get_registry()
    _mirror_gate(uid, registry, manifest.id, enabled=True, config=body.config or None)
    svc = service_registry.get_service_registry()
    svc.fire("on_enable", manifest.id)
    _audit(uid, manifest.id, "plugin.install", f"kind={manifest.kind} type={body.install_type}")
    return {"ok": True, "id": manifest.id, "kind": manifest.kind, "enabled": True}


@router.post("/plugins/{plugin_id}/enable")
async def enable_plugin(
    plugin_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    uid = int(user.id)
    _require_plugin(plugin_id, uid)
    registry = module_registry.get_registry()
    if registry.by_id(plugin_id, user_id=uid) is not None:
        module_registry.set_enabled(plugin_id, True, user_id=uid)
    _mirror_gate(uid, registry, plugin_id, enabled=True)
    _kernel_mirror(uid, deps.active_character_id(), plugin_id, True)
    service_registry.get_service_registry().fire("on_enable", plugin_id)
    _audit(uid, plugin_id, "plugin.enable")
    return {"ok": True, "id": plugin_id, "enabled": True}


@router.post("/plugins/{plugin_id}/disable")
async def disable_plugin(
    plugin_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    uid = int(user.id)
    _require_plugin(plugin_id, uid)
    registry = module_registry.get_registry()
    if registry.by_id(plugin_id, user_id=uid) is not None:
        module_registry.set_enabled(plugin_id, False, user_id=uid)
    _mirror_gate(uid, registry, plugin_id, enabled=False)
    _kernel_mirror(uid, deps.active_character_id(), plugin_id, False)
    service_registry.get_service_registry().fire("on_disable", plugin_id)
    _audit(uid, plugin_id, "plugin.disable")
    return {"ok": True, "id": plugin_id, "enabled": False}


@router.delete("/plugins/{plugin_id}")
async def uninstall_plugin(
    plugin_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    _require_plugin(plugin_id, int(user.id))
    uid = int(user.id)
    registry = module_registry.get_registry()
    if registry.by_id(plugin_id, user_id=uid) is not None:
        module_registry.uninstall(plugin_id, user_id=uid)
    else:
        module_registry.hide_plugin(plugin_id, uid)
        _kernel_mirror(uid, deps.active_character_id(), plugin_id, False)
    # 卸载 / 隐藏后门控同步关闭，工具不再对该用户露出或被执行。
    _mirror_gate(uid, registry, plugin_id, enabled=False)
    _audit(uid, plugin_id, "plugin.uninstall")
    return {"ok": True, "id": plugin_id, "uninstalled": True}


@router.put("/plugins/{plugin_id}/config")
async def update_plugin_config(
    plugin_id: str,
    body: ConfigBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    _require_plugin(plugin_id, int(user.id))
    registry = module_registry.get_registry()
    if registry.by_id(plugin_id, user_id=int(user.id)) is None:
        raise AppError(ERR_MODULE, "这个插件还没装上", status_code=404)
    uid = int(user.id)
    config = module_registry.update_config(plugin_id, body.config, user_id=uid)
    _mirror_gate(uid, registry, plugin_id, config=body.config)
    service_registry.get_service_registry().fire("on_config_change", plugin_id)
    _audit(uid, plugin_id, "plugin.config")
    return {"ok": True, "id": plugin_id, "config": config}
