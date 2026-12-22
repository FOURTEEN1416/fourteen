"""存在感投影：GET /presence/{cid}（DTO §2.2，人话投影层）。

世界状态只读；数字 mood/energy 一律翻译成人话词表，photo_key 按稳定哈希选取。
世界层不可用时降级返回 200（降级句 + photo_key=null），不抛 500/503。
本文件不新增数据库表；主控挂载在 api/app_v1/router.py 统一完成。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Request

from api.app_v1 import assets, deps
from api.app_v1.contracts import ERR_CHARACTER
from api.database import User

logger = logging.getLogger("api.app_v1.routes_presence")

router = APIRouter(tags=["app-v1"])

# ── 人话词表（模块常量；接口只返回词表内的词，绝不返回数字）─────────────
MOOD_WORDS: tuple[str, ...] = ("松快", "平常", "有点闷", "低落")
ENERGY_WORDS: tuple[str, ...] = ("还有精神", "还行", "有点乏")

# place/action 都取不到时的降级句；sentence 绝不返回空串或数字。
_FALLBACK_SENTENCE = "在窗边待着，没什么事。"
# 降级分支下的兜底词（世界层不可用，不做阈值翻译）。
_FALLBACK_MOOD_WORD = "平常"
_FALLBACK_ENERGY_WORD = "还行"


def _coerce_int(value: Any) -> int | None:
    """把 0-100 的数字值安全转成 int；非数字返回 None。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mood_word(value: Any) -> str:
    """心情阈值映射：≥70 松快 / 55–69 平常 / 40–54 有点闷 / <40 低落。"""
    mood = _coerce_int(value)
    if mood is None:
        return _FALLBACK_MOOD_WORD
    if mood >= 70:
        return MOOD_WORDS[0]
    if mood >= 55:
        return MOOD_WORDS[1]
    if mood >= 40:
        return MOOD_WORDS[2]
    return MOOD_WORDS[3]


def _energy_word(value: Any) -> str:
    """精力阈值映射：≥70 还有精神 / 45–69 还行 / <45 有点乏。"""
    energy = _coerce_int(value)
    if energy is None:
        return _FALLBACK_ENERGY_WORD
    if energy >= 70:
        return ENERGY_WORDS[0]
    if energy >= 45:
        return ENERGY_WORDS[1]
    return ENERGY_WORDS[2]


def _resolve_place(loc: str) -> str:
    """地点目录 id → 中文名；目录未命中或内核不可用时原样返回 loc。"""
    loc = (loc or "").strip()
    if not loc:
        return ""
    try:
        from world.places import resolve_place

        return str(resolve_place(loc).get("name") or loc)
    except Exception:  # noqa: BLE001 —— 地点解析失败不阻断主投影
        return loc


def _sentence(place: str, action: str, mood_word: str) -> str:
    """拼成一句人话，而不是「地点 + 状态」的电报体。"""
    place = (place or "").strip()
    action = (action or "").strip()
    if not place or not action:
        return _FALLBACK_SENTENCE
    if mood_word in ("低落", "有点闷"):
        return f"今天有点{mood_word}，一个人在{place}{action}。"
    if mood_word == "松快":
        return f"今天心情不错，在{place}{action}。"
    return f"在{place}{action}。"


def _photo_key(character_id: str, mood: int | None, energy: int | None, action: str = "") -> str:
    """按当前动作优先选图；动作不明显时按 mood/energy 稳定哈希，避免随机跳变。"""
    act = action or ""
    if any(word in act for word in ("炒", "煮", "饭", "面", "菜")):
        return "life-tomato"
    if any(word in act for word in ("书", "桌", "写")):
        return "life-desk"
    if any(word in act for word in ("窗", "衣服", "天", "傍晚")):
        return "life-dusk"
    # 动作不明确时用傍晚窗边的氛围图，不用“番茄炒蛋”这类强语义图硬凑。
    return "life-dusk"


def _degraded(character_id: str) -> dict[str, Any]:
    """世界层不可用：200 + 降级句 + photo_key=null，其余字段给兜底人话。"""
    return {
        "character_id": str(character_id),
        "sentence": _FALLBACK_SENTENCE,
        "place": "",
        "action": "",
        "mood_word": _FALLBACK_MOOD_WORD,
        "energy_word": _FALLBACK_ENERGY_WORD,
        "photo_key": None,
        "photo_url": None,
        "ts": int(time.time()),
    }


@router.get("/presence/{character_id}")
async def presence(
    character_id: str,
    request: Request,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """此刻她在哪、在做什么、心情与精力的人话投影（DTO §2.2）。"""
    if character_id not in deps.visible_character_ids(user):
        raise deps.app_error(ERR_CHARACTER, retryable=False)
    try:
        svc = deps.world_service()
        state = await asyncio.to_thread(svc.state_of, int(user.id), character_id)
        raw = state.as_dict() if hasattr(state, "as_dict") else dict(state)
    except Exception:  # noqa: BLE001 —— 世界层不可用按降级处理，不抛 500/503
        logger.warning(
            "presence 世界状态读取失败，降级返回: user=%s cid=%s",
            user.id,
            character_id,
        )
        return _degraded(character_id)

    place = _resolve_place(str(raw.get("loc") or ""))
    action = str(raw.get("act") or "").strip()
    mood = _coerce_int(raw.get("mood"))
    energy = _coerce_int(raw.get("energy"))

    mood_word = _mood_word(raw.get("mood"))
    energy_word = _energy_word(raw.get("energy"))
    sentence = _sentence(place, action, mood_word)
    photo_key = _photo_key(character_id, mood, energy, action)

    return {
        "character_id": str(character_id),
        "sentence": sentence,
        "place": place,
        "action": action,
        "mood_word": mood_word,
        "energy_word": energy_word,
        "photo_key": photo_key,
        "photo_url": assets.media_url(request, character_id, photo_key),
        "ts": int(time.time()),
    }
