"""设置页：插件 / 能力开关（1.7.0）。

每条目对应一个**真实接线**的运行时能力：

* 工具类（weather / search / calendar / reminder / voice）→ 编排器工具门控，
  开关关闭后工具不进 LLM 工具表，调度侧也直接拒绝执行（见 `orchestrator.tool_gate`）；
* storyline → 剧情线上下文注入（`shisi.core.services.prompt_builder`）；
* proactive → 主动搭话决策（`proactive.scheduler`）；
* module_* → `config/modules` 内置模块，关闭后 `/modules/actions/{id}/run` 真实拒绝。

开关按 `user_id` 隔离，持久化在 `app_settings.payload.plugins`（`store.py`）。
当前没有任何运行时按用户消费的参数配置，因此全部 `configurable=false`、
`config={}`，不放假配置框。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.app_v1 import deps, store
from api.app_v1.contracts import ERR_MODULE, AppError
from api.database import User

logger = logging.getLogger("api.app_v1.routes_settings")

router = APIRouter(tags=["app-v1"])

# 目录：id / 名称 / 描述 / 图标 / 分类。与真实运行时能力一一对应，不列无实现的假项。
_CATALOG: list[dict[str, Any]] = [
    # ── 工具类 ──
    {
        "id": "weather",
        "name": "天气",
        "description": "查询当前天气与气温",
        "icon": "weather-outline",
        "category": "工具",
    },
    {
        "id": "search",
        "name": "联网搜索",
        "description": "检索网上资料与最新消息",
        "icon": "search-outline",
        "category": "工具",
    },
    {
        "id": "calendar",
        "name": "日历日程",
        "description": "查看日期、星期与时间",
        "icon": "calendar-outline",
        "category": "工具",
    },
    {
        "id": "reminder",
        "name": "提醒",
        "description": "到点提醒你一件事",
        "icon": "alarm-outline",
        "category": "工具",
    },
    # ── 交互类 ──
    {
        "id": "voice",
        "name": "语音回复",
        "description": "用语音条回复你",
        "icon": "voice-outline",
        "category": "交互",
    },
    {
        "id": "storyline",
        "name": "剧情线",
        "description": "按设定推进关系剧情",
        "icon": "book-outline",
        "category": "交互",
    },
    {
        "id": "proactive",
        "name": "主动搭话",
        "description": "她主动来找你聊天",
        "icon": "chat-outline",
        "category": "交互",
    },
    # ── 内置模块（对应 config/modules/*.json）──
    {
        "id": "module_call",
        "name": "打个电话",
        "description": "跳转通话页给你打电话",
        "icon": "call-outline",
        "category": "模块",
    },
    {
        "id": "module_note",
        "name": "记一笔",
        "description": "把她说的事记进长期记忆",
        "icon": "create-outline",
        "category": "模块",
    },
    {
        "id": "module_open_app",
        "name": "打开应用",
        "description": "打开一个应用或深链",
        "icon": "open-outline",
        "category": "模块",
    },
    {
        "id": "module_reminder",
        "name": "提醒模块",
        "description": "到点提醒你一件事",
        "icon": "alarm-outline",
        "category": "模块",
    },
    {
        "id": "module_share",
        "name": "分享",
        "description": "把内容分享出去",
        "icon": "share-outline",
        "category": "模块",
    },
]

_CATALOG_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in _CATALOG}


class PluginPatch(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


def _runtime_fields(plugin_id: str) -> dict[str, Any]:
    """运行位置标注：模块读 manifest 的 runtime/engine；内置工具默认服务端 native。"""
    if plugin_id.startswith("module_"):
        try:
            from agent_modules import registry as module_registry

            mod = module_registry.get_registry().by_id(plugin_id)
            if mod is not None:
                return {
                    "engine": mod.engine,
                    "runtime": mod.runtime,
                    "server_executable": bool(mod.server_executable),
                }
        except Exception:  # noqa: BLE001 —— 清单读取失败按服务端默认
            pass
    return {"engine": "native", "runtime": "server", "server_executable": True}


def _project_item(plugin_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    spec = _CATALOG_BY_ID[plugin_id]
    config = entry.get("config") or {}
    return {
        "id": spec["id"],
        "name": spec["name"],
        "description": spec["description"],
        "icon": spec["icon"],
        "category": spec["category"],
        "enabled": bool(entry.get("enabled", True)),
        "configurable": False,
        "config": dict(config) if isinstance(config, dict) else {},
        **_runtime_fields(plugin_id),
    }


@router.get("/settings/plugins")
async def list_plugins(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """列出当前用户全部能力开关；未显式设置的开关默认开启。"""
    uid = int(user.id)
    persisted = store.get_plugins(uid)
    items = [_project_item(pid, persisted.get(pid) or {}) for pid in _CATALOG_BY_ID]
    return {"items": items, "updated_at": store.settings_updated_at(uid)}


@router.patch("/settings/plugins/{plugin_id}")
async def patch_plugin(
    plugin_id: str,
    body: PluginPatch,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """更新单条开关；未知 id → 404 错误信封。配置按用户持久化、相互隔离。"""
    if plugin_id not in _CATALOG_BY_ID:
        raise AppError(ERR_MODULE, "这个能力还没装上", status_code=404)
    uid = int(user.id)
    entry = store.set_plugin(uid, plugin_id, enabled=body.enabled, config=body.config)
    return {"item": _project_item(plugin_id, entry), "updated": True}
