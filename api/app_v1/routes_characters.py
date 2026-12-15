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
from typing import Any

from fastapi import APIRouter, Depends, Request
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

router = APIRouter(tags=["app-v1"])


def _summary(
    card: dict[str, Any],
    character_id: str,
    active_id: str,
    unread: dict[str, int],
    request: Request,
) -> dict[str, Any]:
    """角色库条目（CharacterSummary，DTO §2.2）。"""
    name = str(card.get("name") or character_id)
    avatar = str(card.get("avatar_url") or card.get("avatar") or "")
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
        out.append(_summary(card, cid, active_id, unread, request))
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
    summary = _summary(card, cid, active_id, unread, request)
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
    llm = deps.llm_of(deps.orchestrator())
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
    summary = _summary(data, cid, active_id, store.unread_map(int(user.id)), request)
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
    return {**_summary(data, cid, cid, store.unread_map(int(user.id)), request), "created": True}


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
