"""1.8.0 心理 / 情绪 / 成就 / 日记 BFF（P1-8）。

数据源（全部为真实链路，取不到即返回空 / unavailable，不造假数据）：
* 情绪趋势：编排器 `orch._emotion.get_history()`（内存情绪序列）；
  编排器未装配时回落到结构化记忆 `chat_history.emotion_tag`；
* 心理快照：proxy `personality_routes` 的 persona_extractor 真实服务，字段照抄；
* 成就：`achievement_engine.recalculate_achievements`（真实统计重算 + 解锁时间）；
* 日记：记忆管线 `mem.ds.get_all_summaries()`（每日回顾摘要），按归属过滤。
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import deps
from api.app_v1.contracts import ERR_CHARACTER, AppError
from api.database import User, get_db

logger = logging.getLogger("api.app_v1.routes_insight_v18")

router = APIRouter(tags=["app-v1"])


def _orch() -> Any:
    from api.deps import deps as core_deps

    return core_deps.orch


# ── 情绪趋势 ──────────────────────────────────────────


def _history_from_orch() -> list[dict[str, Any]]:
    orch = _orch()
    if orch is None:
        return []
    emotion = getattr(orch, "_emotion", None)
    if emotion is None:
        return []
    try:
        return list(emotion.get_history())
    except Exception:  # noqa: BLE001
        logger.warning("读取情绪序列失败", exc_info=True)
        return []


def _history_from_chat() -> list[dict[str, Any]]:
    """编排器不可用时的兜底：聊天历史里的情绪标签（结构化记忆真实表）。"""
    orch = _orch()
    mem = orch.components.get("memory") if orch and getattr(orch, "components", None) else None
    sm = getattr(mem, "structured_memory", None)
    if sm is None or not hasattr(sm, "get_connection"):
        return []
    try:
        with sm.get_connection() as conn:
            rows = conn.execute(
                "SELECT emotion_tag, created_at FROM chat_history "
                "WHERE role='assistant' AND emotion_tag != '' ORDER BY created_at"
            ).fetchall()
    except Exception:  # noqa: BLE001
        logger.debug("读取聊天情绪标签失败", exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        ts = r["created_at"]
        if ts is None:
            continue
        out.append(
            {
                "timestamp": ts,
                "primary_emotion": r["emotion_tag"],
                "intensity": 0.3,
            }
        )
    return out


def _trend_items(history: list[dict[str, Any]], days: int) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for h in history:
        ts = h.get("timestamp") or h.get("created_at") or 0
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            continue
        if ts <= 0:
            continue
        date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        label = str(h.get("primary_emotion") or h.get("emotion_tag") or "平常")
        score = h.get("intensity")
        try:
            score = round(float(score), 3) if score is not None else 0.3
        except (TypeError, ValueError):
            score = 0.3
        buckets.setdefault(date, []).append({"label": label, "score": score})

    items: list[dict[str, Any]] = []
    for date, rows in sorted(buckets.items()):
        labels = Counter(r["label"] for r in rows)
        score = round(sum(r["score"] for r in rows) / len(rows), 3)
        items.append({"date": date, "score": score, "label": labels.most_common(1)[0][0]})
    return items[-days:]


@router.get("/insights/emotion/trend")
async def emotion_trend(
    days: int = Query(7, ge=1, le=30),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """情绪序列：按日聚合的强度分值与主导情绪标签。"""
    history = _history_from_orch() or _history_from_chat()
    return {"items": _trend_items(history, days), "days": days}


# ── 心理快照 ──────────────────────────────────────────


@router.get("/insights/psych/snapshot")
async def psych_snapshot(
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """心理画像 / Big5 摘要（proxy persona_extractor 真实服务，字段照抄）。"""
    from api.routers.personality_routes import _get_pe, _owned_targets

    pe = _get_pe()
    if pe is None:
        return {"status": "unavailable", "scope": "", "snapshots": 0}
    try:
        targets = await _owned_targets(pe, int(user.id), db, None, None)
    except HTTPException:
        targets = []
    except Exception:  # noqa: BLE001
        logger.warning("解析心理画像归属失败", exc_info=True)
        targets = []
    if not targets:
        return {"status": "insufficient_data", "scope": "", "snapshots": 0}
    return pe.profile_summary(targets[0], len(targets))


# ── 成就 ──────────────────────────────────────────────


@router.get("/insights/achievements")
async def achievements(
    cid: str = Query("", description="角色 id；缺省取当前激活角色"),
    user: User = Depends(deps.current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """成就列表：解锁状态 / 进度 / 解锁时间（真实统计重算）。"""
    from api.achievement_engine import recalculate_achievements
    from api.path_security import sanitize_id

    character_id = (cid or "").strip() or deps.active_character_id()
    items = await recalculate_achievements(db, sanitize_id(character_id))
    unlocked = sum(1 for i in items if i["unlocked"])
    return {
        "character_id": character_id,
        "items": items,
        "unlocked_count": unlocked,
        "total": len(items),
    }


# ── 日记 ──────────────────────────────────────────────


def _diary_entries(user_id: int) -> list[dict[str, Any]]:
    orch = _orch()
    mem = orch.components.get("memory") if orch and getattr(orch, "components", None) else None
    ds = getattr(mem, "ds", None)
    if ds is None:
        return []
    try:
        summaries = ds.get_all_summaries() or {}
    except Exception:  # noqa: BLE001
        logger.warning("读取日记摘要失败", exc_info=True)
        return []

    out: list[dict[str, Any]] = []
    for key, summary in summaries.items():
        key_str = str(key)
        if "|" in key_str:
            left, date = key_str.rsplit("|", 1)
            if ":" in left:
                owner, character = left.split(":", 1)
            else:
                owner, character = left, ""
        else:
            owner, character, date = "", "", key_str
        if owner and owner != str(user_id):
            continue
        entry_id = hashlib.md5(key_str.encode("utf-8")).hexdigest()[:16]
        out.append(
            {
                "id": entry_id,
                "date": date,
                "character_id": character,
                "summary": str(summary or ""),
            }
        )
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


@router.get("/insights/diary")
async def diary_list(
    limit: int = Query(20, ge=1, le=60),
    cursor: str = Query("", description="上一页末条日期（YYYY-MM-DD）"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """日记分页：角色每日回顾摘要，按日期倒序。"""
    entries = _diary_entries(int(user.id))
    if cursor:
        entries = [e for e in entries if e["date"] < cursor]
    page = entries[:limit]
    next_cursor = page[-1]["date"] if len(entries) > limit and page else None
    return {"items": page, "next_cursor": next_cursor}


@router.get("/insights/diary/{entry_id}")
async def diary_detail(
    entry_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """单篇日记详情；不属于本人或不存在 → 404 信封。"""
    for entry in _diary_entries(int(user.id)):
        if entry["id"] == entry_id:
            return {"item": entry}
    raise AppError(ERR_CHARACTER, "日记不存在", retryable=False)
