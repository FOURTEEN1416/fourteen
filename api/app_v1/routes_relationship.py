"""关系：GET /relationship/{cid}（DTO §2.2）。

message_count / first_chat_at 从 structured memory 的 chat_history 按 owner 过滤统计
（双向，role 不限）；读不到数据时返回全 0 + 「初识」，绝不 500。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.app_v1 import deps, store_v18_storyline
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT
from api.database import User
from utils.local_time import now_local, parse_storage_ts
from utils.session_key import owner_of

logger = logging.getLogger("api.app_v1.routes_relationship")

router = APIRouter(tags=["app-v1"])

_BEIJING = timezone(timedelta(hours=8))


class RelationshipBody(BaseModel):
    description: str | None = Field(None, max_length=1000)
    tags: list[str] | None = Field(None, max_length=50)


def _structured_memory(orch: Any) -> Any:
    """从编排器取结构化记忆句柄（与 routes_chat 同口径）。"""
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _epoch(value: Any) -> int | None:
    """存储时间戳 → UTC 纪元秒；无法解析返回 None。"""
    parsed = parse_storage_ts(value)
    if parsed is None:
        return None
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _chat_stats(user_id: int, character_id: str) -> tuple[int, int | None]:
    """统计该用户与角色的双向消息条数、首次对话时刻；任何异常降级为空统计。"""
    try:
        orch = deps.orchestrator()
    except Exception:  # noqa: BLE001 —— 编排器未就绪
        return 0, None
    sm = _structured_memory(orch)
    if sm is None:
        return 0, None
    try:
        with sm.get_connection() as conn:
            rows = conn.execute(
                "SELECT created_at, session_id FROM chat_history "
                "WHERE character_id=? AND session_id LIKE ?",
                (character_id, f"{int(user_id)}:%"),
            ).fetchall()
    except Exception:  # noqa: BLE001 —— 旧库缺表/句柄失效
        logger.warning("chat_history 读取失败，关系降级: user=%s cid=%s", user_id, character_id)
        return 0, None

    owned_epochs: list[int] = []
    for row in rows:
        if owner_of(str(row["session_id"] or "")) != user_id:
            continue
        epoch = _epoch(row["created_at"])
        if epoch is not None:
            owned_epochs.append(epoch)
    if not owned_epochs:
        return 0, None
    return len(owned_epochs), min(owned_epochs)


def _stage(days: int, message_count: int) -> str:
    """亲密度阶段：按天/条数逐级判定，从高到低回落。"""
    if days <= 0 or message_count <= 0:
        return "初识"
    if days >= 90 or message_count >= 1000:
        return "离不开"
    if days >= 30 or message_count >= 300:
        return "亲近"
    if days >= 7 or message_count >= 50:
        return "熟悉"
    return "初识"


def _ensure_visible(user: User, character_id: str) -> None:
    """角色不存在或当前用户不可见 → 404 APP_CHARACTER_NOT_FOUND（绝不返回 403）。"""
    if character_id not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)


@router.get("/relationship/{character_id}")
async def relationship(
    character_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """在一起天数、消息条数、首次对话时刻、亲密度阶段 + 自定义描述/标签（DTO §2.2）。"""
    _ensure_visible(user, character_id)
    message_count, first_chat_at = _chat_stats(int(user.id), character_id)

    if first_chat_at is None:
        days_together = 0
        first_ts: int | None = None
    else:
        first_day = (
            datetime.fromtimestamp(first_chat_at, tz=_BEIJING)
            .date()
        )
        today = now_local().date()
        days_together = max(1, (today - first_day).days + 1)
        first_ts = first_chat_at

    meta = store_v18_storyline.get_relation_meta(int(user.id), character_id)
    return {
        "character_id": str(character_id),
        "days_together": days_together,
        "message_count": message_count,
        "first_chat_at": first_ts,
        "stage": _stage(days_together, message_count),
        "description": meta["description"],
        "tags": meta["tags"],
    }


@router.put("/relationship/{character_id}")
async def update_relationship(
    character_id: str,
    body: RelationshipBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """写入关系自定义描述与标签（按 user_id + character_id 隔离），回读同字段。"""
    _ensure_visible(user, character_id)
    if body.description is None and body.tags is None:
        raise deps.app_error(ERR_INPUT, "描述或标签至少传一项", retryable=False)
    meta = store_v18_storyline.put_relation_meta(
        int(user.id),
        character_id,
        description=body.description,
        tags=body.tags,
    )
    message_count, first_chat_at = _chat_stats(int(user.id), character_id)
    days_together = 0 if first_chat_at is None else max(
        1,
        (now_local().date() - datetime.fromtimestamp(first_chat_at, tz=_BEIJING).date()).days + 1,
    )
    return {
        "character_id": str(character_id),
        "days_together": days_together,
        "message_count": message_count,
        "first_chat_at": first_chat_at,
        "stage": _stage(days_together, message_count),
        "description": meta["description"],
        "tags": meta["tags"],
    }
