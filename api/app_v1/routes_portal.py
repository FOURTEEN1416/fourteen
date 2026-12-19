"""门户配置：GET /portal/config（服务端版本门 + 能力开关 + 公告）。

契约见 docs/app/2026-12-14-并行契约冻结.md §3。路由前缀由
``api/app_v1/router.py`` 统一挂在 ``/api/app/v1``，此处不再写前缀。

能力开关不硬编码：按对应后端模块能否成功导入来探测；模块缺失或依赖未装
时降级为 ``False``，不拖垮冷启动。``push`` 以外网推送凭证是否配置为准。
"""

from __future__ import annotations

import importlib
import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Depends

from api.app_v1 import deps

logger = logging.getLogger("api.app_v1.routes_portal")

router = APIRouter(tags=["app-v1"])

# 各能力对应的后端模块；导入成功即视为可用。
_FEATURE_MODULES: dict[str, str] = {
    "voice": "voice.tts_manager",
    "group": "group_runtime.service",
    "moments": "api.app_v1.store_v17",
    "modules": "agent_modules.registry",
    "calls": "api.app_v1.store",
}

_DEFAULT_MIN_VERSION = "1.1.0"
_LATEST_APP_VERSION = "1.8.1"


def _module_available(module_path: str) -> bool:
    """try import：模块及其依赖能导入即可用，任何异常都降级 False。"""
    try:
        importlib.import_module(module_path)
        return True
    except Exception:  # noqa: BLE001 —— 缺依赖/模块未实现，按不可用对待
        logger.debug("能力模块不可用: %s", module_path, exc_info=True)
        return False


def _features() -> dict[str, bool]:
    """运行环境探测能力开关（DTO §2.1 features）。"""
    flags = {
        name: _module_available(module_path)
        for name, module_path in _FEATURE_MODULES.items()
    }
    # 推送以外网凭证是否配置为准；未配置 token 即关闭。
    flags["push"] = bool(os.environ.get("EXPO_ACCESS_TOKEN", "").strip())
    return flags


@router.get("/portal/config")
async def portal_config(
    _user: Any = Depends(deps.current_user),
) -> dict[str, Any]:
    """服务端配置：版本门、公告、能力开关与当前服务器时间。"""
    min_version = os.environ.get("APP_MIN_VERSION", "").strip() or _DEFAULT_MIN_VERSION
    latest_version = os.environ.get("APP_LATEST_VERSION", "").strip() or _LATEST_APP_VERSION
    notice = os.environ.get("APP_NOTICE", "").strip()
    return {
        "server_name": "她的服务器",
        "min_app_version": min_version,
        "latest_app_version": latest_version,
        "force_update": False,
        "notice": notice,
        "server_time": int(time.time()),
        "features": _features(),
    }
