"""种子角色之外的群聊种子：首次访问时幂等 ensure，落库后不再回读本表。

边界纪律：
- 建群一律走 group_runtime 服务写路径（``create_room``），这里不重写竞价/发言内核；
- 群名、成员、历史事件都持久化在 group_runtime / BFF 本地索引里，运行时不从内存常量现算；
- 幂等：按「用户 + 群名」复用既有房间，重复启动 / 重复请求不会重复建群。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from api.app_v1 import deps, store

logger = logging.getLogger("api.app_v1.seeds")

# 种子群规格：仅作为「首次补齐」的依据；房间落库后以服务端摘要为准。
SEED_GROUPS: list[dict[str, Any]] = [
    {
        "key": "friday_dinner",
        "name": "周五晚饭局",
        "member_ids": ["default", "alan", "xiaoman"],
    },
    {
        "key": "library_buddy",
        "name": "图书馆搭子",
        "member_ids": ["default", "xiaoman"],
    },
]


async def ensure_seed_groups(user_id: int) -> list[dict[str, Any]]:
    """为该用户幂等补齐种子群；已存在则复用，重复启动不重复建。

    返回本次 ensure 后该用户名下的种子群摘要（含服务端落库的 member_ids）。
    """
    svc = deps.group_service()
    existing = await asyncio.to_thread(svc.list_rooms, user_id)
    by_name = {str(room.get("name") or ""): room for room in existing}

    rooms: list[dict[str, Any]] = []
    for spec in SEED_GROUPS:
        name = str(spec["name"])
        room = by_name.get(name)
        if room is None:
            room = await svc.create_room(
                user_id, name, list(spec["member_ids"])
            )
        members = list(room.get("member_ids") or spec["member_ids"])
        # 同步 BFF 本地索引（权威在 group_runtime）；成员以服务端摘要为准。
        await asyncio.to_thread(
            store.put_group,
            user_id,
            str(room.get("room_id") or ""),
            name,
            members,
        )
        rooms.append(room)
    return rooms
