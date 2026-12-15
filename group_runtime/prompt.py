"""群聊每角色独立 prompt 拼装所需的取数与文本块。

契约 04 §3：每个角色只拿到自己的人格、自己的私有记忆、群共享 transcript、
对每个成员的有向关系、世界状态、以及「我为什么现在说」。
不注入导演指令 / 配额 / 发言人指派 / 他人私聊记忆。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from group_runtime.models import GroupEvent, Participant

logger = logging.getLogger("group_runtime.prompt")

_CHAR_PUNCT = re.compile(r"[\s，,。！!？?、：:；;～~·…—\-「」『』“”\"'【】（）()\[\]]")


def _characters_dir() -> Path:
    try:
        from utils.character_resolver import characters_dir

        return characters_dir()
    except Exception:  # noqa: BLE001
        return Path("config") / "characters"


def load_card(character_id: str) -> dict[str, Any]:
    """读角色卡；缺卡 / 坏卡返回空 dict（compose 走最小人格兜底）。"""
    cid = str(character_id or "").strip()
    if not cid:
        return {}
    path = _characters_dir() / f"{cid}.json"
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        # 内置「十四」没有独立角色卡，人格真源在 config/persona.yaml。
        # 群聊必须读到同一份人格，否则她会退化成只会说“在呢”的通用助手。
        if cid == "default":
            return _builtin_persona_card()
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.debug("角色卡读取失败 %s: %s", cid, exc)
        return {}


def _builtin_persona_card() -> dict[str, Any]:
    path = _characters_dir().parent / "persona.yaml"
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("persona.yaml 读取失败: %s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        "name": data.get("name") or "十四",
        "description": data.get("description") or "",
        "creator_notes": data.get("creator_notes") or "",
        "core_anchors": data.get("core_anchors") or [],
    }


def display_name(character_id: str, card: dict[str, Any] | None = None) -> str:
    card = card or load_card(character_id)
    name = str(card.get("name") or "").strip()
    if name:
        return name
    try:
        from utils.character_resolver import display_name as _resolver_name

        return _resolver_name(character_id) or character_id
    except Exception:  # noqa: BLE001
        return character_id


def _card_text(card: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in (
        "identity",
        "description",
        "personality",
        "background",
        "creator_notes",
        "first_mes",
        "mes_example",
        "性格",
        "背景",
        "身份",
        "特点",
    ):
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
        elif isinstance(val, list):
            items = [str(item).strip() for item in val if str(item).strip()]
            if items:
                parts.append("\n".join(items))
    return "\n".join(parts)


def personality_block(character_id: str, card: dict[str, Any] | None = None) -> str:
    """她自己的人格段；缺卡用最小人格兜底。"""
    card = card if card is not None else load_card(character_id)
    name = display_name(character_id, card)
    text = _card_text(card)
    if not text:
        return (
            f"你叫{name}。在这个群里，你自然地说话、自然地接话，"
            "语气像你平时跟熟人相处那样，不端着、不套模板。"
        )
    lines = [f"# 你是谁（{name}）"]
    for line in text.splitlines():
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines)


def relation_block(participant: Participant, members: list[str], name_map: dict[str, str]) -> str:
    """她对群里其他成员的有向看法（单向边，不读对方视角）。"""
    lines = ["# 你在这个群里"]
    for other in members:
        if other == participant.character_id:
            continue
        edge = participant.relations.get(other) or {}
        label = name_map.get(other, other)
        if isinstance(edge, dict):
            close = float(edge.get("close", 0) or 0)
            tension = float(edge.get("tension", 0) or 0)
            shared = int(edge.get("shared", 0) or 0)
            bits: list[str] = []
            if close:
                bits.append(f"亲近 {close:+.0f}")
            if tension:
                bits.append(f"张力 {tension:+.0f}")
            if shared:
                bits.append(f"共同经历 {shared} 次")
            view = "、".join(bits) if bits else "还不太熟"
        else:
            view = str(edge)
        lines.append(f"- {label}：{view}")
    return "\n".join(lines)


def transcript_block(
    events: list[GroupEvent],
    name_map: dict[str, str] | None = None,
    limit: int = 12,
) -> str:
    """群共享 transcript 最近 N 条（含谁说了什么、谁没说话）。"""
    recent = events[-limit:]
    if not recent:
        return "# 群里还没有对话"
    lines = ["# 群里最近聊了什么"]
    for evt in recent:
        who = _speaker_label(evt, name_map or {})
        mention = ("（@" + "、".join(evt.mentions) + "）") if evt.mentions else ""
        lines.append(f"- {who}：{evt.text}{mention}")
    return "\n".join(lines)


def _speaker_label(evt: GroupEvent, name_map: dict[str, str]) -> str:
    if evt.sender_id.startswith("character:"):
        return name_map.get(evt.character_id, evt.character_id)
    if evt.sender_id == "system":
        return "系统"
    return "我（用户）"


def world_block(user_id: int, character_id: str) -> str:
    """此刻世界状态；模块不可用或读取失败时跳过。"""
    try:
        from world import service as ws

        return str(ws.prompt_block(user_id, character_id) or "").strip()
    except ImportError:
        return ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("world prompt_block 不可用: %s", exc)
        return ""


def memory_block(
    user_id: int,
    character_id: str,
    query: str,
    room_id: str,
    max_chars: int = 600,
) -> str:
    """她自己的私有记忆（含群共享记忆）；bridge 不可用时跳过。"""
    try:
        from memory_bridge import context_block  # type: ignore

        return str(
            context_block(
                user_id,
                character_id,
                query,
                group_id=room_id,
                max_chars=max_chars,
            )
            or ""
        ).strip()
    except ImportError:
        return ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("memory context_block 不可用: %s", exc)
        return ""


def card_text(character_id: str, card: dict[str, Any] | None = None) -> str:
    """供 relevance 计算用的人格/记忆文本。"""
    card = card if card is not None else load_card(character_id)
    return _card_text(card)


def char_overlap(a: str, b: str) -> float:
    """简单字符三元组重合度，0..1（relevance 用，纯本地启发）。"""
    def grams(text: str) -> set[str]:
        cleaned = _CHAR_PUNCT.sub("", text or "")
        return {cleaned[i : i + 3] for i in range(max(0, len(cleaned) - 2))}

    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)
