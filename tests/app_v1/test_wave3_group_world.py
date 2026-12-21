"""1.9.1 群聊世界账本回写契约测试。

覆盖：
- 群聊用户消息按成员映射回写世界账本（未 @ 落全体；@ 落被 @ 成员）；
- 角色发言只回写发言人自己的账本，不串写；
- 同一 turn_id 重复调用幂等去重，不重复落账；
- 角色为空 / 不在成员内时安全跳过，不写错角色；
- 世界回写失败不阻断群聊回复。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from group_runtime.models import (  # noqa: E402
    GroupEvent,
    Participant,
    RoomState,
    new_event_id,
    now_ts,
)
from group_runtime.room_store import GroupStore  # noqa: E402
from group_runtime.runtime import GroupRuntime  # noqa: E402
from world import ledger, service  # noqa: E402

UID = 7301


def _make_rt(members: list[str]) -> GroupRuntime:
    store = GroupStore()
    room = RoomState(
        room_id="g_wave3",
        user_id=UID,
        name="测试群",
        members=members,
        created_at=now_ts(),
    )
    store.upsert_room(room)
    rt = GroupRuntime(user_id=UID, state=room, store=store, llm=None)
    rt.participants = [
        Participant(character_id=m, private_scope=f"character:{UID}:{m}") for m in members
    ]
    rt._load_static()
    return rt


def _ledger_events(character_id: str) -> list[dict[str, Any]]:
    return [e.as_dict() for e in ledger.recent_events(UID, character_id, limit=50)]


def _user_event(text: str, mentions: tuple[str, ...] = ()) -> GroupEvent:
    return GroupEvent(
        id=new_event_id(),
        room_id="g_wave3",
        ts=now_ts(),
        sender_id=f"user:{UID}",
        text=text,
        mentions=mentions,
    )


def test_group_user_message_writes_to_all_members_ledger() -> None:
    """未 @ 时：用户消息落到全体成员账本；角色发言落到发言人自己账本。"""
    rt = _make_rt(["shisi", "alan"])
    trigger = _user_event("今天下班一起去吃饭吧")

    rt._write_world(trigger, None)

    for cid in ("shisi", "alan"):
        events = _ledger_events(cid)
        user_events = [e for e in events if e["source"] == "user"]
        assert user_events, f"成员 {cid} 账本缺用户消息"
        evt = user_events[-1]
        assert evt["room_id"] == "g_wave3"
        assert evt["character_id"] == cid
        assert f"user:{UID}" in evt["witnesses"]
        assert "今天下班一起去吃饭吧" in evt["cause"]

    # 角色发言：只回写发言人自己的账本
    speech = GroupEvent(
        id=new_event_id(),
        room_id="g_wave3",
        ts=now_ts(),
        sender_id="character:alan",
        text="我都行，你们定",
    )
    rt._write_world(speech, None)

    alan_events = _ledger_events("alan")
    alan_speech = [e for e in alan_events if e["action"] == "群聊发言"]
    assert alan_speech, "alan 发言未回写到自己账本"
    assert alan_speech[-1]["character_id"] == "alan"
    shisi_events = _ledger_events("shisi")
    assert not [e for e in shisi_events if e["action"] == "群聊发言"], "不应串写到 shisi 账本"


def test_group_world_writeback_idempotent_by_turn_id() -> None:
    """同一事件重复回写：账本不重复落账（turn_id 幂等去重）。"""
    rt = _make_rt(["shisi"])
    trigger = _user_event("晚上有什么安排")

    rt._write_world(trigger, None)
    rt._write_world(trigger, None)

    events = _ledger_events("shisi")
    user_events = [e for e in events if e["source"] == "user"]
    assert len(user_events) == 1, "重复回写产生了重复账本事件"
    assert ledger.find_by_turn(UID, "shisi", trigger.id) is not None


def test_group_world_writeback_skips_unknown_member() -> None:
    """@ 了不在群内的角色 / 空角色：安全跳过，不写错角色。"""
    rt = _make_rt(["shisi"])
    ghost = _user_event("@ghost 你觉得呢", mentions=("ghost",))
    rt._write_world(ghost, None)

    assert _ledger_events("ghost") == []
    assert _ledger_events("shisi") == []

    # 服务层空角色直接拒绝（安全降级），不写空角色账本
    try:
        service.apply_user_message(UID, "", "不该写入", turn_id="bad-turn")
        raise AssertionError("空角色应拒绝写入")
    except ValueError:
        pass


def test_group_world_failure_does_not_block_reply(monkeypatch) -> None:
    """世界回写抛异常时：群聊回复链路不被阻断。"""
    rt = _make_rt(["shisi"])
    trigger = _user_event("在吗")

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("world db down")

    monkeypatch.setattr(service, "apply_user_message", _boom)
    # 不抛异常即通过
    rt._write_world(trigger, None)

    monkeypatch.setattr(service, "apply_group_speech", _boom)
    speech = GroupEvent(
        id=new_event_id(),
        room_id="g_wave3",
        ts=now_ts(),
        sender_id="character:shisi",
        text="在的",
    )
    rt._write_world(speech, None)
