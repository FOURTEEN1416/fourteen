"""插件与技能市场路由：聚合官方源 + 联邦 adapter，对外只读一个索引。

鉴权口径照抄 ``routes_plugin_kernel.py``（``deps.current_user``）。
路由前缀由 ``api/app_v1/router.py`` 统一挂在 ``/api/app/v1``，此处不写前缀。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api.app_v1 import deps
from api.database import User
from services.market import get_index

router = APIRouter(tags=["app-v1-market"])


@router.get("/market/index")
async def market_index(
    q: str = "",
    kind: str = "",
    source: str = "",
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """返回 ``aiy.market/1`` 索引；支持关键词 / 类型 / 来源过滤。"""
    return get_index(q=q, kind=kind, source=source)
