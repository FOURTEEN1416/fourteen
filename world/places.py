"""地点与章节目录：无角色卡时的 fallback 口径。

角色卡缺失不允许崩溃；loc 未命中目录时按 other 原样保留。
"""

from __future__ import annotations

from world.models import Chapter, Place

# 兜底地点目录（id → 中文名 / 类别）
PLACE_CATALOG: tuple[Place, ...] = (
    Place("home", "出租屋", "home"),
    Place("work", "公司", "work"),
    Place("street", "街上", "street"),
    Place("shop", "便利店", "shop"),
    Place("cafe", "咖啡馆", "cafe"),
    Place("transit", "路上", "transit"),
)

# 兜底章节
DEFAULT_CHAPTER = Chapter("default", "日常", "日常")

_PLACE_BY_ID = {p.id: p for p in PLACE_CATALOG}


def resolve_place(loc: str, name: str = "", kind: str = "other") -> dict[str, str]:
    """把状态里的 loc 解析成 DTO 地点字典。"""
    loc = (loc or "home").strip() or "home"
    catalog = _PLACE_BY_ID.get(loc)
    if catalog is not None:
        return {"id": catalog.id, "name": name or catalog.name, "kind": catalog.kind}
    return {"id": loc, "name": name or loc, "kind": kind}


def resolve_chapter(chapter_id: str, title: str = "", stage: str = "日常") -> dict[str, str]:
    """章节 DTO 字典。"""
    cid = (chapter_id or DEFAULT_CHAPTER.id).strip() or DEFAULT_CHAPTER.id
    return {
        "id": cid,
        "title": title or DEFAULT_CHAPTER.title,
        "stage": stage or DEFAULT_CHAPTER.stage,
    }
