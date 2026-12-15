"""世界域 → 既有话题状态机的桥接（只读复提候选）。

纪律：
- 纯读：不消费下一步计划、不改动话题状态、不写库。
- 候选来自 ``utils.topic_state`` 既有读路径：
  ``take_next_plan``（下一步计划）与 ``select_proactive_recall``（parked 话题）。
- 作用域严格 ``character:<user_id>:<character_id>``，跨用户、跨角色隔离。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from utils import topic_state
from utils.local_time import parse_storage_ts

logger = logging.getLogger("world.proactive_bridge")


def _session_key(user_id: int, character_id: str) -> str:
    """构造与话题状态机一致的会话作用域键。"""
    return f"character:{int(user_id)}:{str(character_id)}"


def _to_datetime(now: float | None) -> datetime | None:
    """epoch 秒（UTC）转话题状态机使用的 naive UTC datetime。"""
    if now is None:
        return None
    return datetime.fromtimestamp(float(now), tz=timezone.utc).replace(tzinfo=None)


def _epoch_of(ts_text: Any) -> float | None:
    """存储时间串转 UTC epoch 秒；解析不出返回 None。"""
    dt = parse_storage_ts(ts_text)
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).timestamp()


def _plan_candidate(plan: dict[str, Any], now: float | None) -> dict[str, Any] | None:
    due_at = _epoch_of(plan.get("next_at"))
    if due_at is None:
        return None
    if now is not None and due_at > float(now) + 1e-9:
        return None
    topic = str(plan.get("topic") or "").strip()
    text = str(plan.get("intent") or plan.get("topic") or "").strip()
    return {"topic": topic, "due_at": due_at, "text": text, "source": "plan"}


def _parked_candidate(topic: dict[str, Any]) -> dict[str, Any]:
    due_at = _epoch_of(topic.get("last_active_at"))
    title = str(topic.get("title") or "").strip()
    summary = str(topic.get("summary") or "").strip()
    return {
        "topic": title,
        "due_at": due_at if due_at is not None else float("-inf"),
        "text": summary or title,
        "source": "parked",
    }


def due_topics(user_id: int, character_id: str, now: float | None = None) -> list[dict[str, Any]]:
    """返回到期可复提的话题候选（含 topic、due_at、text）。

    :param user_id: 用户标识，参与作用域隔离
    :param character_id: 角色标识，参与作用域隔离
    :param now: 当前 epoch 秒（UTC）；缺省取系统墙钟
    :return: 候选列表，按读取顺序拼接；读取失败返回空列表
    """
    try:
        session_key = _session_key(user_id, character_id)
        dt = _to_datetime(now)
        candidates: list[dict[str, Any]] = []

        plan = topic_state.take_next_plan(
            session_key, str(character_id), now=dt, consume=False,
        )
        if plan:
            plan_candidate = _plan_candidate(plan, now)
            if plan_candidate is not None:
                candidates.append(plan_candidate)

        for topic in topic_state.select_proactive_recall(
            session_key, str(character_id), now=dt,
        ):
            candidates.append(_parked_candidate(topic))

        return candidates
    except Exception:  # noqa: BLE001 - 主链不得被话题读取异常打断
        logger.debug("proactive bridge: 读取候选话题失败", exc_info=True)
        return []


def pick_one(user_id: int, character_id: str, now: float | None = None) -> dict[str, Any] | None:
    """从到期候选里取最该先提的一个（最近到期优先）；无候选返回 None。

    纯读操作，不消费计划、不改话题状态。
    """
    candidates = due_topics(user_id, character_id, now=now)
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: item["due_at"])[0]
