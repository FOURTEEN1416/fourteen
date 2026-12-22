"""插件内核路由：插件清单 / 启停 / 热替换 / 审计 / 能力调用 / 扩展点。

鉴权口径照抄 routes_world.py（``deps.current_user``）。启停覆盖层按
``user_id + character_id`` 隔离；内置核心插件默认启用，用户只覆盖自己的层。
路由前缀由 ``api/app_v1/router.py`` 统一挂在 ``/api/app/v1``，此处不再写前缀。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.app_v1 import deps
from api.app_v1.contracts import ERR_MODULE, AppError
from api.database import User

logger = logging.getLogger("api.app_v1.routes_plugin_kernel")

router = APIRouter(tags=["app-v1-plugin-kernel"])


class CapabilityBody(BaseModel):
    action: str = Field(..., min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    character_id: str = Field("", max_length=128)


def _kernel():
    from plugin_kernel import get_kernel

    return get_kernel()


def _character_id(body: CapabilityBody | None) -> str:
    cid = (body.character_id or "").strip() if body else ""
    return cid or deps.active_character_id()


def _require_plugin(kernel: Any, plugin_id: str) -> None:
    if plugin_id not in kernel._descriptors:  # noqa: SLF001 —— 路由层按内核登记表判定
        raise AppError(ERR_MODULE, "这个插件还没装上", status_code=404)


@router.get("/plugins/kernel")
async def list_kernel_plugins(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """内核视角全部插件（与合并列表 `/plugins` 分路径，避免被前挂载路由遮蔽）。"""
    kernel = _kernel()
    return {"items": kernel.list_plugins(int(user.id), deps.active_character_id())}


@router.get("/plugins/audit")
async def plugin_audit(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """当前用户维度的插件审计（启用 / 禁用 / 加载 / 卸载 / 错误 / 回滚）。"""
    kernel = _kernel()
    return {"items": kernel.audit(int(user.id))}


@router.get("/plugins/{plugin_id}")
async def get_plugin(plugin_id: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    kernel = _kernel()
    _require_plugin(kernel, plugin_id)
    items = kernel.list_plugins(int(user.id), deps.active_character_id())
    item = next((p for p in items if p["id"] == plugin_id), None)
    if item is None:
        raise AppError(ERR_MODULE, "这个插件还没装上", status_code=404)
    return item


@router.post("/plugins/{plugin_id}/enable")
async def enable_plugin(plugin_id: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    kernel = _kernel()
    _require_plugin(kernel, plugin_id)
    state = kernel.set_enabled(int(user.id), deps.active_character_id(), plugin_id, True)
    return {"ok": True, "state": state}


@router.post("/plugins/{plugin_id}/disable")
async def disable_plugin(plugin_id: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    kernel = _kernel()
    _require_plugin(kernel, plugin_id)
    state = kernel.set_enabled(int(user.id), deps.active_character_id(), plugin_id, False)
    return {"ok": True, "state": state}


@router.post("/plugins/{plugin_id}/reload")
async def reload_plugin(plugin_id: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """热替换：先卸旧实例再加载；新实例失败内核自动回滚恢复旧实例。"""
    kernel = _kernel()
    _require_plugin(kernel, plugin_id)
    status = kernel.reload(plugin_id)
    return {"ok": status in {"loaded", "already_loaded", "rolled_back"}, "status": status}


@router.post("/plugins/{plugin_id}/capability")
async def plugin_capability(
    plugin_id: str,
    body: CapabilityBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """经内核调用插件真实能力；插件未加载 / 被覆盖层禁用时返回不可用。"""
    kernel = _kernel()
    _require_plugin(kernel, plugin_id)
    return kernel.capability(
        int(user.id),
        _character_id(body),
        plugin_id,
        body.action,
        body.params,
    )


@router.get("/extensions")
async def list_extensions(
    kind: str = "skill",
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """列举 Skills / MCP 扩展点条目（注册 / 列举 / 启停真实条目）。"""
    kernel = _kernel()
    if kind not in {"skill", "mcp"}:
        raise AppError(ERR_MODULE, "扩展点类型不对", status_code=400)
    return {"items": kernel.extensions.list(kind)}


@router.post("/extensions/{kind}/{entry_id}/enable")
async def enable_extension(
    kind: str,
    entry_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    kernel = _kernel()
    if kind not in {"skill", "mcp"}:
        raise AppError(ERR_MODULE, "扩展点类型不对", status_code=400)
    ok = kernel.extensions.set_enabled(kind, entry_id, True)
    if not ok:
        raise AppError(ERR_MODULE, "这个扩展点不存在", status_code=404)
    return {"ok": True}


@router.post("/extensions/{kind}/{entry_id}/disable")
async def disable_extension(
    kind: str,
    entry_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    kernel = _kernel()
    if kind not in {"skill", "mcp"}:
        raise AppError(ERR_MODULE, "扩展点类型不对", status_code=400)
    ok = kernel.extensions.set_enabled(kind, entry_id, False)
    if not ok:
        raise AppError(ERR_MODULE, "这个扩展点不存在", status_code=404)
    return {"ok": True}
