"""每个角色自己的 impulse 计算与发言决定（唯一实现，契约 04 §2）。

没有中心选人：这里只回答「我自己现在想不想说」，结果由 Consideration 暴露。
impulse = w_addr*addressed + w_rel*relevance + w_ton*relation + w_mood*mood
        + w_trait*personality + w_rand*randomness + w_sil*silence
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any

from group_runtime import models
from group_runtime.models import PART_WEIGHTS, Consideration, GroupEvent, Participant

THRESHOLD = models.DEFAULT_THRESHOLD

_WARM = ("活泼", "开朗", "热情", "温柔", "外向", "健谈", "黏人", "爱笑", "体贴")
_COLD = ("冷淡", "沉默", "寡言", "疏离", "慢热", "克制", "话少", "清冷")


@dataclass
class ConsiderContext:
    """这一轮给某个参与者的上下文（各角色各一份，互不共享私聊记忆）。"""

    user_id: int
    name_map: dict[str, str]
    cards: dict[str, dict[str, Any]]
    memory_text: str
    world_mood: dict[str, float] = field(default_factory=dict)
    pending_addressed: set[str] = field(default_factory=set)
    last_spoke_round: dict[str, int] = field(default_factory=dict)
    round_no: int = 1


def _addressed(p: Participant, evt: GroupEvent, ctx: ConsiderContext) -> tuple[float, str]:
    cid = p.character_id
    if cid in evt.mentions or cid in ctx.pending_addressed:
        return 100.0, "被直接点名/@了"
    text = evt.text or ""
    name = ctx.name_map.get(cid, "")
    if name and name in text:
        return 60.0, "被称呼了名字"
    if any(t in text for t in ("她", "你", "您")):
        return 60.0, "被代词指代"
    # 用户在群里发问（"今晚谁做饭？" / "你们在吗"）时，没有点名也算在问大家。
    # 只给中等权重：有人接话，但不保证每个人都抢着说。
    if not evt.is_character and any(
        t in text for t in ("？", "?", "吗", "呢", "谁", "你们", "大家", "咱们")
    ):
        return 55.0, "在问大家"
    return 0.0, "没有被直接搭话"


def _relevance(p: Participant, evt: GroupEvent, ctx: ConsiderContext) -> tuple[float, str]:
    from group_runtime import prompt as prompt_mod

    card = ctx.cards.get(p.character_id, {})
    base = prompt_mod.char_overlap(evt.text or "", prompt_mod.card_text(p.character_id, card))
    memory = prompt_mod.char_overlap(evt.text or "", ctx.memory_text)
    score = max(base, memory)
    if p.later_intent and prompt_mod.char_overlap(evt.text or "", p.later_intent) > 0.1:
        score = min(1.0, score + 0.3)
    return round(min(score, 1.0) * 40.0, 2), "话题跟我在意的事相关" if score > 0.15 else "话题跟我关系不大"


def _relation(p: Participant, evt: GroupEvent) -> tuple[float, str]:
    if not evt.is_character:
        return 0.0, "对方是用户"
    edge = p.relations.get(evt.character_id)
    if not isinstance(edge, dict):
        return 0.0, "还不了解对方"
    close = float(edge.get("close", 0) or 0)
    tension = float(edge.get("tension", 0) or 0)
    score = max(-30.0, min(30.0, close - tension))
    if score > 5:
        return score, "跟对方亲近"
    if score < -5:
        return score, "跟对方有点较劲"
    return score, "跟对方平平"


def _mood(p: Participant, ctx: ConsiderContext) -> tuple[float, str]:
    mood = ctx.world_mood.get(p.character_id, 0.0)
    mood = max(-20.0, min(20.0, float(mood)))
    if mood >= 5:
        return mood, "心情不错"
    if mood <= -5:
        return mood, "心情不太好"
    return mood, "心情平平"


def _personality(p: Participant, ctx: ConsiderContext) -> tuple[float, str]:
    card = ctx.cards.get(p.character_id, {})
    text = " ".join(
        str(card.get(k) or "")
        for k in ("personality", "description", "性格", "特点", "creator_notes")
    )
    score = 0.0
    for w in _WARM:
        if w in text:
            score += 3.0
    for w in _COLD:
        if w in text:
            score -= 3.0
    score = max(-15.0, min(15.0, score))
    if score > 3:
        return score, "本性就爱接话"
    if score < -3:
        return score, "本性偏安静"
    return score, "表达欲一般"


def _randomness() -> tuple[float, str]:
    return float(secrets.randbelow(16)), "随机起意"


def _silence(p: Participant, now: int, ctx: ConsiderContext) -> tuple[float, str]:
    last_round = ctx.last_spoke_round.get(p.character_id, -999)
    # 从未发言者不扣沉默分；只惩罚刚说过话 / 刚说完没多久的人
    if p.spoke_count > 0 and (
        now < p.cooldown_until
        or (ctx.round_no - last_round) < models.SPEAK_COOLDOWN_ROUNDS
    ):
        return -20.0, "刚说过，还在冷却"
    if p.spoke_count > 0 and now - p.last_spoke_at < models.SPEAK_COOLDOWN_SECONDS:
        return -10.0, "刚说完没多久"
    return 0.0, "有说话的余力"


def compute_parts(
    p: Participant,
    evt: GroupEvent,
    ctx: ConsiderContext,
    now: int,
) -> dict[str, float]:
    addressed, addr_reason = _addressed(p, evt, ctx)
    relevance, rel_reason = _relevance(p, evt, ctx)
    relation, relt_reason = _relation(p, evt)
    mood, mood_reason = _mood(p, ctx)
    personality, per_reason = _personality(p, ctx)
    randomness, rand_reason = _randomness()
    silence, sil_reason = _silence(p, now, ctx)
    return {
        "addressed": addressed,
        "relevance": relevance,
        "relation": relation,
        "mood": mood,
        "personality": personality,
        "randomness": randomness,
        "silence": silence,
        "_reasons": {
            "addressed": addr_reason,
            "relevance": rel_reason,
            "relation": relt_reason,
            "mood": mood_reason,
            "personality": per_reason,
            "randomness": rand_reason,
            "silence": sil_reason,
        },
    }


def impulse_of(parts: dict[str, float]) -> float:
    total = 0.0
    for key, weight in PART_WEIGHTS.items():
        total += weight * float(parts.get(key, 0.0))
    return round(total, 2)


def _reason_text(parts: dict[str, float], decided: str) -> str:
    reasons = parts.get("_reasons", {})
    hot = [reasons.get(k, k) for k in ("addressed", "relevance", "relation", "mood")]
    cold = [reasons.get("silence", "")]
    bits = [b for b in hot if b]
    if decided == "silent":
        bits.append("接话的冲动还不够")
    elif decided == "decline":
        bits.append("虽然想接，但这会儿不太想开口")
    return "；".join(bits + [b for b in cold if b])


async def consider(
    p: Participant,
    evt: GroupEvent,
    ctx: ConsiderContext,
    now: int,
) -> Consideration:
    parts = compute_parts(p, evt, ctx, now)
    impulse = impulse_of(parts)
    last_round = ctx.last_spoke_round.get(p.character_id, -999)
    eligible = (
        impulse >= THRESHOLD
        and now >= p.cooldown_until
        and (ctx.round_no - last_round) >= models.SPEAK_COOLDOWN_ROUNDS
    )

    if not eligible:
        decided = "silent"
        reason = _reason_text(parts, decided)
    else:
        silence_penalty = max(0.0, min(1.0, -parts["silence"] / 20.0))
        decline_p = max(0.0, min(0.7, 0.08 + silence_penalty))
        roll = secrets.randbelow(1000) / 1000.0
        if roll < decline_p:
            decided = "decline"
            p.later_intent = (evt.text or "")[:60]
            reason = _reason_text(parts, decided)
        else:
            decided = "speak"
            reason = _reason_text(parts, decided)

    clean_parts = {k: v for k, v in parts.items() if not k.startswith("_")}
    return Consideration(
        character_id=p.character_id,
        impulse=impulse,
        parts=clean_parts,
        decided=decided,
        reason=reason,
    )
