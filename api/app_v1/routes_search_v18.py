"""全局搜索 BFF（1.8.0 / P1-12）：跨消息 / 角色 / 知识 / 动态聚合。

四类真实数据源：
* messages  —— 内核同源 `chat_history`（本人全部会话正文）；
* characters —— 该账号可见角色卡（名称 / 描述匹配）；
* knowledge —— `CharacterKnowledgeService` 检索命中块；
* moments  —— `app_moments` 本人动态文本。

每条结果带可跳转 `path`；某数据源不可用时该组返回空列表，不阻断其余。
路由前缀由 `api/app_v1/router.py` 统一加 `/api/app/v1`。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query

from api.app_v1 import deps, store_v18_chat
from api.app_v1.contracts import ERR_INPUT, AppError
from api.database import User
from shisi.knowledge.character_knowledge_service import get_knowledge_service

logger = logging.getLogger("api.app_v1.routes_search_v18")

router = APIRouter(tags=["app-v1"])

ALL_SCOPES = ("messages", "characters", "knowledge", "moments")


def _search_characters(
    user: User, query: str, limit: int, visible_ids: list[str]
) -> list[dict[str, Any]]:
    ql = query.lower()
    items: list[dict[str, Any]] = []
    for cid in visible_ids:
        try:
            card = deps.character_card(cid)
        except AppError:
            continue
        name = str(card.get("name") or cid)
        desc = str(card.get("description") or card.get("personality") or "")
        if ql not in name.lower() and ql not in desc.lower():
            continue
        items.append(
            {
                "id": cid,
                "title": name,
                "snippet": store_v18_chat._snippet(desc, query) or name,  # noqa: SLF001
                "path": f"/cast/{cid}",
            }
        )
        if len(items) >= limit:
            break
    return items


def _search_knowledge(
    user: User, query: str, limit: int, visible_ids: list[str]
) -> list[dict[str, Any]]:
    service = get_knowledge_service()
    items: list[dict[str, Any]] = []
    for cid in visible_ids:
        try:
            result = service.search(cid, query, top_k=limit)
            chunks = result.get_top(limit)
        except Exception:  # noqa: BLE001 —— 单角色知识索引坏掉不拖垮全局搜索
            logger.debug("知识检索失败 character=%s", cid, exc_info=True)
            continue
        for chunk in chunks:
            items.append(
                {
                    "id": str(chunk.source_id or chunk.source or cid),
                    "title": str(chunk.source or cid),
                    "snippet": store_v18_chat._snippet(  # noqa: SLF001
                        str(chunk.content or ""), query
                    ),
                    "path": f"/knowledge/{cid}",
                }
            )
        if len(items) >= limit:
            break
    return items


@router.get("/search")
async def global_search(
    q: str = Query("", max_length=200, description="搜索关键词"),
    scopes: str = Query("", description="逗号分隔，缺省四类全选"),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """跨消息 / 角色 / 知识 / 动态聚合搜索；每组独立返回。"""
    query = q.strip()
    if not query:
        raise AppError(ERR_INPUT, "搜索关键词不能为空", retryable=False)

    wanted = [s.strip() for s in scopes.split(",") if s.strip()] or list(ALL_SCOPES)
    wanted = [s for s in wanted if s in ALL_SCOPES]

    # 可见角色列表只解析一次，characters / knowledge 两组检索共用，避免重复扫角色目录。
    visible_ids = deps.visible_character_ids(user)

    runners = {
        "messages": lambda: asyncio.to_thread(
            store_v18_chat.search_all_messages, int(user.id), query, limit
        ),
        "characters": lambda: asyncio.to_thread(
            _search_characters, user, query, limit, visible_ids
        ),
        "knowledge": lambda: asyncio.to_thread(
            _search_knowledge, user, query, limit, visible_ids
        ),
        "moments": lambda: asyncio.to_thread(
            store_v18_chat.search_moments, int(user.id), query, limit
        ),
    }
    # 四类检索彼此独立，并发 gather 替代旧的串行 to_thread，总耗时取最慢一组
    # 而非四组之和；单组异常按空列表兜底，不阻断其余。
    tasks = {scope: asyncio.ensure_future(runners[scope]()) for scope in wanted}
    gathered = await asyncio.gather(*tasks.values(), return_exceptions=True)
    groups: list[dict[str, Any]] = []
    for scope, res in zip(tasks.keys(), gathered, strict=True):
        if isinstance(res, Exception):
            logger.debug("搜索 scope=%s 失败", scope, exc_info=res)
            res = []
        groups.append({"scope": scope, "items": res})
    return {"groups": groups}
