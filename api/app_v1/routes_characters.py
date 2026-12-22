"""角色库与资料投影

契约见 docs/app/contracts/02-app-v1-rest.md。本文件由该域 owner 实现，
路由前缀在 api/app_v1/router.py 统一加 /api/app/v1，此处不要再写前缀。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import assets, deps, store, style, threads
from api.app_v1.contracts import (
    ERR_CHARACTER,
    ERR_INPUT,
    ERR_INTERNAL,
    CharacterDraftBody,
    CharacterPreviewBody,
    StyleProfileBody,
)
from api.database import User, UserActiveCharacter, get_db
from utils.character_resolver import is_builtin
from utils.reply_sanitizer import clean_reasoning

router = APIRouter(tags=["app-v1"])


def _summary(
    card: dict[str, Any],
    character_id: str,
    active_id: str,
    unread: dict[str, int],
    request: Request,
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    """角色库条目（CharacterSummary，DTO §2.2）。

    激活字段语义（不伪造）：
    * `active` / `current_character_id`：当前**选中**的角色（个人选择，旧语义不变）；
    * `chat_ready` / `activated`：该用户已为这个角色建立可聊会话（`app_thread`
      direct 绑定存在），即「在陪 / 可聊」；没有会话一律 False，不按可见名单冒充。
    """
    name = str(card.get("name") or character_id)
    avatar = str(card.get("avatar_url") or card.get("avatar") or "")
    chat_ready = bool(
        user_id is not None and threads.get_session(user_id, "direct", character_id)
    )
    return {
        "id": character_id,
        "name": name,
        "avatar_url": assets.avatar_url(request, character_id, avatar),
        "relationship": str(card.get("relationship") or card.get("relation") or ""),
        "tagline": str(
            card.get("tagline")
            or card.get("description")
            or card.get("creator_notes")
            or ""
        ),
        "chapter": str(
            card.get("chapter")
            or card.get("chapter_title")
            or card.get("chapter_id")
            or ""
        ),
        "active": character_id == active_id,
        "current_character_id": active_id,
        "chat_ready": chat_ready,
        "activated": chat_ready,
        "unread": int(unread.get(f"chat:{character_id}", 0) or 0),
        "last_message": None,
        "builtin": is_builtin(character_id),
    }


def _is_visible(character_id: str, user: User) -> bool:
    """内置角色恒可见；其余按用户可见名单判定，不可见一律 404 语义。"""
    if is_builtin(character_id):
        return True
    return character_id in deps.visible_character_ids(user)


def _load_card(character_id: str) -> dict[str, Any]:
    """取角色卡：内置角色返回默认卡，其余走 deps.character_card（缺失抛 AppError）。"""
    if is_builtin(character_id):
        from api.routers.character_routes import _builtin_default_card

        return _builtin_default_card()
    return deps.character_card(character_id)


async def _now_view(user_id: int, character_id: str) -> dict[str, Any] | None:
    """该角色的此刻摘要；世界域失败时降级为 null，不抛 500。"""
    try:
        svc = deps.world_service()
    except Exception:  # noqa: BLE001 —— 世界域未就绪/离线
        return None
    try:
        return await asyncio.to_thread(svc.now_view, user_id, character_id)
    except Exception:  # noqa: BLE001
        return None


async def _persist_active_character(
    db: AsyncSession, user_id: int, character_id: str
) -> None:
    """写入「当前激活角色」（与上游激活路由的个人选择分支同口径）。"""
    result = await db.execute(
        select(UserActiveCharacter).where(UserActiveCharacter.user_id == user_id)
    )
    row = result.scalar_one_or_none()
    if row is None:
        db.add(UserActiveCharacter(user_id=user_id, character_id=character_id))
    else:
        row.character_id = character_id
    await db.commit()

    # 同步女友管理器在位实例（非阻塞，缺失即跳过）。
    from api.deps import deps as core_deps

    if core_deps.gf and hasattr(core_deps.gf, "set_user_character"):
        with contextlib.suppress(Exception):
            core_deps.gf.set_user_character(str(user_id), character_id)

    # 角色卡变更后失效既有知识索引缓存（非阻塞）。
    with contextlib.suppress(Exception):
        from api.routers.character_routes import _invalidate_knowledge_index

        _invalidate_knowledge_index(character_id)


# ── 端点 ──────────────────────────────────────────────


@router.get("/characters")
async def list_characters(
    request: Request,
    user: User = Depends(deps.current_user),
) -> list[dict[str, Any]]:
    """角色库：当前用户可见的角色摘要列表（空目录返回空数组）。"""
    active_id = deps.active_character_id()
    unread = store.unread_map(int(user.id))
    out: list[dict[str, Any]] = []
    for cid in deps.visible_character_ids(user):
        try:
            card = deps.character_card(cid)
        except Exception:  # noqa: BLE001 —— 坏卡跳过，不崩列表
            continue
        out.append(
            _summary(card, cid, active_id, unread, request, user_id=int(user.id))
        )
    return out


@router.get("/characters/{cid}")
async def character_detail(
    cid: str,
    request: Request,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """角色资料：卡字段 + 该角色此刻摘要（now 可降级为 null）。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    try:
        card = _load_card(cid)
    except Exception:  # noqa: BLE001
        raise deps.app_error(ERR_CHARACTER, retryable=False) from None

    active_id = deps.active_character_id()
    unread = store.unread_map(int(user.id))
    summary = _summary(card, cid, active_id, unread, request, user_id=int(user.id))
    now = await _now_view(int(user.id), cid)
    return {**summary, "card": card, "now": now}


@router.post("/characters/{cid}/activate")
async def activate_character(
    cid: str,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """把该角色设为当前她（个人选择，同步扫码人绑定口径见上游）。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    if not is_builtin(cid):
        try:
            _load_card(cid)
        except Exception:  # noqa: BLE001
            raise deps.app_error(ERR_CHARACTER, retryable=False) from None

    await _persist_active_character(db, int(user.id), cid)
    return {"active_character_id": cid}


# ── 角色创建（P0-2/G 组：三种方式，App 不再只能消费 Web 建好的卡）──────────


def _owner_for(principal: User) -> str:
    return str(principal.id)


def _card_from_draft(draft: dict[str, Any], owner: str) -> dict[str, Any]:
    """CharacterDraft → 上游角色卡结构（三模式共用同一个出口）。"""
    from api.routers.character_routes import (
        _build_character_data,
        _validate_card_or_400,
    )

    name = str(draft.get("name") or "").strip()
    if not name:
        raise deps.app_error(ERR_INPUT, "先给她起个名字", retryable=False)
    speaking_style: dict[str, Any] = {}
    if str(draft.get("speaking_style") or "").strip():
        speaking_style["tone"] = str(draft["speaking_style"]).strip()
    examples = [str(x) for x in (draft.get("example_dialogues") or []) if str(x).strip()]
    if examples:
        speaking_style["examples"] = examples[:8]
    if draft.get("address_terms"):
        speaking_style["address_terms"] = list(draft["address_terms"])[:4]

    personality: dict[str, Any] = {}
    if str(draft.get("personality") or "").strip():
        personality["性格"] = str(draft["personality"]).strip()
    if str(draft.get("relationship") or "").strip():
        personality["关系"] = str(draft["relationship"]).strip()

    data = _build_character_data(
        name=name,
        description=str(draft.get("description") or ""),
        personality=personality,
        speaking_style=speaking_style,
        catchphrases=[str(x) for x in (draft.get("anchors") or [])][:6],
        core_anchors=[str(x) for x in (draft.get("anchors") or [])][:6],
        user_id=owner,
    )
    data["source"] = str(draft.get("source") or "ai-chat")
    if draft.get("avatar_url"):
        data["avatar_url"] = str(draft["avatar_url"])
    # 关系写进卡面，bootstrap 的 CharacterSummary 直接可用
    if str(draft.get("relationship") or "").strip():
        data["relationship"] = str(draft["relationship"]).strip()
    if str(draft.get("description") or "").strip():
        data["tagline"] = str(draft["description"]).strip()[:40]
    _validate_card_or_400(data)
    return data


def _save_new_character(data: dict[str, Any]) -> str:
    from api.routers.character_routes import _save_character, _schedule_character_crawl

    if not _save_character(data["id"], data):
        raise deps.app_error(ERR_INPUT, "这张卡没存下来，再试一次", retryable=True)
    with contextlib.suppress(Exception):
        _schedule_character_crawl(data["id"], data["name"], data)
    return str(data["id"])


_PREVIEW_PROMPT = (
    "你是一个角色设定师。根据用户的描述，为「唯一的你」这个产品写一份角色草稿。\n"
    "用户的描述可能很碎、带口语、前后补充，请综合理解，不要照抄原句。\n\n"
    "用户描述：{description}\n"
    "性格基调：{archetype}\n"
    "{history}"
    "只输出一个 JSON 对象，不要任何解释、不要代码块围栏。字段如下：\n"
    '{{"name":"2-4 个字的名字（中文名或常用英文名）",'
    '"relationship":"她跟用户的关系，6 字以内，如 女朋友/老同学/邻居",'
    '"description":"一句话说清她是谁、在做什么、什么状态，40-80 字",'
    '"personality":"她的性格，用逗号分开的短词加一句解释，80 字以内",'
    '"speaking_style":"她怎么说话：句子长短、爱不爱用语气词、会不会主动反问，60 字以内",'
    '"anchors":["3-6 个能当口头禅的短词，每个 4 字以内"],'
    '"example_dialogues":["3-6 句她真的会说的话，每句 6-24 字，不要标点，不要写动作"]}}\n\n'
    "硬要求：\n"
    "1. example_dialogues 必须是第一人称、口语、不带任何标点符号（逗号句号问号感叹号省略号一律不要），"
    "也不要写括号里的动作或神态；\n"
    "2. 不要出现「作为一个 AI」「模型」「提示词」「设定」这类词；\n"
    "3. 不要编造可核验的现实信息（真实公司、真实学校、真实地址、真实人名）；\n"
    "4. 所有字段都要有值，不要留空、不要写 null。"
)


def _history_block(history: list[dict[str, str]]) -> str:
    lines: list[str] = []
    for item in history[-8:]:
        role = str(item.get("role") or "user")
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"{'用户' if role == 'user' else '她'}：{text}")
    if not lines:
        return ""
    return "之前的对话（用户后来还在补充，注意最新一句的意图优先）：\n" + "\n".join(lines) + "\n\n"


def _draft_from_persona(data: dict[str, Any], fallback_desc: str) -> dict[str, Any]:
    """模型返回的 JSON → App 草稿（三模式共用的那一份出口结构）。"""

    def _text(key: str, limit: int, default: str = "") -> str:
        value = data.get(key)
        if isinstance(value, (dict, list)):
            value = "、".join(str(v) for v in (value.values() if isinstance(value, dict) else value))
        return str(value or default).strip()[:limit]

    def _list(key: str, limit: int, item_limit: int) -> list[str]:
        raw = data.get(key)
        if isinstance(raw, str):
            raw = [p for p in re.split(r"[，,、\n]", raw)]
        if not isinstance(raw, list):
            return []
        out: list[str] = []
        for item in raw:
            text = re.sub(r"[（(][^）)]*[）)]", "", str(item or "")).strip()
            text = style.de_punctuate(text)
            if text:
                out.append(text[:item_limit])
        return out[:limit]

    draft = {
        "name": _text("name", 40, "她"),
        "description": _text("description", 200, fallback_desc[:200]),
        "relationship": _text("relationship", 40),
        "personality": _text("personality", 2000),
        "speaking_style": _text("speaking_style", 1000),
        "anchors": _list("anchors", 6, 8),
        "example_dialogues": _list("example_dialogues", 6, 60),
        "source": "ai-chat",
        "avatar_url": "",
    }
    return draft


_PREVIEW_RETRY_HINT = (
    "\n\n上一次的输出不是合法的 JSON。这一次只输出一个 JSON 对象，"
    "不要代码块围栏、不要解释，所有字段都要有值（name 不能为空）。"
)


def _extract_persona(raw: str) -> dict[str, Any] | None:
    """从模型回复里取角色 JSON：容忍代码块围栏、前后解释文字、尾逗号。"""
    text = str(raw or "").strip()
    if not text:
        return None
    candidates: list[str] = []
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidates.append(fenced.group(1).strip())
    candidates.append(text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for cand in candidates:
        for variant in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            try:
                data = json.loads(variant)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


@router.post("/characters/preview")
async def preview_character(
    body: CharacterPreviewBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """AI 对话生成人设：真打模型，返回可编辑草稿（不落库）。

    这一步是「她是谁（描述生成）」与「聊天记录复刻 / 角色卡导入」真正的区别所在——
    三个入口的出口都是同一份 CharacterDraft，所以这里只负责把描述变成草稿。
    """
    llm = _user_llm(user)
    description = str(body.description or "").strip()
    if not description:
        raise deps.app_error(ERR_INPUT, "先说一句她是什么样的", retryable=False)

    base_prompt = _PREVIEW_PROMPT.format(
        description=description,
        archetype=str(body.archetype or "温柔"),
        history=_history_block(list(body.history or [])),
    )
    persona: dict[str, Any] | None = None
    for attempt in range(2):
        prompt = base_prompt if attempt == 0 else base_prompt + _PREVIEW_RETRY_HINT
        try:
            if hasattr(llm, "chat"):
                raw = await llm.chat(query=prompt, max_tokens=1500, temperature=0.7)
            else:  # 只有同步接口的实现
                raw = await asyncio.to_thread(
                    llm.chat_sync, query=prompt, max_tokens=1500, temperature=0.7
                )
        except Exception as exc:  # noqa: BLE001 —— 模型侧故障统一转成可重试
            raise deps.app_error(ERR_INTERNAL, "她想了想没说话，再试一次", retryable=True) from exc
        parsed = _extract_persona(str(raw or ""))
        if parsed is not None and str(parsed.get("name") or "").strip():
            persona = parsed
            break
    if persona is None:
        raise deps.app_error(ERR_INTERNAL, "这次没说清楚，再说一次", retryable=True)

    draft = _draft_from_persona(persona, description)
    return {
        "reply": f"我照你说的想了一下，她大概是「{draft['name']}」。哪里不对你再改。",
        "draft": draft,
    }


# ── 引路人对话访谈（对话式造人：多轮问出来 → 草稿进 PreviewCard）───────────


class InterviewTurnBody(BaseModel):
    role: str = Field(..., pattern="^(guide|user)$")
    text: str = Field("", max_length=2000)


class InterviewDraftBody(BaseModel):
    name: str | None = Field(None, max_length=40)
    relationship: str | None = Field(None, max_length=40)
    description: str | None = Field(None, max_length=2000)
    personality: str | None = Field(None, max_length=2000)
    speaking_style: str | None = Field(None, max_length=1000)
    catchphrases: list[str] | None = None
    boundaries: list[str] | None = None
    world: str | None = Field(None, max_length=2000)


class InterviewBody(BaseModel):
    character_id: str | None = Field(None, max_length=128)
    turns: list[InterviewTurnBody] = Field(default_factory=list)
    draft: InterviewDraftBody | None = None


class InterviewLLMOut(BaseModel):
    """模型回包结构（双重校验之模型侧；缺字段留空，禁止编造）。"""

    reply: str = ""
    name: str | None = None
    relationship: str | None = None
    description: str | None = None
    personality: str | None = None
    speaking_style: str | None = None
    catchphrases: list[str] | None = None
    boundaries: list[str] | None = None
    world: str | None = None


class InterviewDraftOut(BaseModel):
    name: str = ""
    relationship: str = ""
    description: str = ""
    personality: str = ""
    speaking_style: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    boundaries: list[str] = Field(default_factory=list)
    world: str = ""


class InterviewOut(BaseModel):
    reply: str
    draft: InterviewDraftOut
    ready: bool
    missing: list[str]
    summary: str | None = None


_INTERVIEW_TEXT_LIMITS = {
    "name": 40,
    "relationship": 40,
    "description": 2000,
    "personality": 2000,
    "speaking_style": 1000,
    "world": 2000,
}
_INTERVIEW_TEXT_FIELDS = tuple(_INTERVIEW_TEXT_LIMITS)
_INTERVIEW_LIST_FIELDS = ("catchphrases", "boundaries")
_INTERVIEW_LIST_LIMIT = 8

# 缺失项中文标签（核心四项：名字/关系/性格/说话方式或口头禅，其余为补充）。
_MISSING_LABELS: dict[str, str] = {
    "name": "名字",
    "relationship": "关系",
    "personality": "性格",
    "speaking_style": "说话方式或口头禅",
    "description": "背景",
    "boundaries": "边界",
    "world": "背景世界",
}

_INTERVIEW_TIMEOUT_SEC = 30.0

_INTERVIEW_PROMPT = (
    "你是「唯一的你」App 的引路人，负责跟用户聊天，一步步把用户心里想要的角色问出来。\n"
    "身份边界：你不是角色本人，不要替角色说话，不要以第一人称扮演角色，不要把自己当成她。\n"
    "问话规则：\n"
    "1. 每一轮只问一个当前最关键的缺失点，不要一次抛好几个问题；\n"
    "2. 用户这一轮说了很多信息，就直接抽取进对应字段，不要重复追问已经说过的内容；\n"
    "3. 用中文口语短句，像朋友聊天；\n"
    "4. 用户没说的字段留空字符串或空数组，绝对不要编造姓名、关系、经历等事实；\n"
    "5. 只输出一个 JSON 对象，不要代码块围栏、不要解释、不要计划、不要英文分析、不要 <think> 思考块。\n\n"
    "JSON 字段：\n"
    '{{"reply":"你这一轮对用户说的话（中文一句追问或总结）",'
    '"name":"角色名字",'
    '"relationship":"她跟用户的关系，如 女朋友/老同学/邻居",'
    '"description":"一句话说清她是谁、在做什么",'
    '"personality":"性格，短词加一句解释",'
    '"speaking_style":"她怎么说话：句长、语气词、会不会反问",'
    '"catchphrases":["口头禅短词"],'
    '"boundaries":["她不接受的话题/行为"],'
    '"world":"她所处的背景世界或生活场景"}}\n\n'
    "当前已收集的草稿（缺的字段下面会是空的）：\n{draft_block}\n"
    "对话记录：\n{turns_block}\n"
)

_INTERVIEW_RETRY_HINT = (
    "\n\n上一次的输出不是合法 JSON。这一次只输出一个 JSON 对象，"
    "不要代码块围栏、不要解释、不要思考块。"
)

_CJK_RE = re.compile(r"[一-鿿]")
_ENGLISH_WORD_RE = re.compile(r"[A-Za-z]{3,}")


def _empty_interview_draft() -> dict[str, Any]:
    return {
        "name": "",
        "relationship": "",
        "description": "",
        "personality": "",
        "speaking_style": "",
        "catchphrases": [],
        "boundaries": [],
        "world": "",
    }


def _draft_from_request(draft: InterviewDraftBody | None) -> dict[str, Any]:
    """前端传入草稿：保留有效字段，空值不编造。"""
    out = _empty_interview_draft()
    if draft is None:
        return out
    raw = draft.model_dump(exclude_none=True)
    for key, value in raw.items():
        if key in _INTERVIEW_TEXT_FIELDS:
            if value and str(value).strip():
                out[key] = str(value).strip()[: _INTERVIEW_TEXT_LIMITS[key]]
        elif key in _INTERVIEW_LIST_FIELDS:
            items = [str(x).strip() for x in (value or []) if str(x).strip()]
            out[key] = items[:_INTERVIEW_LIST_LIMIT]
    return out


def _merge_interview_draft(base: dict[str, Any], llm: dict[str, Any]) -> dict[str, Any]:
    """把本轮模型抽取结果并入草稿：已有有效字段保留，用户新说的内容覆盖；列表去重合并。"""
    out = dict(base)
    for key in _INTERVIEW_TEXT_FIELDS:
        value = llm.get(key)
        if value is not None and str(value).strip():
            out[key] = str(value).strip()[: _INTERVIEW_TEXT_LIMITS[key]]
    for key in _INTERVIEW_LIST_FIELDS:
        items = list(out[key])
        raw = llm.get(key)
        if isinstance(raw, str):
            raw = [part for part in re.split(r"[，,、\n]", raw)]
        if isinstance(raw, list):
            for item in raw:
                text = str(item).strip()
                if text and text not in items:
                    items.append(text)
        out[key] = items[:_INTERVIEW_LIST_LIMIT]
    return out


def _interview_missing(draft: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not draft["name"]:
        missing.append(_MISSING_LABELS["name"])
    if not draft["relationship"]:
        missing.append(_MISSING_LABELS["relationship"])
    if not draft["personality"]:
        missing.append(_MISSING_LABELS["personality"])
    # 说话方式与口头禅满足其一即不算缺失（与 ready 判定同口径）。
    if not draft["speaking_style"] and not draft["catchphrases"]:
        missing.append(_MISSING_LABELS["speaking_style"])
    if not draft["description"]:
        missing.append(_MISSING_LABELS["description"])
    if not draft["boundaries"]:
        missing.append(_MISSING_LABELS["boundaries"])
    if not draft["world"]:
        missing.append(_MISSING_LABELS["world"])
    return missing


def _interview_ready(draft: dict[str, Any]) -> bool:
    """核心三项齐全，且说话方式或口头禅至少一项非空。"""
    core_ok = bool(draft["name"] and draft["relationship"] and draft["personality"])
    style_ok = bool(draft["speaking_style"]) or bool(draft["catchphrases"])
    return core_ok and style_ok


def _interview_summary(draft: dict[str, Any]) -> str:
    """基于已有字段复述，不补写用户没说过的事实。"""
    parts: list[str] = []
    if draft["name"]:
        parts.append(f"她叫{draft['name']}")
    if draft["relationship"]:
        parts.append(f"是你的{draft['relationship']}")
    if draft["personality"]:
        parts.append(draft["personality"])
    if draft["speaking_style"]:
        parts.append(f"说话{draft['speaking_style']}")
    if draft["description"]:
        parts.append(draft["description"])
    if draft["world"]:
        parts.append(draft["world"])
    if draft["catchphrases"]:
        parts.append("口头禅：" + "、".join(draft["catchphrases"][:4]))
    return "，".join(parts)


def _interview_draft_block(draft: dict[str, Any]) -> str:
    return "\n".join(
        f"{label}：{draft[key] or '（还没说）'}"
        for key, label in _MISSING_LABELS.items()
    )


def _interview_turns_block(turns: list[InterviewTurnBody]) -> str:
    lines: list[str] = []
    for turn in turns[-20:]:
        who = "引路人" if turn.role == "guide" else "用户"
        text = turn.text.strip()
        if text:
            lines.append(f"{who}：{text}")
    return "\n".join(lines) or "（还没有对话）"


def _sanitize_interview_reply(raw: str) -> str:
    """剥离思考块与纯英文推理残留；保留中文自然追问（句中英文名随句保留）。"""
    text = clean_reasoning(str(raw or ""))
    lines: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # 整行没有汉字且含英文词，视为模型推理残留（用户输入里的英文名通常跟中文同句）。
        if not _CJK_RE.search(line) and _ENGLISH_WORD_RE.search(line):
            continue
        lines.append(line)
    out = " ".join(lines).strip()
    out = re.sub(r"\s{2,}", " ", out)
    return out or "再跟我说说她吧"


def _user_llm(user: User) -> Any:
    """按当前账号 BYOK 配置解析 LLM；未配置时回落平台默认。"""
    from llm_provider import select_request_llm

    return select_request_llm(
        deps.llm_of(deps.orchestrator()),
        int(user.id),
        getattr(user, "llm_config", None),
    )


async def _interview_chat(llm: Any, prompt: str) -> str:
    if hasattr(llm, "chat"):
        raw = await llm.chat(
            query=prompt,
            max_tokens=1200,
            temperature=0.7,
            timeout=_INTERVIEW_TIMEOUT_SEC,
        )
    else:
        raw = await asyncio.to_thread(
            llm.chat_sync,
            query=prompt,
            max_tokens=1200,
            temperature=0.7,
            timeout=_INTERVIEW_TIMEOUT_SEC,
        )
    return str(raw or "")


@router.post("/characters/interview")
async def character_interview(
    body: InterviewBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """引路人对话访谈：真打模型抽取角色设定，返回可编辑草稿；不落库。"""
    user_turns = [t for t in body.turns if t.role == "user" and t.text.strip()]
    if not body.turns or not user_turns:
        raise deps.app_error(
            ERR_INPUT, "先跟我说一句她是什么样的", retryable=False, status_code=400
        )

    base = _draft_from_request(body.draft)
    llm = _user_llm(user)
    prompt = _INTERVIEW_PROMPT.format(
        draft_block=_interview_draft_block(base),
        turns_block=_interview_turns_block(body.turns),
    )

    parsed: InterviewLLMOut | None = None
    for attempt in range(2):
        try:
            raw = await _interview_chat(
                llm, prompt if attempt == 0 else prompt + _INTERVIEW_RETRY_HINT
            )
        except Exception as exc:  # noqa: BLE001 —— 模型侧故障统一转可重试，不吐堆栈
            raise deps.app_error(
                ERR_INTERNAL, "她想了想没说话，再试一次", retryable=True
            ) from exc
        data = _extract_persona(raw)
        if data is None:
            continue
        try:
            parsed = InterviewLLMOut.model_validate(data)
        except ValidationError:
            continue
        break

    if parsed is None:
        raise deps.app_error(
            ERR_INTERNAL, "这次没聊清楚，再说一次", retryable=True
        )

    merged = _merge_interview_draft(base, parsed.model_dump(exclude_none=True))
    missing = _interview_missing(merged)
    ready = _interview_ready(merged)

    if ready:
        summary = _interview_summary(merged)
        reply = _sanitize_interview_reply(parsed.reply) or summary
    else:
        summary = None
        reply = _sanitize_interview_reply(parsed.reply)

    return InterviewOut(
        reply=reply,
        draft=InterviewDraftOut(**merged),
        ready=ready,
        missing=missing,
        summary=summary,
    ).model_dump()


@router.post("/characters")
async def create_character(
    request: Request,
    body: CharacterDraftBody,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """按草稿建角色（AI 对话 / 克隆 / 导入三种来源共用）。"""
    data = _card_from_draft(body.model_dump(), _owner_for(user))
    cid = _save_new_character(data)
    # 建完即激活：用户下一步就要跟她聊
    await _persist_active_character(db, int(user.id), cid)
    active_id = cid
    summary = _summary(
        data, cid, active_id, store.unread_map(int(user.id)), request,
        user_id=int(user.id),
    )
    return {**summary, "created": True}


@router.post("/characters/import")
async def import_character(
    request: Request,
    payload: dict[str, Any],
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """导入角色卡（chara_card_v2 或扁平结构），不必先转成 App 草稿。"""
    raw = payload.get("card") if isinstance(payload.get("card"), dict) else payload
    data_block = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    source = {**data_block, **raw}

    def _pick(key: str) -> str:
        return str(source.get(key) or "").strip()

    name = _pick("name")
    if not name:
        raise deps.app_error(ERR_INPUT, "这张卡没有名字", retryable=False)
    draft = {
        "name": name[:40],
        "description": _pick("description")[:2000],
        "relationship": _pick("relationship")[:40],
        "personality": _pick("personality")[:2000],
        "speaking_style": _pick("system_prompt")[:1000],
        "anchors": [str(x) for x in (source.get("core_anchors") or [])][:6],
        "example_dialogues": [str(x) for x in (source.get("mes_example") or "").split("<START>") if str(x).strip()][:8],
        "source": "file-import",
        "avatar_url": _pick("avatar_url"),
    }
    data = _card_from_draft(draft, _owner_for(user))
    cid = _save_new_character(data)
    await _persist_active_character(db, int(user.id), cid)
    return {
        **_summary(
            data, cid, cid, store.unread_map(int(user.id)), request,
            user_id=int(user.id),
        ),
        "created": True,
    }


# ── 聊天记录复刻（G04/G08：上传 JSON → 提炼 → 预览）──────────────────

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u2190-\u21FF\u2B00-\u2BFF]"
)


def _distill(messages: list[str]) -> dict[str, Any]:
    """从一堆「她说过的话」里提炼说话风格（纯启发式，不依赖模型）。"""
    lines = [m.strip() for m in messages if str(m or "").strip()]
    if not lines:
        return {}
    lens = [len(ln) for ln in lines]
    punct_chars = sum(1 for ln in lines for ch in ln if ch in style.PUNCT)
    emoji_hits = sum(1 for ln in lines if _EMOJI_RE.search(ln))
    tails = Counter()
    for line in lines:
        for word in ("啦", "呢", "吧", "啊", "嘛", "哦", "呀", "嗯", "哈"):
            if line.endswith(word):
                tails[word] += 1
    phrases = Counter()
    for line in lines:
        for n in (2, 3):
            for i in range(0, max(0, len(line) - n + 1)):
                gram = line[i : i + n]
                if all("\u4e00" <= ch <= "\u9fff" for ch in gram):
                    phrases[gram] += 1
    return {
        "message_count": len(lines),
        "avg_chars": round(sum(lens) / len(lens), 1),
        "max_chars": max(lens),
        "punctuation_rate": round(punct_chars / max(1, sum(lens)), 3),
        "emoji_rate": round(emoji_hits / len(lines), 3),
        "particles": [w for w, _ in tails.most_common(5)],
        "catchphrases": [w for w, c in phrases.most_common(8) if c >= max(2, len(lines) // 8)],
        "samples": lines[:10],
    }


@router.post("/clone/upload")
async def clone_upload(
    payload: dict[str, Any],
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """解析导出的聊天记录（JSON，兼容微信导出结构），返回**可编辑的草稿**，此时不落库。

    支持三种输入：`{"messages": [...]}`、`[...]`、以及带 `sender/text` 的消息对象；
    只取「对方」说的话（`is_self`/`from_me` 为真则跳过），否则提炼不到她的语气。
    """
    raw = payload.get("messages") if isinstance(payload.get("messages"), list) else payload
    if isinstance(raw, dict):
        raw = raw.get("items") or raw.get("data") or []
    if not isinstance(raw, list):
        raise deps.app_error(ERR_INPUT, "这个文件读不出来", retryable=False)

    said: list[str] = []
    for item in raw:
        if isinstance(item, str):
            said.append(item)
            continue
        if not isinstance(item, dict):
            continue
        if item.get("is_self") or item.get("from_me") or item.get("isSend"):
            continue
        text = item.get("text") or item.get("content") or item.get("msg") or ""
        if isinstance(text, dict):
            text = text.get("text") or ""
        if str(text).strip():
            said.append(str(text))
    if not said:
        raise deps.app_error(
            ERR_INPUT, "没找到她说过的话", retryable=False
        )
    profile = _distill(said)
    name = str(payload.get("name") or "").strip() or "她"
    draft = {
        "name": name[:40],
        "description": f"从 {profile['message_count']} 条聊天记录里复刻的语气",
        "relationship": "",
        "personality": "",
        "speaking_style": (
            f"平均每句 {profile['avg_chars']} 字，标点率 {profile['punctuation_rate']}，"
            f"常用语气词 {'、'.join(profile['particles']) or '无'}"
        ),
        "anchors": profile["catchphrases"][:6],
        "example_dialogues": profile["samples"][:8],
        "source": "wechat-clone",
        "avatar_url": "",
    }
    style_payload = {
        "max_chars": max(12, min(60, int(profile["avg_chars"] * 1.6) or 30)),
        "max_bubbles": 2,
        "punctuation_rate": 0.0,
        "emoji_rate": min(0.5, profile["emoji_rate"]),
        "particles": profile["particles"],
        "address_terms": [],
        "reply_delay": style.DEFAULT_STYLE["reply_delay"],
    }
    return {"draft": draft, "style": style_payload, "distill": profile, "saved": False}


# ── 角色级风格配置（H01/H08）──────────────────────────


@router.get("/characters/{cid}/style")
async def get_character_style(
    cid: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """角色级风格配置（未配置时返回默认值，前端不用判空）。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    override = threads.get_style(int(user.id), cid) or {}
    return {"character_id": cid, "style": style.style_of(override), "customized": bool(override)}


@router.put("/characters/{cid}/style")
async def put_character_style(
    cid: str,
    body: StyleProfileBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """改角色风格（句长/条数/标点/表情/口头禅/称呼/节奏）。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    current = dict(threads.get_style(int(user.id), cid) or {})
    current.update(patch)
    threads.put_style(int(user.id), cid, current)
    return {"character_id": cid, "style": style.style_of(current), "customized": True}


@router.delete("/characters/{cid}")
async def delete_character(
    cid: str,
    user: User = Depends(deps.require_consent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """删除自建角色：清角色卡文件 + 解绑线程/消息元数据 + 兜底换回默认她。

    内置角色不可删（那是对产品底座的破坏）；别人建的角色一律 404 语义。
    """
    if is_builtin(cid):
        raise deps.app_error(ERR_INPUT, "内置角色不能删除", retryable=False)
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    try:
        card = _load_card(cid)
    except Exception:  # noqa: BLE001
        raise deps.app_error(ERR_CHARACTER, retryable=False) from None

    owner = str(card.get("owner") or card.get("user_id") or "").strip()
    if owner and owner != _owner_for(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)

    from api.routers.character_routes import _delete_character_file

    if not await asyncio.to_thread(_delete_character_file, cid):
        raise deps.app_error(ERR_CHARACTER, "删除没成功，稍后再试", retryable=True)

    receipt = threads.purge(int(user.id), "direct", cid)
    # 评论线程清理失败不影响删除结果
    with contextlib.suppress(Exception):
        threads.purge(int(user.id), "moment", cid)

    # 被删的若是当前她，兜底切回默认角色，避免下次启动指到一个不存在的卡。
    active_switched = False
    if deps.active_character_id() == cid:
        await _persist_active_character(db, int(user.id), "default")
        await db.commit()
        active_switched = True

    return {
        "deleted": cid,
        "receipt": receipt,
        "active_character_id": "default" if active_switched else deps.active_character_id(),
    }


# ── 1.8.0：创建后人设编辑（P0-3：基础 / 人设 / 人设卡）──────────────────


def _writable_card(cid: str, user: User) -> dict[str, Any]:
    """写路径校验：内置角色拒改；他人角色按 404 语义拒绝，不暴露存在性。"""
    if is_builtin(cid):
        raise deps.app_error(ERR_INPUT, "内置角色不能编辑", retryable=False)
    card = _load_card(cid)
    owner = str(card.get("owner") or card.get("user_id") or "").strip()
    if owner and owner != _owner_for(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return card


def _persona_view(card: dict[str, Any]) -> dict[str, Any]:
    """角色卡 → App 人设投影（字段全部来自真实卡结构，不发明键）。"""
    mes_example = str(card.get("mes_example") or "")
    examples = [x.strip() for x in re.split(r"<START>", mes_example) if x.strip()]
    return {
        "name": str(card.get("name") or ""),
        "description": str(card.get("description") or ""),
        "personality": card.get("personality") or {},
        "system_prompt": str(card.get("system_prompt") or ""),
        "anchors": [str(a) for a in (card.get("core_anchors") or [])],
        "example_dialogs": examples,
        "speaking_style": card.get("speaking_style") or {},
    }


def _persist_card(cid: str, data: dict[str, Any]) -> None:
    """写盘并失效 persona 缓存 / 知识索引（与上游 update_character_persona 同口径）。"""
    from api.routers.character_routes import _invalidate_knowledge_index, _save_character

    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    data["version"] = int(data.get("version", 1)) + 1
    if not _save_character(cid, data):
        raise deps.app_error(ERR_INTERNAL, "人设没存下来，再试一次", retryable=True)
    with contextlib.suppress(Exception):
        from api.deps import deps as core_deps

        if core_deps.orch and hasattr(core_deps.orch, "invalidate_character_persona_cache"):
            core_deps.orch.invalidate_character_persona_cache(cid)
    _invalidate_knowledge_index(cid)


class PersonaEditBody(BaseModel):
    description: str | None = Field(None, max_length=2000)
    personality: dict[str, Any] | None = None
    system_prompt: str | None = Field(None, max_length=4000)
    anchors: list[str] | None = None
    example_dialogs: list[str] | None = None
    speaking_style: dict[str, Any] | None = None


@router.get("/characters/{cid}/persona")
async def get_persona(cid: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """读取人设：描述 / 性格 / 系统提示 / 锚点 / 示例对话 / 说话方式。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    return _persona_view(_load_card(cid))


@router.put("/characters/{cid}/persona")
async def put_persona(
    cid: str,
    body: PersonaEditBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """写入人设并回读一致；未传字段保留原值。"""
    card = _writable_card(cid, user)
    data = dict(card)
    if body.description is not None:
        data["description"] = str(body.description).strip()[:2000]
    if body.personality is not None:
        merged = dict(data.get("personality") or {})
        merged.update({k: v for k, v in body.personality.items() if v is not None})
        data["personality"] = merged
    if body.system_prompt is not None:
        data["system_prompt"] = str(body.system_prompt).strip()[:4000]
    if body.anchors is not None:
        data["core_anchors"] = [str(a).strip() for a in body.anchors if str(a).strip()][:8]
    if body.example_dialogs is not None:
        examples = [str(x).strip() for x in body.example_dialogs if str(x).strip()]
        data["mes_example"] = "<START>".join(examples)
    if body.speaking_style is not None:
        merged = dict(data.get("speaking_style") or {})
        merged.update({k: v for k, v in body.speaking_style.items() if v is not None})
        data["speaking_style"] = merged
    _persist_card(cid, data)
    return _persona_view(_load_card(cid))


def _persona_personality_text(value: Any) -> str:
    """App 角色卡 personality 可为 dict / list / str；CharaCardV2.personality 为 str，按 App 同口径折叠。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return "、".join(str(x).strip() for x in value if str(x).strip())
    if isinstance(value, dict):
        if not value:
            return ""
        if "性格" in value:
            return str(value.get("性格") or "").strip()
        parts: list[str] = []
        for k, v in value.items():
            parts.append(str(k) if isinstance(v, (int, float)) else f"{k}: {v}")
        return "、".join(parts)
    return str(value)


def _app_card_to_persona_card(card: dict[str, Any], cid: str) -> Any:
    """App 真源角色卡（config/characters 文件 / 内置默认卡）→ CharaCardV2（persona-card 读写同一真源）。"""
    from shisi.character.models import CharaCardV2

    return CharaCardV2.model_validate(
        {
            "data": {
                "name": str(card.get("name") or "").strip() or cid,
                "description": str(card.get("description") or ""),
                "personality": _persona_personality_text(card.get("personality")),
                "scenario": str(card.get("scenario") or ""),
                "first_mes": str(card.get("first_mes") or ""),
                "mes_example": str(card.get("mes_example") or ""),
                "creator_notes": str(card.get("creator_notes") or ""),
                "tags": [str(t) for t in (card.get("tags") or [])],
            }
        }
    )


@router.get("/characters/{cid}/persona-card")
async def get_persona_card(cid: str, user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """App 角色卡投影为人设卡（CharaCardV2 扁平回包）；真源与 /characters/{cid} 同为 _load_card。"""
    if not _is_visible(cid, user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    from api.routers import persona_card_routes as _pcr

    raw = _load_card(cid)
    return _pcr._chara_card_to_persona_data(_app_card_to_persona_card(raw, cid))


class PersonaCardBody(BaseModel):
    card: dict[str, Any]


@router.put("/characters/{cid}/persona-card")
async def put_persona_card(
    cid: str,
    body: PersonaCardBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """人设卡写回 App 真源角色卡文件（CharaCardV2 校验 + 安全校验，与 /persona 同出口）。"""
    raw = _writable_card(cid, user)
    from shisi.character.models import CharaCardV2

    try:
        card = CharaCardV2.model_validate(body.card)
    except ValidationError:
        raise deps.app_error(ERR_INPUT, "角色卡数据无效", retryable=False) from None
    from shisi.character.validator import validate_card

    errors = validate_card(card)
    if errors:
        raise deps.app_error(
            ERR_INPUT, "角色卡未通过安全校验: " + "；".join(errors), retryable=False
        )

    data = dict(raw)
    data.update(
        {
            "name": card.data.name,
            "description": card.data.description,
            "scenario": card.data.scenario,
            "first_mes": card.data.first_mes,
            "mes_example": card.data.mes_example,
            "creator_notes": card.data.creator_notes,
            "tags": card.data.tags,
        }
    )
    # 性格未改（折叠文本相同）时保留原 dict 权重，避免只改别的字段把性格字典冲成字符串。
    if card.data.personality != _persona_personality_text(raw.get("personality")):
        data["personality"] = card.data.personality
    _persist_card(cid, data)
    return {"status": "updated", "character_id": cid}


class ProfilePatchBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=40)
    relationship: str | None = Field(None, max_length=40)
    description: str | None = Field(None, max_length=2000)
    personality: dict[str, Any] | None = None
    relation_tags: list[str] | None = None


@router.patch("/characters/{cid}/profile")
async def patch_profile(
    cid: str,
    body: ProfilePatchBody,
    request: Request,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """基础字段局部更新：名字 / 关系 / 描述 / 性格 / 关系标签；返回最新角色。"""
    card = _writable_card(cid, user)
    data = dict(card)
    if body.name is not None:
        from utils.character_helpers import sanitize_character_name

        data["name"] = sanitize_character_name(body.name)
    if body.relationship is not None:
        data["relationship"] = str(body.relationship).strip()[:40]
    if body.description is not None:
        data["description"] = str(body.description).strip()[:2000]
    if body.personality is not None:
        merged = dict(data.get("personality") or {})
        merged.update({k: v for k, v in body.personality.items() if v is not None})
        data["personality"] = merged
    if body.relation_tags is not None:
        data["tags"] = [str(t).strip() for t in body.relation_tags if str(t).strip()][:8]
    _persist_card(cid, data)
    refreshed = _load_card(cid)
    summary = _summary(
        refreshed, cid, deps.active_character_id(), store.unread_map(int(user.id)), request,
        user_id=int(user.id),
    )
    return {**summary, "card": refreshed}


# 1.8.0 角色资产域（导出 / 预设 / 克隆 / 训练）挂在本域路由器下，前缀统一由 router.py 加。
from api.app_v1 import routes_assets_v18  # noqa: E402

router.include_router(routes_assets_v18.router)
