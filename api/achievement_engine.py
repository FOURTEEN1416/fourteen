from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import CharacterAchievement
from api.deps import deps
from api.path_security import sanitize_id
from utils.local_time import to_api_utc
from utils.project_paths import project_path

logger = logging.getLogger("api.achievement_engine")
_MEMORY_FACTS_DIR = project_path("data", "character_memory")
@dataclass(frozen=True)
class AchievementDef:
    achievement_id: str
    name: str
    description: str
    category: str
    metric: str
    target: int
ACHIEVEMENTS: tuple[AchievementDef, ...] = (
    AchievementDef("companion_first", "初次相识", "沉淀下第一份共同记忆", "companion", "memories", 1),
    AchievementDef("companion_week", "相伴七日", "与该角色累计 7 天日记", "companion", "diary", 7),
    AchievementDef("companion_month", "相伴一月", "与该角色累计 30 天日记", "companion", "diary", 30),
    AchievementDef("memory_10", "记忆初绽", "长期记忆达到 10 条", "memory", "memories", 10),
    AchievementDef("memory_50", "博闻强识", "长期记忆达到 50 条", "memory", "memories", 50),
    AchievementDef("voice_bound", "初声", "为角色绑定专属音色", "interaction", "voice", 1),
    AchievementDef("favorite_first", "珍藏一刻", "收藏第一条记忆", "interaction", "favorites", 1),
    AchievementDef("knowledge_first", "知识筑基", "角色知识库写入第一批知识块", "exploration", "knowledge", 1),
    AchievementDef("knowledge_50", "学富五车", "角色知识库达到 50 个知识块", "exploration", "knowledge", 50),
    AchievementDef("dates_first", "铭记之日", "配置第一个重要日期", "exploration", "dates", 1),
)
def _count_memory_facts(character_id: str) -> int:
    safe_id = sanitize_id(character_id)
    if not safe_id:
        return 0
    path = _MEMORY_FACTS_DIR / f"{safe_id}.json"
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return len(data) if isinstance(data, list) else 0
    except Exception:  # noqa: BLE001
        logger.warning("成就引擎读取记忆事实失败: %s", character_id, exc_info=True)
        return 0
def _memory_component() -> Any:
    orch = deps.orch
    components = getattr(orch, "components", None) or {}
    return components.get("memory") if orch is not None else None
def _diary_keys_from_source(mem: Any) -> list[str] | None:
    sm = getattr(mem, "structured_memory", None)
    conn_ctx = getattr(sm, "get_connection", None)
    if not callable(conn_ctx):
        return None
    try:
        with conn_ctx() as conn:
            rows = conn.execute("SELECT date FROM daily_summaries").fetchall()
    except Exception as e:  # noqa: BLE001
        logger.warning("成就引擎读取日记真源失败（退回进程视图）: %s", e)
        return None
    return [str(r[0]) for r in rows if r and r[0] is not None]
def _diary_character(key: str) -> str:
    parts = str(key).split("|")
    return parts[-2] if len(parts) >= 3 else ""
def _count_diary(character_id: str) -> int:
    mem = _memory_component()
    if mem is None:
        return 0
    keys = _diary_keys_from_source(mem)
    if keys is None:
        ds = getattr(mem, "ds", None)
        try:
            keys = list((ds.get_all_summaries() or {}).keys()) if ds is not None else []
        except Exception:  # noqa: BLE001
            logger.warning("成就引擎读取日记进程视图失败", exc_info=True)
            keys = []
    cid = str(character_id or "")
    return len({str(k).split("|")[-1] for k in keys if _diary_character(k) == cid})
def _count_knowledge(character_id: str) -> int:
    try:
        from shisi.knowledge.character_knowledge_service import get_knowledge_service
        stats = get_knowledge_service().get_stats(character_id)
        return int(stats.get("total_chunks", 0) or 0)
    except Exception:  # noqa: BLE001
        logger.debug("成就引擎读取知识库失败: %s", character_id, exc_info=True)
        return 0
def _count_dates(character_id: str) -> int:
    try:
        from utils.important_dates import load_dates
        return len(load_dates(character_id))
    except Exception:  # noqa: BLE001
        logger.debug("成就引擎读取重要日期失败: %s", character_id, exc_info=True)
        return 0
def _voice_bound(character_id: str) -> int:
    try:
        config = deps.get_character_voice_manager().get_voice_config(character_id)
        return 1 if config else 0
    except Exception:  # noqa: BLE001
        logger.debug("成就引擎读取音色绑定失败: %s", character_id, exc_info=True)
        return 0
def _count_favorites(character_id: str) -> int:
    try:
        fav_mgr = getattr(deps.shisi_reg, "favorite_manager", None) if deps.shisi_reg else None
        if fav_mgr is None:
            return 0
        return len(fav_mgr.list_favorites(character_id))
    except Exception:  # noqa: BLE001
        logger.debug("成就引擎读取收藏失败: %s", character_id, exc_info=True)
        return 0
def collect_metrics(character_id: str) -> dict[str, int]:
    return {
        "memories": _count_memory_facts(character_id),
        "diary": _count_diary(character_id),
        "knowledge": _count_knowledge(character_id),
        "dates": _count_dates(character_id),
        "voice": _voice_bound(character_id),
        "favorites": _count_favorites(character_id),
    }
async def recalculate_achievements(session: AsyncSession, character_id: str) -> list[dict[str, Any]]:
    metrics = collect_metrics(character_id)
    result = await session.execute(
        select(CharacterAchievement).where(CharacterAchievement.character_id == character_id)
    )
    existing = {row.achievement_id: row for row in result.scalars().all()}
    items: list[dict[str, Any]] = []
    for adef in ACHIEVEMENTS:
        progress = int(metrics.get(adef.metric, 0))
        row = existing.get(adef.achievement_id)
        if row is None:
            row = CharacterAchievement(
                character_id=character_id,
                achievement_id=adef.achievement_id,
                progress=progress,
                target=adef.target,
                unlocked_at=None,
            )
            session.add(row)
        else:
            row.progress = progress
            row.target = adef.target
        if progress >= adef.target and row.unlocked_at is None:
            from datetime import datetime, timezone
            row.unlocked_at = datetime.now(timezone.utc)
        items.append(
            {
                "achievement_id": adef.achievement_id,
                "name": adef.name,
                "description": adef.description,
                "category": adef.category,
                "target": adef.target,
                "progress": progress,
                "unlocked": progress >= adef.target or row.unlocked_at is not None,
                "unlocked_at": to_api_utc(row.unlocked_at),
            }
        )
    await session.commit()
    return items
