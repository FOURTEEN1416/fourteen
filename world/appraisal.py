"""事件显著性评估（05-world.md §2）：产出 0..1 的 salience。

因子：
- 涉及用户            +0.30
- 关系变化（多角色在场）+0.20
- 情绪波动大          +0.20
- 重复事件            -0.30
基础分 0.35，最终钳到 0..1。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from world.models import WorldEvent

_USER_PREFIX = "user:"
_CHAR_PREFIX = "character:"

_EMOTION_WORDS = (
    "心情", "情绪", "难过", "开心", "委屈", "累", "安慰", "骂", "哭", "笑",
    "生气", "惊喜", "紧张", "放松",
)


def _speakers(actors: Iterable[str], witnesses: Iterable[str]) -> set[str]:
    return {str(a) for a in actors} | {str(w) for w in witnesses}


def appraise(
    event: WorldEvent | dict[str, Any],
    recent: list[WorldEvent] | None = None,
) -> float:
    """计算单条事件的 salience；recent 用于重复事件扣减。"""
    if hasattr(event, "as_dict"):
        payload: dict[str, Any] = event.as_dict()
    else:
        payload = dict(event)

    actors = payload.get("actors") or ()
    witnesses = payload.get("witnesses") or ()
    speakers = _speakers(actors, witnesses)
    source = str(payload.get("source") or "world")
    effect = str(payload.get("effect") or "")
    action = str(payload.get("action") or "")
    loc = str(payload.get("loc") or "")

    score = 0.35

    # 涉及用户：来源是用户，或用户在在场/见证名单里
    if source == "user" or any(s.startswith(_USER_PREFIX) for s in speakers):
        score += 0.30

    # 关系变化：两个及以上角色同时在场
    chars = [s for s in speakers if s.startswith(_CHAR_PREFIX)]
    if len(chars) >= 2:
        score += 0.20

    # 情绪波动：事由或效果里出现情绪词
    if any(word in effect or word in action for word in _EMOTION_WORDS):
        score += 0.20

    # 重复事件：近段时间同地点同行动再次发生
    if recent:
        duplicates = [e for e in recent if e.loc == loc and e.action == action]
        if duplicates:
            score -= 0.30

    return max(0.0, min(1.0, score))
