"""实时上下文注入：当前时间 + 最近记忆摘要。

P0 修复：角色之前会凭印象把下午说成「大晚上」，这里把服务端真实时间、
固定地点注入 system prompt 末尾，并要求模型不确定时以给定时间为准、不要猜。

时间口径统一走 ``utils.local_time.now_local()``，避免系统/容器时区偏差。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from utils.local_time import now_local

logger = logging.getLogger("context.realtime_context")

_BEIJING = timezone(timedelta(hours=8))
_CITY = "昆明"

_WEEKDAY_CN = (
    "星期一",
    "星期二",
    "星期三",
    "星期四",
    "星期五",
    "星期六",
    "星期日",
)

# (上界小时, 时段名)：凌晨 00–05、上午 06–11、下午 12–17、晚上 18–23
_TIME_PERIODS = (
    (6, "凌晨"),
    (12, "上午"),
    (18, "下午"),
    (24, "晚上"),
)

# 时间口径指令：不确定就用【此刻】，不要猜、不要自行推断时段。
_TIME_RULE = (
    "若被问到当前时间、日期或时段而你不确定，直接以上面【此刻】为准，"
    "不要凭印象猜测，也不要自行把时段往早或晚推断"
    "（例如不要把下午说成晚上、不要把凌晨说成下午）。"
)


def _period_cn(hour: int) -> str:
    for boundary, label in _TIME_PERIODS:
        if hour < boundary:
            return label
    return "晚上"


def _beijing_wall(now: datetime | None) -> datetime:
    """归一到北京墙钟的 naive datetime。"""
    wall = now if now is not None else now_local()
    if getattr(wall, "tzinfo", None) is not None:
        wall = wall.astimezone(_BEIJING).replace(tzinfo=None)
    return wall


def build_time_block(now: datetime | None = None) -> str:
    """产出【此刻】时间行；城市固定为昆明。

    形如：``【此刻】2026年12月14日 星期日 下午 16:27（昆明）``
    """
    wall = _beijing_wall(now)
    weekday = _WEEKDAY_CN[wall.weekday()]
    return (
        f"【此刻】{wall.year}年{wall.month}月{wall.day}日 "
        f"{weekday} {_period_cn(wall.hour)} {wall:%H:%M}（{_CITY}）"
    )


def _resolve_sm(memory: Any) -> Any:
    """从记忆服务句柄取结构化记忆（与上游 chat 路由同口径）。"""
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _recent_facts(sm: Any, user_id: int | str, limit: int,
                  character_id: str = "") -> list[str]:
    """读取当前用户最近 N 条 active 事实，只取 fact 字段。

    带 character_id 时按角色过滤；``character_id = ''`` 的存量旧事实兼容可见。
    """
    prefix = f"{int(user_id)}:"
    cid = str(character_id or "").strip()
    facts: list[str] = []
    with sm.get_connection() as conn:
        if cid:
            rows = conn.execute(
                "SELECT fact FROM user_facts "
                "WHERE status = 'active' "
                "AND (user_key = '' OR substr(user_key, 1, ?) = ?) "
                "AND (character_id = ? OR character_id = '') "
                "ORDER BY COALESCE(updated_at, created_at) DESC, id DESC LIMIT ?",
                (len(prefix), prefix, cid, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT fact FROM user_facts "
                "WHERE status = 'active' "
                "AND (user_key = '' OR substr(user_key, 1, ?) = ?) "
                "ORDER BY COALESCE(updated_at, created_at) DESC, id DESC LIMIT ?",
                (len(prefix), prefix, int(limit)),
            ).fetchall()
    for row in rows:
        fact = str(row["fact"] or "").strip()
        if fact:
            facts.append(fact)
    return facts


def build_memory_block(
    user_id: int | str | None,
    character_id: str | None,
    limit: int = 3,
    *,
    memory: Any = None,
) -> str:
    """最近 N 条事实记忆摘要；无记忆时返回空串（不写「无」）。

    按 character_id 过滤事实；``character_id = ''`` 的存量旧事实兼容可见。
    """
    if user_id is None:
        return ""
    sm = _resolve_sm(memory)
    if sm is None:
        return ""
    try:
        facts = _recent_facts(sm, user_id, limit, str(character_id or ""))
    except Exception:
        logger.debug("读取最近记忆失败（降级为空块）", exc_info=True)
        return ""
    if not facts:
        return ""
    return "【你们上次聊到】" + "；".join(facts)


def build_profile_block(user_id: int | str | None) -> str:
    """账号级用户画像段落（「我是谁」）。

    P0 修复：1.2.0 里用户画像只挂在 channel 级 profile 上，单聊/多人 prompt
    根本不注入，于是用户填了「我是阿澈，做产品」，角色还是问「你是谁」。
    这里按 `user_id` 读账号级画像，单聊与多人共用同一段。

    惰性 import：`api.app_v1` 依赖内核，内核顶层不该反向依赖 BFF。
    """
    if user_id is None:
        return ""
    try:
        from api.app_v1.profile import prompt_block

        return str(prompt_block(user_id) or "")
    except Exception:  # noqa: BLE001 —— 画像不可用不该拖垮整轮对话
        logger.debug("账号级画像读取失败（降级为空块）", exc_info=True)
        return ""


def build_realtime_block(
    user_id: int | str | None = None,
    character_id: str | None = None,
    limit: int = 3,
    *,
    now: datetime | None = None,
    memory: Any = None,
) -> str:
    """组合时间块 + 画像块 + 记忆块 + 时间口径指令，注入 system prompt 末尾。"""
    parts: list[str] = [build_time_block(now)]
    profile_block = build_profile_block(user_id)
    if profile_block:
        parts.append(profile_block)
    memory_block = build_memory_block(
        user_id, character_id, limit, memory=memory,
    )
    if memory_block:
        parts.append(memory_block)
    parts.append(_TIME_RULE)
    return "\n".join(parts)


__all__ = [
    "build_time_block",
    "build_profile_block",
    "build_memory_block",
    "build_realtime_block",
]
