from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Security

from api.auth import verify_api_key_dep
from api.auth_jwt import require_role
from api.database import User
from api.deps import deps
from api.main_routes import ToolToggleRequest
from tools import tool_state

logger = logging.getLogger("api.routers.tools_routes")
router = APIRouter(tags=["tools"])
_KNOWN_PLUGINS: dict[str, str] = {
    "weather": "天气查询（OpenWeatherMap + wttr.in 降级）",
}
def _declared_tool_names() -> list[str]:
    try:
        cfg = deps.config
        if cfg is not None and hasattr(cfg, "get_config_dict"):
            tools_cfg = cfg.get_config_dict().get("tools", {})
            declared = tools_cfg.get("builtin_tools", []) or []
            if isinstance(declared, list):
                return [str(x) for x in declared]
    except Exception:  # noqa: BLE001
        pass
    return []
@router.get("/api/tools")
async def tools_list(_auth: bool = Security(verify_api_key_dep)):
    orch = deps.orch
    registry = orch._tools.registry if orch and orch._tools else None
    enabled_names = list(registry.tool_names) if registry else []
    registry_disabled = list(registry.disabled_names) if registry else []
    state_disabled = tool_state.disabled_tools()
    declared = _declared_tool_names()
    seen: dict[str, str] = {}
    for name in [*enabled_names, *registry_disabled, *state_disabled, *declared]:
        seen.setdefault(str(name), "")
    inventory: list[dict[str, Any]] = []
    for name in seen:
        if registry and registry.get(name) is not None:
            if tool_state.is_tool_disabled(name):
                inventory.append({
                    "name": name,
                    "status": "disabled",
                    "reason": "运行时开关禁用（dispatch 已拦截）",
                    "permission_level": registry.get(name).permission_level,
                })
            else:
                inventory.append({
                    "name": name,
                    "status": "enabled",
                    "reason": "",
                    "permission_level": registry.get(name).permission_level,
                })
            continue
        disabled_inst = registry.get_disabled(name) if registry else None
        permission = disabled_inst.permission_level if disabled_inst else None
        if tool_state.is_tool_disabled(name) or name in registry_disabled:
            inventory.append({
                "name": name,
                "status": "disabled",
                "reason": "运行时开关禁用，可重新启用",
                "permission_level": permission,
            })
        elif name in declared:
            inventory.append({
                "name": name,
                "status": "unavailable",
                "reason": "配置已声明但未注册成功（依赖缺失或注册失败）",
                "permission_level": permission,
            })
    return {"tools": enabled_names, "inventory": inventory}
@router.get("/api/tools/health")
async def tools_health(_auth: bool = Security(verify_api_key_dep)):
    orch = deps.orch
    if not orch or not orch._tools or not orch._tools.registry:
        return {"available": False, "tools": {}, "total": 0, "online": 0}
    health = orch._tools.registry.health_check_all()
    online = sum(1 for v in health.values() if v.get("available"))
    return {
        "available": True,
        "tools": health,
        "total": len(health),
        "online": online,
    }
@router.post("/api/tools/{name}/toggle")
async def toggle_tool(
    name: str,
    req: ToolToggleRequest,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    orch = deps.orch
    if not orch or not orch._tools or not orch._tools.registry:
        raise HTTPException(503, "Tool system not initialized")
    registry = orch._tools.registry
    if req.enabled:
        if (
            registry.get(name) is None
            and not registry.reenable(name)
            and not tool_state.is_tool_disabled(name)
        ):
            raise HTTPException(404, f"Tool not found: {name}")
        tool_state.set_tool_disabled(name, False)
    else:
        if registry.get(name) is None and name not in registry.disabled_names:
            if not tool_state.is_tool_disabled(name):
                raise HTTPException(404, f"Tool not found: {name}")
        else:
            registry.unregister(name)
        tool_state.set_tool_disabled(name, True)
    deps.tool_history_mgr.append({
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "tool": name,
        "action": "enable" if req.enabled else "disable",
    })
    logger.info("Tool '%s' toggled: enabled=%s (persisted)", name, req.enabled)
    return {"status": "ok", "tool": name, "enabled": req.enabled, "persisted": True}
@router.get("/api/tools/history")
async def tool_history(
    limit: int = Query(default=50, le=200),
    _auth: bool = Security(verify_api_key_dep),
):
    return {"history": deps.tool_history_mgr.get_recent(limit)}
@router.get("/api/plugins")
async def list_plugins(_auth: bool = Security(verify_api_key_dep)):
    states = tool_state.plugin_states()
    plugins: dict[str, dict[str, Any]] = {}
    for name in sorted(set(_KNOWN_PLUGINS) | set(states)):
        enabled = tool_state.is_plugin_enabled(name)
        entry = states.get(name) if isinstance(states.get(name), dict) else {}
        plugins[name] = {
            "enabled": enabled,
            "status": "enabled" if enabled else "disabled",
            "description": _KNOWN_PLUGINS.get(name, ""),
            "toggled_at": entry.get("toggled_at"),
        }
    return {"plugins": plugins}
@router.post("/api/plugins/{name}/toggle")
async def toggle_plugin(
    name: str,
    enabled: bool = True,
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    if name not in _KNOWN_PLUGINS and name not in tool_state.plugin_states():
        raise HTTPException(404, f"Unknown plugin: {name}")
    tool_state.set_plugin_enabled(name, enabled)
    logger.info("Plugin '%s' toggled: enabled=%s (persisted)", name, enabled)
    return {"status": "ok", "name": name, "enabled": enabled, "persisted": True}
