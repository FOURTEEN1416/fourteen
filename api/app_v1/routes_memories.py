"""记忆：「她记得的」——读 / 改 / 删（DTO §2.2，C06/C07/J05）。

1.2.0 只有 `GET /memories` 拿 3 条只读展示：用户看到她记错了也改不了。
本版补成可管理的记忆：

* `GET    /memories` —— 分页 + total，类别归一，带 confidence / 可编辑标记；
* `PATCH  /memories/{id}` —— 用户更正（fact / category / confidence）；
* `DELETE /memories/{id}` —— 软删（status=deleted），可追溯，不物理删。

数据源仍是 structured memory 的 `user_facts`，按 `user_id` 前缀归属过滤
（事实表没有角色列，角色维度只能在读侧标注）。
"""

from __future__ import annotations

import logging
import time
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from api.app_v1 import deps
from api.app_v1.contracts import ERR_INPUT
from api.database import User
from utils.local_time import parse_storage_ts
from utils.session_key import owner_of  # noqa: F401 —— 与读侧同口径的归属判定

logger = logging.getLogger("api.app_v1.routes_memories")

router = APIRouter(tags=["app-v1"])

# 上游 category 取值 → App 中文类目（§2.2：偏好/习惯/关系/经历/约定）。
_CATEGORY_MAP: dict[str, str] = {
    "preference": "偏好",
    "habit": "习惯",
    "relationship": "关系",
    "commitment": "约定",
}
_FALLBACK_CATEGORY = "经历"

_MAX_LIMIT = 50
_DEFAULT_LIMIT = 20


class MemoryPatch(BaseModel):
    fact: str | None = None
    category: str | None = None
    confidence: float | None = None


def _structured_memory(orch: Any) -> Any:
    """从编排器取结构化记忆句柄（与 routes_chat 同口径）。"""
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _sm() -> Any:
    try:
        return _structured_memory(deps.orchestrator())
    except Exception:  # noqa: BLE001 —— 编排器未就绪
        return None


def _epoch(value: Any) -> int:
    """存储时间戳 → UTC 纪元秒；无法解析回退 0。"""
    parsed = parse_storage_ts(value)
    if parsed is None:
        return 0
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _normalize_category(raw: Any) -> str:
    text = str(raw or "").strip()
    if text in set(_CATEGORY_MAP.values()) | {_FALLBACK_CATEGORY}:
        return text
    return _CATEGORY_MAP.get(text.lower(), _FALLBACK_CATEGORY)


def _load_facts(user_id: int, limit: int, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """读取当前用户的事实记忆 + 总数；任何异常降级为空。"""
    sm = _sm()
    if sm is None:
        return [], 0
    prefix = f"{user_id}:"
    try:
        with sm.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, fact, category, confidence, created_at, updated_at "
                "FROM user_facts "
                "WHERE status = 'active' AND (user_key = '' OR substr(user_key, 1, ?) = ?) "
                "ORDER BY COALESCE(updated_at, created_at) DESC, id DESC LIMIT ? OFFSET ?",
                (len(prefix), prefix, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM user_facts "
                "WHERE status = 'active' AND (user_key = '' OR substr(user_key, 1, ?) = ?)",
                (len(prefix), prefix),
            ).fetchone()
    except Exception:  # noqa: BLE001 —— 旧库缺表/句柄失效
        logger.warning("user_facts 读取失败，记忆降级: user=%s", user_id)
        return [], 0

    items: list[dict[str, Any]] = []
    for row in rows:
        fact = str(row["fact"] or "").strip()
        if not fact:
            continue
        try:
            confidence = float(row["confidence"] or 0.5)
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = min(1.0, max(0.0, confidence))
        category = _normalize_category(row["category"])
        row_keys = row.keys()  # sqlite3.Row 的 `in` 判断的是值，列名必须查 keys()
        items.append(
            {
                "id": str(row["id"]),
                "fact": fact,
                "category": category,
                "created_at": _epoch(
                    row["updated_at"] if "updated_at" in row_keys else row["created_at"]
                )
                or _epoch(row["created_at"]),
                "confidence": confidence,
                "source": "对话提炼",
                "editable": True,
            }
        )
    return items, int((total or {"n": 0})["n"])


def count_facts(user_id: int) -> int:
    """状态中心用：记忆条数（读不到返回 0）。"""
    _items, total = _load_facts(user_id, 1, 0)
    return total


@router.get("/memories")
async def memories(
    cid: str = Query("", description="角色 id（事实表无角色列，预留过滤位）"),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
    category: str = Query("", description="按类别筛：偏好/习惯/关系/经历/约定"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """用户被她记住的小事：偏好/习惯/关系/经历/约定（DTO §2.2）。"""
    items, total = _load_facts(int(user.id), limit, offset)
    if category:
        want = _normalize_category(category)
        items = [i for i in items if i["category"] == want]
    return {"items": items, "total": total}


@router.patch("/memories/{memory_id}")
async def patch_memory(
    memory_id: str,
    body: MemoryPatch,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """用户更正一条记忆（她说错了，用户有权改）。"""
    sm = _sm()
    if sm is None:
        raise deps.app_error(ERR_INPUT, "记忆还没准备好", retryable=True)
    user_id = int(user.id)
    prefix = f"{user_id}:"
    sets: list[str] = []
    params: list[Any] = []
    if body.fact is not None:
        text = str(body.fact).strip()
        if not text:
            raise deps.app_error(ERR_INPUT, "这条记不住", retryable=False)
        sets.append("fact=?")
        params.append(text[:500])
    if body.category is not None:
        sets.append("category=?")
        params.append(_normalize_category(body.category))
    if body.confidence is not None:
        sets.append("confidence=?")
        params.append(max(0.0, min(1.0, float(body.confidence))))
    if not sets:
        return {"updated": False, "id": memory_id}
    sets.append("updated_at=?")
    params.append(int(time.time()))
    params.extend([int(memory_id), len(prefix), prefix])
    try:
        with sm.get_connection() as conn:
            cur = conn.execute(
                f"UPDATE user_facts SET {', '.join(sets)} WHERE id=? "
                "AND (user_key='' OR substr(user_key,1,?)=?)",
                tuple(params),
            )
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没改成功", retryable=True) from exc
    return {"updated": cur.rowcount > 0, "id": memory_id}


@router.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """删一条记忆（软删：status=deleted，可追溯）。"""
    sm = _sm()
    if sm is None:
        raise deps.app_error(ERR_INPUT, "记忆还没准备好", retryable=True)
    user_id = int(user.id)
    prefix = f"{user_id}:"
    try:
        with sm.get_connection() as conn:
            cur = conn.execute(
                "UPDATE user_facts SET status='deleted', updated_at=? WHERE id=? "
                "AND (user_key='' OR substr(user_key,1,?)=?)",
                (int(time.time()), int(memory_id), len(prefix), prefix),
            )
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没删掉", retryable=True) from exc
    return {"deleted": cur.rowcount > 0, "id": memory_id}
