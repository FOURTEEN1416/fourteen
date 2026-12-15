"""时钟：离线结算、状态衰减、幂等补事件。

档位（05-world.md §3）：
- 离线 < 30 分钟：不生成；
- 30 分钟–6 小时：至多 2 条；
- 6 小时–72 小时：至多 6 条（每天 ≤2）；
- > 72 小时：至多 10 条，并补一条「这段时间」摘要事件。

幂等：按 (user_id, character_id, day, slot) 落 world_offline，重复调用不重复生成。
夜间静音窗 23:30–07:00：不产主动生活事件，状态衰减事件照常写入。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from world import appraisal, ledger, relations
from world import state as state_mod
from world.models import WorldEvent

_BEIJING = timezone(timedelta(hours=8))

_SHORT_GAP = 30 * 60          # 离线 30 分钟内不结算
_MID_GAP = 6 * 3600           # 30 分钟–6 小时
_LONG_GAP = 72 * 3600         # 6 小时–72 小时；超过则出摘要
_BOOTSTRAP_LOOKBACK = 10 * 3600  # 首次没有历史事件时，补最近 10 小时的一天
_SILENCE_START = 23 * 60 + 30
_SILENCE_END = 7 * 60

# 按北京时间小时选生活模板：(loc, action, cause, effect)
_LIFE_TEMPLATES: tuple[tuple[int, int, str, str, str, str], ...] = (
    (7, 10, "home", "起床，把窗户打开通风", "清晨醒过来", "精力 +8 · 一天开始"),
    (10, 12, "shop", "去菜市场转了一圈", "家里没菜了", "走路 · 心情 +2"),
    (12, 14, "home", "给自己煮了碗面", "到饭点了", "吃饭 +15 · 精力 +3"),
    (14, 16, "home", "坐在窗边翻书", "下午没什么事", "休息 +6 · 心情 +2"),
    (16, 18, "home", "把晾在阳台的衣服收进来", "天快黑了", "收拾 · 心情 +1"),
    (18, 20, "home", "炒了个番茄鸡蛋", "该做晚饭了", "吃饭 +12 · 精力 +4"),
    (20, 23, "home", "窝在沙发上刷手机", "夜里歇口气", "心情 +3 · 休息 +6"),
)


def _beijing_dt(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, tz=_BEIJING)


def in_silence_window(ts: int) -> bool:
    """是否处于夜间静音窗（23:30–07:00，北京时间）。"""
    minutes = _beijing_dt(ts).hour * 60 + _beijing_dt(ts).minute
    return minutes >= _SILENCE_START or minutes < _SILENCE_END


def _template_for(hour: int) -> tuple[str, str, str, str]:
    for start, end, loc, action, cause, effect in _LIFE_TEMPLATES:
        if start <= hour < end:
            return loc, action, cause, effect
    return "home", "休息", "夜深了", "休息 +10 · 精力 +2"


def _existing_slots(conn: sqlite3.Connection, user_id: int, character_id: str, day: str) -> set[str]:
    rows = conn.execute(
        "SELECT slot FROM world_offline WHERE user_id=? AND character_id=? AND day=?",
        (int(user_id), str(character_id), day),
    ).fetchall()
    return {str(row["slot"]) for row in rows}


def _persist(
    conn: sqlite3.Connection,
    user_id: int,
    character_id: str,
    slot: str,
    event: WorldEvent,
) -> None:
    """事件落库 → 状态投影 → 关系更新 → 幂等记录。"""
    state_obj = state_mod.load_state(user_id, character_id)
    state_mod.apply_event(state_obj, event)
    state_mod.save_state(conn, state_obj)
    relations.apply_event(conn, user_id, event)
    relations.apply_decay(conn, user_id, event.ts)
    conn.execute(
        "INSERT INTO world_offline "
        "(user_id, character_id, day, slot, event_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (int(user_id), str(character_id), event.day, slot, event.id, event.ts),
    )


def _decay_event(
    conn: sqlite3.Connection,
    user_id: int,
    character_id: str,
    last_ts: int,
    now: int,
    gap: int,
) -> WorldEvent:
    """离线期间的状态衰减事件：精力随小时下降，需求随小时回升。"""
    hours = max(1, round(gap / 3600.0))
    energy_delta = -min(40, 4 * hours)
    rest_delta = min(40, 2 * hours)
    social_delta = min(30, hours)
    eat_delta = min(30, hours)
    solitude_delta = min(30, hours)
    state_obj = state_mod.load_state(user_id, character_id)
    effect = (
        f"精力 {energy_delta:+d} · 休息 +{rest_delta} · 社交 +{social_delta} "
        f"· 吃饭 +{eat_delta} · 独处 +{solitude_delta}"
    )
    skeleton = {
        "actors": [f"character:{character_id}"],
        "witnesses": [f"user:{user_id}"],
        "loc": state_obj.loc,
        "action": "休整",
        "cause": f"离线 {hours} 小时",
        "effect": effect,
        "source": "world",
    }
    salience = appraisal.appraise(skeleton, [])
    return ledger.append_event(
        conn,
        user_id,
        actors=skeleton["actors"],
        witnesses=skeleton["witnesses"],
        loc=state_obj.loc,
        action="休整",
        cause=skeleton["cause"],
        effect=effect,
        salience=salience,
        source="world",
        character_id=character_id,
        ts=now,
    )


def settle(user_id: int, character_id: str, now: int | None = None) -> list[WorldEvent]:
    """按当前时刻补齐从上次事件到现在的离线事件；幂等。"""
    now = int(now) if now is not None else ledger.epoch_now()
    character_id = str(character_id)

    from world.store import connection

    with connection() as conn:
        # 多 worker 并发 settle 同一 (user, character) 时串行化：否则两边都看到空 slot，
        # 各写一条事件；后写的一方在 world_offline 主键冲突，而事件已因 autocommit 落库，
        # 回放里就会出现两条一模一样的离线事件。
        conn.execute("BEGIN IMMEDIATE")
        try:
            generated = _settle_in_tx(conn, user_id, character_id, now)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return generated


def _settle_in_tx(
    conn: sqlite3.Connection, user_id: int, character_id: str, now: int
) -> list[WorldEvent]:
    generated: list[WorldEvent] = []
    last = ledger.latest_event(user_id, character_id)
    last_ts = last.ts if last else now - _BOOTSTRAP_LOOKBACK
    gap = now - last_ts
    if gap < _SHORT_GAP:
        return []

    if gap <= _MID_GAP:
        max_events = 2
    elif gap <= _LONG_GAP:
        max_events = 6
    else:
        max_events = 10

    day = ledger.local_day(now)
    slots = _existing_slots(conn, user_id, character_id, day)

    # 1) 状态衰减事件：静音窗也写，slot 固定为 decay
    if "decay" not in slots:
        decay = _decay_event(conn, user_id, character_id, last_ts, now, gap)
        _persist(conn, user_id, character_id, "decay", decay)
        generated.append(decay)

    # 2) 生活事件：按离线时长均匀取样，静音窗跳过；同一天不重复同一句动作
    sample_points = _sample_points(last_ts, now, gap, max(0, max_events - len(generated)))
    used_actions = {
        str(row["action"])
        for row in conn.execute(
            "SELECT e.action FROM world_event e "
            "WHERE e.user_id=? AND e.character_id=? AND e.day=?",
            (int(user_id), character_id, day),
        ).fetchall()
    }
    for idx, ts in enumerate(sample_points):
        slot = f"life-{idx}"
        if slot in slots:
            continue
        if in_silence_window(ts):
            continue
        hour = _beijing_dt(ts).hour
        loc, action, cause, effect = _template_for(hour)
        if action in used_actions:
            continue
        used_actions.add(action)
        recent = ledger.recent_events(user_id, character_id, limit=10)
        salience = appraisal.appraise(
            {
                "actors": [f"character:{character_id}"],
                "witnesses": [f"user:{user_id}"],
                "loc": loc,
                "action": action,
                "cause": cause,
                "effect": effect,
                "source": "world",
            },
            recent,
        )
        event = ledger.append_event(
            conn,
            user_id,
            actors=[f"character:{character_id}"],
            witnesses=[f"user:{user_id}"],
            loc=loc,
            action=action,
            cause=cause,
            effect=effect,
            salience=salience,
            source="world",
            character_id=character_id,
            ts=ts,
        )
        _persist(conn, user_id, character_id, slot, event)
        generated.append(event)

    # 3) 超过 72 小时：补一条这段时间的摘要事件
    if gap > _LONG_GAP and "summary" not in slots:
        summary = ledger.append_event(
            conn,
            user_id,
            actors=[f"character:{character_id}"],
            witnesses=[f"user:{user_id}"],
            loc=state_mod.load_state(user_id, character_id).loc,
            action="这段时间",
            cause="离线超过三天",
            effect="这段时间各自生活，回来后接着聊",
            salience=0.7,
            source="world",
            character_id=character_id,
            ts=now,
        )
        _persist(conn, user_id, character_id, "summary", summary)
        generated.append(summary)

    # 4) 最近一条事件登记为下一步计划（复用话题状态机，不另造计划系统）
    if generated:
        from utils import topic_state

        last = generated[-1]
        topic_state.save_next_plan(
            f"character:{user_id}:{character_id}",
            character_id,
            topic=last.action,
            intent=last.cause,
            wait_minutes=0,
            planned_at=datetime.fromtimestamp(now, tz=timezone.utc),
        )
    return generated

def _sample_points(last_ts: int, now: int, gap: int, count: int) -> list[int]:
    """在离线区间内均匀取 count 个时间点。"""
    if count <= 0:
        return []
    points: list[int] = []
    for k in range(1, count + 1):
        ts = last_ts + int(gap * k / (count + 1))
        points.append(min(ts, now))
    return points
