"""1.8.0 角色资产 BFF（P1-9：导出 / 预设 / 语音克隆 / 风格训练）。

本文件只做投影与转发：真实读写全部落在既有上游服务层
（character_routes / character_template_routes / clone_routes / training_mgr），
不发明字段、不绕过权限。
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.app_v1 import deps
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_INTERNAL,
)
from api.database import User
from utils.character_helpers import card_owner_key, sanitize_character_name
from utils.character_resolver import is_builtin
from voice.clone_data_manager import safe_person_id

logger = logging.getLogger("api.app_v1.routes_assets_v18")

router = APIRouter(tags=["app-v1"])


def _readable(cid: str, user: User) -> dict[str, Any]:
    """读路径：内置恒可见；其余按当前账号可见名单判定，不可见按 404 语义。"""
    if not is_builtin(cid) and cid not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return deps.character_card(cid)


def _writable(cid: str, user: User) -> dict[str, Any]:
    """写路径：内置拒改；他人角色按 404 语义拒绝。"""
    if is_builtin(cid):
        raise deps.app_error(ERR_INPUT, "内置角色不能编辑", retryable=False)
    card = deps.character_card(cid)
    owner = card_owner_key(card)
    if owner and owner != str(user.id):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return card


# ── 角色卡导出 ──────────────────────────────────────────────


@router.get("/characters/{cid}/card/export")
async def export_character_card(
    cid: str,
    format: str = Query("json", pattern="^(json|png)$"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """导出可下载角色卡：JSON 直出；PNG 走 shisi tEXt 编解码，回 base64 + 文件名。"""
    card = _readable(cid, user)
    if format == "png":
        from shisi.character.png_codec import PNGCodecError, embed_card_to_png

        try:
            png_bytes = embed_card_to_png(card)
        except PNGCodecError as exc:
            raise deps.app_error(ERR_INTERNAL, "PNG 生成失败", retryable=True) from exc
        safe_name = re.sub(r"[^\w\u4e00-\u9fff]", "_", str(card.get("name") or cid)).strip("_")[:50]
        return {
            "format": "png",
            "filename": f"{safe_name or cid}.png",
            "mime": "image/png",
            "size": len(png_bytes),
            "data_base64": base64.b64encode(png_bytes).decode("ascii"),
        }
    return {
        "format": "json",
        "filename": f"character-{cid}.json",
        "mime": "application/json",
        "card": card,
    }


# ── 预设 / 模板实例化 ───────────────────────────────────────


@router.get("/character-templates")
async def list_character_templates(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """策展预设角色列表（口径同 character_template_routes.list_character_templates）。"""
    from api.routers.character_template_routes import (
        _is_curated_template,
        _list_all_characters,
        _load_template_config,
        _template_summary,
    )

    cfg = _load_template_config()
    if not cfg["enabled"]:
        return {"templates": [], "total": 0}
    templates: list[dict[str, Any]] = []
    for card in _list_all_characters():
        template_id = str(card.get("id") or "").strip()
        if _is_curated_template(template_id, card, cfg):
            templates.append(_template_summary(card))
    return {"templates": templates, "total": len(templates)}


class FromTemplateBody(BaseModel):
    template_id: str = Field(..., min_length=1, max_length=128)
    name: str | None = Field(None, max_length=40)


@router.post("/characters/from-template")
async def create_from_template(
    body: FromTemplateBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """由预设模板克隆一份归当前账号的新角色；可选覆盖名字。"""
    from api.routers.character_routes import _load_character, _save_character
    from api.routers.character_template_routes import (
        TemplateNotAvailableError,
        TemplateSaveError,
        clone_template_for_user,
    )

    try:
        created = clone_template_for_user(body.template_id, int(user.id))
    except TemplateNotAvailableError as exc:
        raise deps.app_error(ERR_CHARACTER, "模板不存在", retryable=False) from exc
    except TemplateSaveError as exc:
        raise deps.app_error(ERR_INTERNAL, "克隆模板失败", retryable=True) from exc

    new_id = str(created["id"])
    if body.name and str(body.name).strip():
        clone = _load_character(new_id) or {"id": new_id}
        clone["name"] = sanitize_character_name(body.name)
        if not _save_character(new_id, clone):
            raise deps.app_error(ERR_INTERNAL, "角色改名没存下来", retryable=True)
        created["name"] = clone["name"]
    return {**created, "status": "created", "character_id": new_id}


# ── 语音 / 风格克隆 ─────────────────────────────────────────


class CloneDatasetBody(BaseModel):
    conversations: list[dict[str, Any]] = Field(default_factory=list)
    name: str | None = Field(None, max_length=128)


def _normalize_conversations(raw: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """复用 clone_routes 的标准化口径，返回 (对话, 告警)。"""
    from api.routers.clone_routes import normalize_clone_conversations

    conversations, _errors, warnings, _stats = normalize_clone_conversations(raw)
    return conversations, warnings


def _clone_dataset(person_id: str, conversations: list[dict[str, Any]], owner: str) -> None:
    from api.deps import deps as core_deps

    mgr = core_deps.get_clone_mgr()
    mgr.save_dataset(person_id, conversations, owner=owner)


@router.post("/characters/{cid}/voice-clone")
async def voice_clone(
    cid: str,
    body: CloneDatasetBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """聊天记录复刻：标准化对话 → 本地风格分析 → 落本人数据集分区，返回预览结果。"""
    _writable(cid, user)
    conversations, warnings = _normalize_conversations(body.conversations)
    if not conversations:
        raise deps.app_error(ERR_INPUT, "没找到可用于复刻的对话", retryable=False)
    raw_target = str(body.name or f"vc_{cid}").strip()
    try:
        person_id = safe_person_id(raw_target)
    except ValueError as exc:
        raise deps.app_error(ERR_INPUT, str(exc), retryable=False) from exc

    from api.routers.clone_routes import _build_clone_preview_from_conversations

    preview = await asyncio.to_thread(
        _build_clone_preview_from_conversations, person_id, conversations
    )
    _clone_dataset(person_id, conversations, str(user.id))
    return {
        "person_id": person_id,
        "persisted": True,
        "sample_count": len(conversations),
        "persona": preview.get("persona"),
        "style_report": preview.get("style_report"),
        "warnings": warnings,
    }


@router.get("/characters/{cid}/training")
async def training_status(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """风格训练状态：管线是否可用 + 训练管理器当前进度（不联网）。"""
    _writable(cid, user)
    try:
        import clone_training  # noqa: F401

        available = True
        description = "风格提取管线已就绪（训练管线：提示词注入模式，无 LoRA 微调）"
    except ImportError:
        available = False
        description = "风格提取模块未安装"
    from api.deps import deps as core_deps

    state = core_deps.training_mgr.get_state() if core_deps.training_mgr else {}
    return {
        "available": available,
        "description": description,
        "steps": ["style_analyze", "tone_mimic_inject"],
        "state": state,
    }


@router.post("/characters/{cid}/training/datasets")
async def register_training_dataset(
    cid: str,
    body: CloneDatasetBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """登记风格训练数据集：对话标准化后落本人数据集分区。"""
    _writable(cid, user)
    conversations, warnings = _normalize_conversations(body.conversations)
    if not conversations:
        raise deps.app_error(ERR_INPUT, "没找到可用于训练的对话", retryable=False)
    raw_target = str(body.name or f"td_{cid}").strip()
    try:
        person_id = safe_person_id(raw_target)
    except ValueError as exc:
        raise deps.app_error(ERR_INPUT, str(exc), retryable=False) from exc
    _clone_dataset(person_id, conversations, str(user.id))
    return {
        "person_id": person_id,
        "persisted": True,
        "sample_count": len(conversations),
        "warnings": warnings,
    }
