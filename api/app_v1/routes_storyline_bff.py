"""剧情线编辑器 BFF（1.8.0，P1-2）：章节 / 节点 / 走向三类 CRUD + 真实检测。

真实后端剧情线模型是角色卡 `storyline_config`（阶段/结局，`shisi/storyline/config.py`）；
章节-节点-走向树此前没有服务层能力，本路由把可编辑树落到 `store_v18_storyline`
（`app_v18_` 前缀表，按 user_id + character_id 隔离）。

- 读：`GET /storyline/{cid}` 返回扁平三数组 chapters / nodes / branches
  （含 enabled / order / condition），与 App `StorylineDetail` 结构一致。
- 写：章节、节点、走向各有 POST / PUT / DELETE；写入后回读一致。
- 检测：`POST /storyline/{cid}/detect` 复用 `StorylineDetector`（与 `storyline_routes`
  同一套正则）跑真实检测，并叠加树结构校验，问题列表为 issues
  （level / code / message / chapter_id / node_id）。
- 回放一致：每次写剧情线都向世界账本追加一条 system 事件，`GET /world/{cid}/replay`
  能立即读到本次编排（事件 action 即章节标题/节点标题/走向标签）。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.app_v1 import deps, store_v18_storyline
from api.app_v1.contracts import ERR_CHARACTER, ERR_INPUT
from api.database import User

logger = logging.getLogger("api.app_v1.routes_storyline_bff")

router = APIRouter(tags=["app-v1"])


# ── 请求体 ─────────────────────────────────────────────────────────────


class ChapterBody(BaseModel):
    title: str | None = Field(None, max_length=200)
    stage: str | None = Field(None, max_length=120)
    summary: str | None = Field(None, max_length=2000)
    order: int | None = Field(None, ge=0)
    enabled: bool | None = None
    condition: str | None = Field(None, max_length=500)


class NodeBody(BaseModel):
    chapter_id: str | None = Field(None, max_length=64)
    title: str | None = Field(None, max_length=200)
    detail: str | None = Field(None, max_length=4000)
    tone: str | None = Field(None, max_length=120)
    order: int | None = Field(None, ge=0)
    enabled: bool | None = None
    condition: str | None = Field(None, max_length=500)


class BranchBody(BaseModel):
    node_id: str | None = Field(None, max_length=64)
    next_node_id: str | None = Field(None, max_length=64)
    label: str | None = Field(None, max_length=200)
    condition: str | None = Field(None, max_length=500)
    order: int | None = Field(None, ge=0)
    enabled: bool | None = None


# ── 内部工具 ─────────────────────────────────────────────────────────────


def _ensure_visible(user: User, cid: str) -> None:
    """角色不存在或当前用户不可见 → 404 APP_CHARACTER_NOT_FOUND（不返回 403）。"""
    if cid not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)


def _replay_event(
    user_id: int,
    cid: str,
    *,
    kind: str,
    title: str,
    entry_id: str,
    detail: str,
) -> None:
    """写剧情线后向世界账本追加一条 system 事件，保证回放立即可见。"""
    svc = deps.world_service()
    svc.append_event(
        user_id,
        actors=[f"character:{cid}"],
        witnesses=[f"user:{user_id}"],
        loc="home",
        action=title[:120],
        cause=f"剧情线编辑器 · {kind}：{title}",
        effect=f"{kind}已保存（{entry_id}）{detail}".strip(),
        salience=0.3,
        visibility="private",
        source="system",
        character_id=cid,
    )


async def _record_replay(**kwargs: Any) -> None:
    await asyncio.to_thread(_replay_event, **kwargs)


# ── 读：剧情线树 ───────────────────────────────────────────────────────


@router.get("/storyline/{cid}")
async def storyline_tree(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """章节/节点/走向扁平三数组（含 enabled / order / 条件）。"""
    _ensure_visible(user, cid)
    tree = store_v18_storyline.get_tree(int(user.id), cid)
    # 顶层 enabled 以角色卡 storyline_config 为准；卡上未启用则按 false 返回。
    card = deps.character_card(cid)
    config_data = card.get("storyline_config") or {}
    tree["enabled"] = bool(config_data.get("enabled", False))
    tree["character_id"] = cid
    return tree


# ── 章节 CRUD ───────────────────────────────────────────────────────────


@router.post("/storyline/{cid}/chapters")
async def create_chapter(
    cid: str,
    body: ChapterBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    title = (body.title or "").strip()
    if not title:
        raise deps.app_error(ERR_INPUT, "章节标题不能为空", retryable=False)
    chapter = store_v18_storyline.create_chapter(
        int(user.id),
        cid,
        title=title,
        stage=body.stage or "",
        summary=body.summary or "",
        order=body.order or 0,
        enabled=body.enabled if body.enabled is not None else True,
        condition=body.condition or "",
    )
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="章节",
        title=chapter["title"],
        entry_id=chapter["id"],
        detail=f" · {chapter['summary']}" if chapter["summary"] else "",
    )
    return chapter


@router.put("/storyline/{cid}/chapters/{chapter_id}")
async def update_chapter(
    cid: str,
    chapter_id: str,
    body: ChapterBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    chapter = store_v18_storyline.update_chapter(
        int(user.id),
        cid,
        chapter_id,
        title=body.title,
        stage=body.stage,
        summary=body.summary,
        order=body.order,
        enabled=body.enabled,
        condition=body.condition,
    )
    if chapter is None:
        raise deps.app_error(ERR_CHARACTER, "章节不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="章节",
        title=chapter["title"],
        entry_id=chapter["id"],
        detail=f" · {chapter['summary']}" if chapter["summary"] else "",
    )
    return chapter


@router.delete("/storyline/{cid}/chapters/{chapter_id}")
async def delete_chapter(
    cid: str,
    chapter_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    ok = store_v18_storyline.delete_chapter(int(user.id), cid, chapter_id)
    if not ok:
        raise deps.app_error(ERR_CHARACTER, "章节不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="章节",
        title=f"删除章节 {chapter_id}",
        entry_id=chapter_id,
        detail="",
    )
    return {"deleted": True, "id": chapter_id, "chapter_id": chapter_id}


# ── 节点 CRUD ───────────────────────────────────────────────────────────


@router.post("/storyline/{cid}/nodes")
async def create_node(
    cid: str,
    body: NodeBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    chapter_id = (body.chapter_id or "").strip()
    title = (body.title or "").strip()
    if not chapter_id or not title:
        raise deps.app_error(ERR_INPUT, "节点需要所属章节与标题", retryable=False)
    node = store_v18_storyline.create_node(
        int(user.id),
        cid,
        chapter_id=chapter_id,
        title=title,
        detail=body.detail or "",
        tone=body.tone or "",
        order=body.order or 0,
        enabled=body.enabled if body.enabled is not None else True,
        condition=body.condition or "",
    )
    if node is None:
        raise deps.app_error(ERR_CHARACTER, "所属章节不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="节点",
        title=node["title"],
        entry_id=node["id"],
        detail=f" · {node['detail']}" if node["detail"] else "",
    )
    return node


@router.put("/storyline/{cid}/nodes/{node_id}")
async def update_node(
    cid: str,
    node_id: str,
    body: NodeBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    node = store_v18_storyline.update_node(
        int(user.id),
        cid,
        node_id,
        chapter_id=body.chapter_id,
        title=body.title,
        detail=body.detail,
        tone=body.tone,
        order=body.order,
        enabled=body.enabled,
        condition=body.condition,
    )
    if node is None:
        raise deps.app_error(ERR_CHARACTER, "节点不存在或所属章节无效", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="节点",
        title=node["title"],
        entry_id=node["id"],
        detail=f" · {node['detail']}" if node["detail"] else "",
    )
    return node


@router.delete("/storyline/{cid}/nodes/{node_id}")
async def delete_node(
    cid: str,
    node_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    ok = store_v18_storyline.delete_node(int(user.id), cid, node_id)
    if not ok:
        raise deps.app_error(ERR_CHARACTER, "节点不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="节点",
        title=f"删除节点 {node_id}",
        entry_id=node_id,
        detail="",
    )
    return {"deleted": True, "id": node_id, "node_id": node_id}


# ── 走向（分支）CRUD ─────────────────────────────────────────────────────


@router.post("/storyline/{cid}/branches")
async def create_branch(
    cid: str,
    body: BranchBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    node_id = (body.node_id or "").strip()
    label = (body.label or "").strip()
    if not node_id or not label:
        raise deps.app_error(ERR_INPUT, "走向需要所属节点与名称", retryable=False)
    branch = store_v18_storyline.create_branch(
        int(user.id),
        cid,
        node_id=node_id,
        next_node_id=(body.next_node_id or "").strip(),
        label=label,
        condition=body.condition or "",
        order=body.order or 0,
        enabled=body.enabled if body.enabled is not None else True,
    )
    if branch is None:
        raise deps.app_error(ERR_CHARACTER, "所属节点或终点节点不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="走向",
        title=branch["label"],
        entry_id=branch["id"],
        detail=f" · 条件：{branch['condition']}" if branch["condition"] else "",
    )
    return branch


@router.put("/storyline/{cid}/branches/{branch_id}")
async def update_branch(
    cid: str,
    branch_id: str,
    body: BranchBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    branch = store_v18_storyline.update_branch(
        int(user.id),
        cid,
        branch_id,
        node_id=body.node_id,
        next_node_id=body.next_node_id,
        label=body.label,
        condition=body.condition,
        order=body.order,
        enabled=body.enabled,
    )
    if branch is None:
        raise deps.app_error(ERR_CHARACTER, "走向不存在或节点无效", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="走向",
        title=branch["label"],
        entry_id=branch["id"],
        detail=f" · 条件：{branch['condition']}" if branch["condition"] else "",
    )
    return branch


@router.delete("/storyline/{cid}/branches/{branch_id}")
async def delete_branch(
    cid: str,
    branch_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    _ensure_visible(user, cid)
    ok = store_v18_storyline.delete_branch(int(user.id), cid, branch_id)
    if not ok:
        raise deps.app_error(ERR_CHARACTER, "走向不存在", retryable=False)
    await _record_replay(
        user_id=int(user.id),
        cid=cid,
        kind="走向",
        title=f"删除走向 {branch_id}",
        entry_id=branch_id,
        detail="",
    )
    return {"deleted": True, "id": branch_id, "branch_id": branch_id}


# ── 检测 ────────────────────────────────────────────────────────────────


def _detect_issues(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """树结构校验：返回问题列表（level / code / message / chapter_id / node_id）。"""
    issues: list[dict[str, Any]] = []
    chapters = tree.get("chapters", [])
    nodes = tree.get("nodes", [])
    branches = tree.get("branches", [])

    if not chapters:
        issues.append({
            "level": "warning",
            "code": "tree/empty",
            "message": "剧情线还没有章节",
            "chapter_id": None,
            "node_id": None,
        })
        return issues

    chapter_ids = {ch["id"] for ch in chapters}
    node_ids = {node["id"] for node in nodes}

    for chapter in chapters:
        if not chapter.get("title"):
            issues.append({
                "level": "error",
                "code": "chapter/missing-title",
                "message": "章节缺少标题",
                "chapter_id": chapter["id"],
                "node_id": None,
            })
        if not chapter.get("enabled"):
            issues.append({
                "level": "warning",
                "code": "chapter/disabled",
                "message": f"章节「{chapter['title']}」已停用",
                "chapter_id": chapter["id"],
                "node_id": None,
            })

    for node in nodes:
        if node["chapter_id"] not in chapter_ids:
            issues.append({
                "level": "error",
                "code": "node/orphan",
                "message": "节点所属章节不存在",
                "chapter_id": node["chapter_id"],
                "node_id": node["id"],
            })
        if not node.get("enabled"):
            issues.append({
                "level": "warning",
                "code": "node/disabled",
                "message": f"节点「{node['title']}」已停用",
                "chapter_id": node["chapter_id"],
                "node_id": node["id"],
            })

    for branch in branches:
        if branch["node_id"] not in node_ids:
            issues.append({
                "level": "error",
                "code": "branch/missing-source",
                "message": "走向所属节点不存在",
                "chapter_id": None,
                "node_id": branch["id"],
            })
        if branch.get("next_node_id") and branch["next_node_id"] not in node_ids:
            issues.append({
                "level": "error",
                "code": "branch/missing-target",
                "message": "走向终点节点不存在",
                "chapter_id": None,
                "node_id": branch["id"],
            })
        if not branch.get("condition"):
            issues.append({
                "level": "warning",
                "code": "branch/no-condition",
                "message": "走向未设置触发条件",
                "chapter_id": None,
                "node_id": branch["id"],
            })
    return issues


@router.post("/storyline/{cid}/detect")
async def detect_storyline(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """真实跑剧情检测（复用 StorylineDetector）+ 树结构问题列表。"""
    _ensure_visible(user, cid)
    card = deps.character_card(cid)
    search_text = " ".join([
        str(card.get("description") or ""),
        str(card.get("personality") or ""),
        str(card.get("core_anchors") or ""),
    ])

    from shisi.storyline.detector import StorylineDetector

    result = StorylineDetector.detect_from_text(search_text)
    tree = store_v18_storyline.get_tree(int(user.id), cid)
    return {
        "has_storyline": result.has_storyline,
        "confidence": result.confidence,
        "matched_patterns": result.matched_patterns,
        "suggested": result.suggested_config.to_dict() if result.suggested_config else None,
        "issues": _detect_issues(tree),
    }
