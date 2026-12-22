"""每个角色独立的发言上下文组装（契约 04 §3）。

每个角色各拿一份 system_prompt：只含自己人格、自己私有记忆、群共享 transcript、
对每个成员的有向关系、世界状态、以及「我为什么现在说」。
禁止导演指令 / 配额 / 发言人指派 / 他人私聊记忆。
"""

from __future__ import annotations

from typing import Any

from group_runtime import prompt as prompt_mod
from group_runtime.models import Consideration, GroupEvent, Participant

try:  # 与单聊共用同一份账号级画像；缺失时只少一段，不影响群聊
    from api.app_v1.profile import prompt_block as _profile_block
except Exception:  # pragma: no cover
    _profile_block = None  # type: ignore[assignment]

try:  # 尺度分支规则；导入失败时群聊只是少这段，不阻断组装
    from utils.tavern_mode import roleplay_rule
except Exception:  # pragma: no cover
    def roleplay_rule(_mode: str) -> str:
        return ""


def _roleplay_rule_block(user_id: int) -> str:
    """按用户尺度分支返回规则块；取不到 / 异常落回守护分支。"""
    try:
        from api.app_v1.store import roleplay_mode_str

        return roleplay_rule(roleplay_mode_str(user_id))
    except Exception:  # noqa: BLE001
        return roleplay_rule("unguarded")


def _user_profile_block(user_id: int) -> str:
    """账号级用户画像（「我是谁」）——多人会话以前完全没注入，这里补上。

    单聊经 `context.realtime_context.build_profile_block` 注入；
    群聊不走编排器，靠自己拼 prompt，所以必须在 compose 里显式加一段，
    否则用户填了自我介绍，群里那几个人照样不知道他是谁。
    """
    if _profile_block is None:
        return ""
    try:
        return str(_profile_block(user_id) or "").strip()
    except Exception:  # noqa: BLE001
        return ""

_WHY_LABELS = {
    "addressed": "被点名/@",
    "relevance": "话题相关",
    "relation": "对说话人的亲近或较劲",
    "mood": "当下心情",
    "personality": "性格里的表达欲",
    "randomness": "一时起意",
    "silence": "余力（刚说过会扣分）",
}


def _why_now_block(consideration: Consideration) -> str:
    lines = ["# 你这会儿为什么想开口"]
    parts = consideration.parts
    for key, label in _WHY_LABELS.items():
        if key not in parts:
            continue
        value = parts[key]
        if abs(value) < 0.05:
            continue
        lines.append(f"- {label}：{value:+.1f}")
    if consideration.reason:
        lines.append(f"你自己的感觉：{consideration.reason}")
    return "\n".join(lines)


def build_prompt(
    *,
    user_id: int,
    room_id: str,
    participant: Participant,
    members: list[str],
    name_map: dict[str, str],
    cards: dict[str, dict[str, Any]],
    events: list[GroupEvent],
    trigger: GroupEvent,
    consideration: Consideration,
    quoted: GroupEvent | None = None,
) -> tuple[str, str]:
    cid = participant.character_id
    card = cards.get(cid, {})

    personality = prompt_mod.personality_block(cid, card)
    world = prompt_mod.world_block(user_id, cid)
    relations = prompt_mod.relation_block(participant, members, name_map)
    transcript = prompt_mod.transcript_block(events, name_map)
    memory = prompt_mod.memory_block(
        user_id,
        cid,
        trigger.text or "",
        room_id,
    )
    why_now = _why_now_block(consideration)

    blocks = [personality]
    profile = _user_profile_block(user_id)
    if profile:
        blocks.append(profile)
    if world:
        blocks.append("# 你此刻的世界状态\n" + world)
    blocks.append(relations)
    blocks.append(transcript)
    if memory:
        blocks.append("# 关于你自己的记忆\n" + memory)
    blocks.append(
        "# 群聊里的说话规矩\n"
        "- 这是几个认识的人在一起的群，不是在写小说。\n"
        "- 别人问你话，先正面回答，再带你自己的态度；不要答非所问，不要绕开问题。\n"
        "- 被问「谁去 / 谁做 / 怎么办」时，给出明确选择或承诺；可以拒绝，但要顺手给出替代安排，不要只丢一个借口就停下。\n"
        "- 先扫一眼最近的记录：别人已经说过的理由、借口、方案不要再重复；也不要用和上一条一样的句式开头。\n"
        "- 不要编造现场没有的道具、故障或身体状态（插座、电线、头疼之类），除非记录里真的出现过。\n"
        "- 用户打招呼、叫名字、说「在吗 / hello / hi」时，要明确接住，给一个具体回应（你正在做什么、刚想到什么），不要把话头推回去。\n"
        "- 不要说「你们聊吧」「我先躺会儿」「算了」这类主动退场的话，除非用户先说要走或晚安。\n"
        "- 不要用「嗯」「哦」「好」「行吧」「知道了」单独收尾；哪怕只回一句，也要带一个具体信息、态度或反问。\n"
        "- 每次只说一到两个短句，总长不超过 45 个字；不要长篇解释，不要把一句话拆成好几段。\n"
        "- 只说你要说出口的那一两句，不写动作、神态、旁白，不加括号解释。\n"
        "- 不重复上一句，不复述设定，不解释你为什么这么说。"
    )
    _roleplay_block = _roleplay_rule_block(user_id)
    if _roleplay_block:
        blocks.append(_roleplay_block)
    blocks.append(why_now)

    system_prompt = "\n\n".join(blocks)

    speaker = (
        name_map.get(trigger.character_id, trigger.character_id)
        if trigger.is_character
        else ("系统" if trigger.sender_id == "system" else "用户")
    )
    mentions = ("（@" + "、".join(trigger.mentions) + "）") if trigger.mentions else ""
    text = str(trigger.text or "")

    # 引用回复：把「他引的是哪一句」还原成第一人称的上下文，
    # 否则模型只看到一句没头没尾的话，接出来的东西必然跑偏。
    quote_line = ""
    if quoted is not None and not quoted.recalled_at:
        q_who = (
            name_map.get(quoted.sender_id.split(":", 1)[-1], quoted.sender_id.split(":", 1)[-1])
            if quoted.sender_id.startswith("character:")
            else ("你" if quoted.sender_id.startswith("user:") else "系统")
        )
        q_text = str(quoted.text or "").strip()
        if q_text:
            quote_line = f"（{q_who}刚才那句原话：「{q_text}」）\n"

    asks = (not trigger.is_character) and any(
        mark in text for mark in ("?", "？", "吗", "呢", "谁", "什么", "怎么", "哪", "多少", "要不要", "是不是")
    )
    if quote_line and asks:
        query = (
            f"{quote_line}用户刚刚引着这句问你：{text}{mentions}\n"
            "先就他引的那句表态（认还是嘴硬、认多少），再直接回答他的问题；别绕开，别答非所问。"
        )
    elif quote_line:
        query = (
            f"{quote_line}用户刚刚引着这句说：{text}{mentions}\n"
            "顺着你自己刚才那句往下接：该解释的解释，该改口的改口，别当没听见。"
        )
    elif asks:
        query = (
            f"用户刚刚问你：{text}{mentions}\n"
            "先直接回答这个问题，用你自己的语气，一两句就够；不要答非所问，不要编造现场没有的东西。"
        )
    else:
        query = (
            f"刚刚 {speaker} 说：{text}{mentions}\n"
            "顺着你自己的心思接一句；只说你这一句，语气自然，不要复述设定。"
        )
    return system_prompt, query
