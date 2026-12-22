"""世界域服务面：路由与内核之间的唯一接缝（07-service-api.md §1）。

- 全部同步（sqlite3）；路由层用 asyncio.to_thread 包一层，本层禁止 asyncio。
- 所有查询带 WHERE user_id=?；事件表只 append。
- 心情/精力/关系/话题只能由 append_event → apply_event 改，禁止随机直写状态。
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from world import appraisal, clock, ledger, projection, relations
from world import state as state_mod
from world.models import CharacterState, WorldEvent
from world.store import connection


class UnknownCharacter(Exception):  # noqa: N818 —— 模块契约名，路由层按此名反射捕获
    """角色不存在/不可见（路由层翻译成 404 产品语义）。"""


def _session_key(user_id: int, character_id: str) -> str:
    return f"character:{user_id}:{character_id}"


def _topic_now(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def _run_pipeline(
    conn: Any,
    user_id: int,
    event: WorldEvent,
) -> WorldEvent:
    """事件落库后的统一投影管线：状态 → 关系。

    群事件（character_id 为空）不落个人状态行；关系边按在场角色更新。
    """
    if event.character_id:
        state_obj = state_mod.load_state(user_id, event.character_id)
        state_mod.apply_event(state_obj, event)
        state_mod.save_state(conn, state_obj)
    relations.apply_event(conn, user_id, event)
    return event


# ── 写操作 ────────────────────────────────────────────────────────


def append_event(
    user_id: int,
    *,
    actors: Iterable[Any] = (),
    witnesses: Iterable[Any] = (),
    loc: str,
    action: str,
    cause: str,
    effect: str,
    salience: float,
    visibility: str = "private",
    source: str = "world",
    character_id: str | None = None,
    room_id: str | None = None,
    turn_id: str | None = None,
    ts: int | None = None,
) -> WorldEvent:
    """追加一条世界事件，并投影到状态/关系。

    salience 以调用方传入为基准，appraisal 因子再做修正，最终钳到 0..1。
    """
    with connection() as conn:
        recent = ledger.recent_events(user_id, character_id, limit=10)
        base = max(0.0, min(1.0, float(salience)))
        bonus = appraisal.appraise(
            {
                "actors": list(actors),
                "witnesses": list(witnesses),
                "loc": loc,
                "action": action,
                "cause": cause,
                "effect": effect,
                "source": source,
            },
            recent=recent,
        )
        final_salience = max(0.0, min(1.0, base + bonus - 0.35))
        event = ledger.append_event(
            conn,
            user_id,
            actors=actors,
            witnesses=witnesses,
            loc=loc,
            action=action,
            cause=cause,
            effect=effect,
            salience=final_salience,
            visibility=visibility,
            source=source,
            character_id=character_id,
            room_id=room_id,
            turn_id=turn_id,
            ts=ts,
        )
        _run_pipeline(conn, user_id, event)
    projection.invalidate_world(user_id, event.character_id or "")
    return event


def apply_user_message(
    user_id: int,
    character_id: str,
    text: str,
    ts: int | None = None,
    turn_id: str | None = None,
    room_id: str | None = None,
) -> WorldEvent:
    """把一条用户消息落成账本事件，并推进话题状态机。

    ``turn_id`` 透传给话题状态机做同轮去重：编排器回写链以同一 turn_id 调用时，
    话题更新命中 replay 不再重复计数；缺省用账本事件 id（兼容旧调用方）。
    同一 (user_id, character_id, turn_id) 重复调用直接返回既有事件，不重复落账。
    """
    text = str(text or "").strip()
    if not text:
        raise ValueError("用户消息不能为空")
    character_id = str(character_id or "").strip()
    if not character_id:
        raise ValueError("角色 id 不能为空")

    dedup = ledger.find_by_turn(user_id, character_id, turn_id) if turn_id else None
    if dedup is not None:
        return dedup

    state_obj = state_mod.load_state(user_id, character_id)
    skeleton = {
        "actors": [f"character:{character_id}"],
        "witnesses": [f"user:{user_id}"],
        "loc": state_obj.loc,
        "action": "回复",
        "cause": f"用户说：{text}",
        "effect": f"用户消息：{text}",
        "source": "user",
    }
    salience = appraisal.appraise(skeleton, [])
    with connection() as conn:
        event = ledger.append_event(
            conn,
            user_id,
            actors=skeleton["actors"],
            witnesses=skeleton["witnesses"],
            loc=state_obj.loc,
            action="回复",
            cause=skeleton["cause"],
            effect=skeleton["effect"],
            salience=salience,
            source="user",
            character_id=character_id,
            room_id=room_id,
            turn_id=turn_id,
            ts=ts,
        )
        _run_pipeline(conn, user_id, event)

    # 复用既有话题状态机：一轮对话结束后更新活跃/停靠/关闭状态
    from utils import topic_state

    topic_state.update_after_turn(
        _session_key(user_id, character_id),
        character_id,
        user_message=text,
        assistant_reply="",
        turn_id=turn_id or event.id,
        now=_topic_now(event.ts),
    )
    projection.invalidate_world(user_id, character_id)
    return event


def apply_group_speech(
    user_id: int,
    character_id: str,
    text: str,
    *,
    trigger_text: str = "",
    turn_id: str | None = None,
    room_id: str | None = None,
) -> WorldEvent:
    """把群里某个角色的发言落到她自己的账本（角色 ↔ sender 映射，不串写他人）。

    - 事件 actor 为该角色，witness 为用户；source 取 ``world``，不触发心情/社交兜底加成；
    - 同一 (user_id, character_id, turn_id) 重复调用直接返回既有事件，幂等；
    - character_id 为空时拒绝写入（安全降级：宁可跳过，不写错角色）。
    """
    text = str(text or "").strip()
    if not text:
        raise ValueError("角色发言不能为空")
    character_id = str(character_id or "").strip()
    if not character_id:
        raise ValueError("角色 id 不能为空")

    dedup = ledger.find_by_turn(user_id, character_id, turn_id) if turn_id else None
    if dedup is not None:
        return dedup

    state_obj = state_mod.load_state(user_id, character_id)
    cause = str(trigger_text or "").strip() or f"群里说到：{text}"
    effect = f"群聊发言：{text}"
    salience = appraisal.appraise(
        {
            "actors": [f"character:{character_id}"],
            "witnesses": [f"user:{user_id}"],
            "loc": state_obj.loc,
            "action": "群聊发言",
            "cause": cause,
            "effect": effect,
            "source": "world",
        },
        [],
    )
    with connection() as conn:
        event = ledger.append_event(
            conn,
            user_id,
            actors=[f"character:{character_id}"],
            witnesses=[f"user:{user_id}"],
            loc=state_obj.loc,
            action="群聊发言",
            cause=cause,
            effect=effect,
            salience=salience,
            source="world",
            character_id=character_id,
            room_id=room_id,
            turn_id=turn_id,
        )
        _run_pipeline(conn, user_id, event)
    projection.invalidate_world(user_id, character_id)
    return event


def settle(user_id: int, character_id: str, now: int | None = None) -> list[WorldEvent]:
    """离线结算：补齐上次事件到现在的世界事件（幂等）。"""
    events = clock.settle(user_id, character_id, now=now)
    projection.invalidate_world(user_id, character_id)
    return events


def settle_all_active(now: int | None = None) -> dict[str, Any]:
    """后台批量结算账本里出现过的全部角色；逐对幂等，单对失败不拖垮整批。

    由调度器按周期调用（对齐调度器单例锁口径，仅 master worker 注册周期任务）；
    App 显式 settle 端点仍是兜底入口。返回覆盖对数 / 生成事件数 / 失败清单。
    """
    pairs = ledger.distinct_pairs()
    generated = 0
    errors: list[str] = []
    for user_id, character_id in pairs:
        try:
            generated += len(settle(user_id, character_id, now=now))
        except Exception as exc:  # noqa: BLE001 —— 单对结算失败不阻断其余
            errors.append(f"{user_id}:{character_id}:{exc}")
    return {"pairs": len(pairs), "generated": generated, "errors": errors}


def settle_user_characters(
    user_id: int, character_ids: Iterable[str], now: int | None = None
) -> dict[str, Any]:
    """批量结算当前用户可见的角色；逐对幂等，单对失败不拖垮整批。

    与 `settle_all_active` 的区别：只覆盖指定 (user, character) 列表，
    不跨用户扫账本；App 冷启动 / 回前台按可见名单调用。
    """
    generated = 0
    per: dict[str, int] = {}
    errors: list[str] = []
    for character_id in dict.fromkeys(str(c).strip() for c in character_ids if str(c).strip()):
        try:
            events = settle(user_id, character_id, now=now)
            per[character_id] = len(events)
            generated += len(events)
        except Exception as exc:  # noqa: BLE001 —— 单对结算失败不阻断其余
            errors.append(f"{user_id}:{character_id}:{exc}")
    return {"pairs": len(per), "generated": generated, "settled": per, "errors": errors}


# ── 读操作 ────────────────────────────────────────────────────────


def recent_events(
    user_id: int,
    character_id: str | None = None,
    limit: int = 30,
    before_ts: int = 0,
) -> list[WorldEvent]:
    """最近事件，时间倒序；character_id 为空取该用户全部账本。"""
    return ledger.recent_events(
        user_id, character_id=character_id, limit=limit, before_ts=before_ts
    )


def get_event(user_id: int, event_id: str) -> WorldEvent | None:
    """按 id 取单条事件（跨用户取不到）。"""
    return ledger.get_event(user_id, event_id)


def state_of(user_id: int, character_id: str) -> CharacterState:
    """角色当前状态投影；无记录时返回默认 fallback 状态。"""
    return state_mod.load_state(user_id, character_id)


def now_view(user_id: int, character_id: str, now: int | None = None) -> dict[str, Any]:
    """§2.6 此刻视图（只读，无副作用）。"""
    return projection.now_view(user_id, character_id, now=now)


def life_view(user_id: int, character_id: str) -> dict[str, Any]:
    """§2.7 生活线（只读）。"""
    return projection.life_view(user_id, character_id)


def relation_web(user_id: int, character_id: str) -> dict[str, Any]:
    """§2.8 关系网（只读）。"""
    return projection.relation_web(user_id, character_id)


def daily(user_id: int, character_id: str, day: str | None = None) -> dict[str, Any]:
    """§2.10 世界日报（只读）。"""
    return projection.daily(user_id, character_id, day=day)


# ── LLM 上下文 ─────────────────────────────────────────────────────


def prompt_block(user_id: int, character_id: str) -> str:
    """给编排/群聊的世界上下文，纯字符串，≤400 字。"""
    view = projection.now_view(user_id, character_id)
    needs = view["needs"]
    cause = view["cause"]
    next_plan = view["next"]

    lines = [
        f"[世界] {view['day']} · {view['place']['name']} · {view['action']['text']}",
        (
            f"心情 {view['mood']['value']}（{view['mood']['label']}）"
            f" · 精力 {view['energy']}"
            f" · 需求 休息{needs.get('rest', 0)}/社交{needs.get('social', 0)}"
            f"/吃饭{needs.get('eat', 0)}/独处{needs.get('solitude', 0)}"
        ),
    ]
    if cause["event_id"]:
        lines.append(f"事由：{cause['text']}（{cause['effect']}）")
    if next_plan:
        lines.append(f"下一步：{next_plan['text']}")

    block = "\n".join(lines)
    return block[:400]
