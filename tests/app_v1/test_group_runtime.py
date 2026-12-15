"""群聊运行时契约测试（04-group-runtime.md §6 验收）。

- 离线、不写 data/（AGF_GROUP_DB 已由 conftest 指向 tmp）。
- 无真实 LLM：set_llm_for_tests 注入假模型；memory_bridge 用桩模块。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from group_runtime import drive, service  # noqa: E402
from group_runtime.models import (  # noqa: E402
    GroupEvent,
    Participant,
    new_event_id,
    now_ts,
)

MEMBERS = ["shisi", "alan", "xiaoman"]


class FakeLLM:
    """确定性假模型：按脚本回放，记录 system_prompt。"""

    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies = list(replies or ["嗯。"])
        self.calls: list[dict[str, Any]] = []

    async def chat(self, *, query: str = "", system_prompt: str = "",
                   messages: list | None = None, **_kw: Any) -> str:
        self.calls.append({"query": query, "system_prompt": system_prompt})
        if not self.replies:
            return "…"
        return self.replies.pop(0)

    async def chat_stream(self, *, query: str = "", system_prompt: str = "",
                          messages: list | None = None, **_kw: Any):
        text = await self.chat(query=query, system_prompt=system_prompt, messages=messages)
        for ch in text:
            yield ch


class MemStub:
    """memory_bridge 桩：记录写入作用域，不碰真实记忆库。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def write_event_memory(self, user_id: int, event: Any, scope: str) -> None:
        self.calls.append({"user_id": user_id, "scope": scope, "text": getattr(event, "text", "")})

    def context_block(self, *args: Any, **kwargs: Any) -> str:
        return ""


@pytest.fixture(autouse=True)
def _isolate_llm(monkeypatch: pytest.MonkeyPatch):
    service.set_llm_for_tests(None)
    yield
    service.set_llm_for_tests(None)


async def _make_room(uid: int = 1, members: list[str] | None = None) -> dict[str, Any]:
    return await service.create_room(uid, "她们", list(members or MEMBERS))


async def _collect(stream: Any) -> list[dict[str, Any]]:
    return [evt async for evt in stream]


def _speakers(events: list[dict[str, Any]]) -> list[str]:
    return [e["character_id"] for e in events if e["type"] == "speech_end"]


# ── 1. 建群 / 摘要字段 ─────────────────────────────────────────


async def test_create_room_summary_fields() -> None:
    room = await _make_room()
    assert room["member_count"] == 3
    assert room["member_ids"] == MEMBERS
    assert room["avatar_stack"] == MEMBERS[:3]
    assert room["unread"] == 0
    assert room["last_event_ts"] > 0
    assert service.get_room(1, room["room_id"])["room_id"] == room["room_id"]
    assert service.get_room(1, "g_nope") is None


# ── 2. 用户随口一句：反死群兜底保证有人接，只出一人 ──────────────


async def test_plain_message_gets_one_reply() -> None:
    service.set_llm_for_tests(FakeLLM(["嗯。"]))
    room = await _make_room()
    events = await _collect(
        service.stream_from_user(1, room["room_id"], "周末吃什么", client_msg_id="c1")
    )
    types = [e["type"] for e in events]
    assert types[0] == "ack"

    # 反死群兜底：用户发言且文本非空，这一轮必须被接住——首个 speech_end 先于任何 silence；
    # 角色/系统触发的后续轮次才允许沉默（契约 §2：silence 仅适用于非用户触发）。
    first_speech_end = next(
        (i for i, e in enumerate(events) if e["type"] == "speech_end"), None
    )
    first_silence = next(
        (i for i, e in enumerate(events) if e["type"] == "silence"), None
    )
    assert first_speech_end is not None
    assert first_silence is None or first_speech_end < first_silence

    # 只允许一个人开口。
    speakers = _speakers(events)
    assert len(set(speakers)) == 1

    done = next(e for e in events if e["type"] == "done")
    assert done["spoke_total"] >= 1


# ── 3. 1 人说：被 @ 者开口，其余沉默 ──────────────────────────


async def test_single_speaker_one_round(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: n - 1)
    service.set_llm_for_tests(FakeLLM(["行吧。"]))
    room = await _make_room()
    events = await _collect(
        service.stream_from_user(1, room["room_id"], "@alan 周末去哪", mentions=["alan"])
    )
    speakers = _speakers(events)
    assert speakers == ["alan"]
    ends = [e for e in events if e["type"] == "speech_end"]
    # 群里与单聊共用同一套确定性风格引擎：0 标点、每人一句，所以「行吧。」落库为「行吧」。
    assert ends[0]["text"] == "行吧"
    assert ends[0]["mentions"] == []
    done = next(e for e in events if e["type"] == "done")
    assert done["spoke_total"] == 1


# ── 4. 两角色互相接话 ≥2 轮 ────────────────────────────────────


async def test_two_roles_chain_two_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: n - 1)
    service.set_llm_for_tests(FakeLLM(["走，@shisi", "@alan 行"]))
    room = await _make_room()
    events = await _collect(
        service.stream_from_user(1, room["room_id"], "@alan 出去走走", mentions=["alan"])
    )
    speakers = _speakers(events)
    assert speakers[:2] == ["alan", "shisi"]
    assert len(speakers) >= 2
    round_ends = [e for e in events if e["type"] == "round_end"]
    assert len(round_ends) >= 2


# ── 5. 被 @ 可以沉默；拒绝时留下 later_intent ──────────────────


def test_mention_can_decline_and_keep_later_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    # 固定随机数：decline 掷骰 0 → 必落在拒绝概率内
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: 0)
    p = Participant(character_id="alan", private_scope="character:1:alan", relations={})
    evt = GroupEvent(
        id=new_event_id(), room_id="g_x", ts=now_ts(),
        sender_id="user:1", text="@alan 你怎么看", mentions=("alan",),
    )
    ctx = drive.ConsiderContext(user_id=1, name_map={}, cards={}, memory_text="")
    c = asyncio.run(drive.consider(p, evt, ctx, now_ts()))
    assert c.decided == "decline"
    assert c.impulse >= drive.THRESHOLD
    assert p.later_intent  # 想接的话题被记下，留待后续兑现
    assert c.reason


# ── 6. cooldown 生效：同角色不能连续抢话 ──────────────────────


def test_cooldown_blocks_repeat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: 0)
    now = now_ts()
    p = Participant(
        character_id="alan", private_scope="character:1:alan", relations={},
        last_spoke_at=now, cooldown_until=now + 100,
    )
    evt = GroupEvent(
        id=new_event_id(), room_id="g_x", ts=now,
        sender_id="user:1", text="@alan", mentions=("alan",),
    )
    ctx = drive.ConsiderContext(
        user_id=1, name_map={}, cards={}, memory_text="",
        last_spoke_round={"alan": 1}, round_no=2,
    )
    c = asyncio.run(drive.consider(p, evt, ctx, now))
    assert c.decided == "silent"

    from group_runtime.runtime import GroupRuntime

    class _Stub:
        last_spoke_round = {"alan": 1}

    assert GroupRuntime._not_cooled(_Stub(), p, now, 2) is False  # type: ignore[arg-type]
    assert GroupRuntime._not_cooled(_Stub(), p, now + 101, 3) is True  # type: ignore[arg-type]


# ── 7. 记忆作用域：角色私有与群共享各自独立 ───────────────────


async def test_memory_scopes_distinct(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MemStub()
    monkeypatch.setitem(sys.modules, "memory_bridge", stub)
    # 测试内固定随机：decline 掷骰必不触发，只验记忆作用域接线
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: n - 1)
    service.set_llm_for_tests(FakeLLM(["走，@shisi", "@alan 行"]))
    room = await _make_room()
    await _collect(
        service.stream_from_user(1, room["room_id"], "@alan 出去走走", mentions=["alan"])
    )
    scopes = [c["scope"] for c in stub.calls]
    # 每次发言：角色私有一条 + 群共享一条
    group_scope = f"group:1:{room['room_id']}"
    assert group_scope in scopes
    char_scopes = [s for s in scopes if s.startswith("character:")]
    assert len(char_scopes) >= 2
    assert len(set(char_scopes)) == len(char_scopes)  # 不同角色各记各的
    for s in char_scopes:
        assert s != group_scope


# ── 8. consider.parts 可回放：分解与理由都在 ──────────────────


async def test_consider_parts_replayable() -> None:
    service.set_llm_for_tests(FakeLLM(["嗯。"]))
    room = await _make_room()
    events = await _collect(
        service.stream_from_user(1, room["room_id"], "@alan 说点啥", mentions=["alan"])
    )
    considers = [e for e in events if e["type"] == "consider"]
    assert considers, "至少有一轮 consider"
    from group_runtime.models import PART_WEIGHTS

    for c in considers:
        assert set(c["parts"].keys()) <= set(PART_WEIGHTS.keys())
        assert isinstance(c["impulse"], float)
        assert c["reason"]
        # impulse 可由 parts 加权复算
        recomputed = round(
            sum(PART_WEIGHTS[k] * c["parts"].get(k, 0.0) for k in PART_WEIGHTS), 1
        )
        assert abs(recomputed - c["impulse"]) <= 0.2


# ── 9. 源码无导演词 ───────────────────────────────────────────


def test_no_director_words_in_source() -> None:
    banned = ("pickRepliers", "select_speakers", "director", "assign_speaker")
    src_dir = ROOT / "group_runtime"
    for py in src_dir.glob("*.py"):
        text = py.read_text(encoding="utf-8")
        for word in banned:
            assert word not in text, f"{py.name} 出现禁用词 {word}"


# ── 10. transcript 分页 ────────────────────────────────────────


async def test_transcript_pagination() -> None:
    room = await _make_room()
    for i in range(5):
        await _collect(
            service.stream_from_user(1, room["room_id"], f"第 {i} 句")
        )
    all_events = service.transcript(1, room["room_id"])
    assert len(all_events) >= 5
    anchor = all_events[2]
    older = service.transcript(1, room["room_id"], before_id=anchor["id"])
    assert [e["id"] for e in older] == [e["id"] for e in all_events[:2]]
    assert all(e["id"] != anchor["id"] for e in older)
    # 新于锚点的事件不出现在旧页
    newer_ids = {e["id"] for e in all_events[3:]}
    assert not {e["id"] for e in older} & newer_ids


# ── 10b. 首条被 @ 消息必须有人接（D 组契约用例，稳定通过）────────


async def test_first_message_addressed_must_get_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: n - 1)
    service.set_llm_for_tests(FakeLLM(["嗯，行。"]))
    room = await _make_room()
    events = await _collect(
        service.stream_from_user(1, room["room_id"], "@shisi 今晚吃什么？", mentions=["shisi"])
    )
    speakers = _speakers(events)
    assert speakers, "首条被 @ 的消息必须至少有一人开口"
    assert speakers[0] == "shisi", "被 @ 的角色应当优先接话"


# ── 10c. 冷却只在发言后生效；从未发言者不受影响 ────────────────


def test_cooldown_only_after_speaking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: 0)
    now = now_ts()

    # 刚说过一轮：下一轮不能立刻再抢话
    talked = Participant(
        character_id="alan", private_scope="character:1:alan", relations={},
        last_spoke_at=now, cooldown_until=now + 100, spoke_count=1,
    )
    evt = GroupEvent(
        id=new_event_id(), room_id="g_x", ts=now,
        sender_id="user:1", text="@alan", mentions=("alan",),
    )
    ctx_talked = drive.ConsiderContext(
        user_id=1, name_map={}, cards={}, memory_text="",
        last_spoke_round={"alan": 1}, round_no=2,
    )
    c_talked = asyncio.run(drive.consider(talked, evt, ctx_talked, now))
    assert c_talked.decided == "silent"

    # 从未发言者：不被冷却误伤，被 @ 可以开口
    fresh = Participant(
        character_id="alan", private_scope="character:1:alan", relations={},
        spoke_count=0,
    )
    ctx_fresh = drive.ConsiderContext(
        user_id=1, name_map={}, cards={}, memory_text="", round_no=1,
    )
    c_fresh = asyncio.run(drive.consider(fresh, evt, ctx_fresh, now))
    assert c_fresh.decided != "silent"


# ── 11. 同一句连发 5 次，发言者顺序不完全相同（随机/状态起作用）─


async def test_same_sentence_order_varies(monkeypatch: pytest.MonkeyPatch) -> None:
    # 阈值降到低段，让 randomness/状态能拉开先后；真实阈值在生产路径不变
    monkeypatch.setattr(drive, "THRESHOLD", 5.0)
    import random as _random

    rng = _random.Random()
    # 每个房间独立种子，固定可复现地让随机分量影响先后
    monkeypatch.setattr(drive.secrets, "randbelow", lambda n: rng.randrange(n))
    service.set_llm_for_tests(FakeLLM(["嗯。"] * 20))
    seeds = [0, 3, 5, 7, 9]
    sequences: list[list[str]] = []
    for seed in seeds:
        rng.seed(seed)
        room = await _make_room()
        events = await _collect(
            service.stream_from_user(1, room["room_id"], "周末吃什么")
        )
        sequences.append(_speakers(events))
    first_winners = [seq[0] for seq in sequences if seq]
    assert len(set(first_winners)) >= 2, "随机与状态必须让发言顺序产生变化"
    # 五轮顺序不能完全雷同
    assert any(sequences[i] != sequences[0] for i in range(1, 5))
