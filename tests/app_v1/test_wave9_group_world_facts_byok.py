"""Wave9 对抗审计补全验证（D3 / D4·B18 / D1）。

口径更正：群聊世界账本回写**早已完整实现**，owner 在
``group_runtime/runtime.py``（``run()`` 261 行回写触发事件、430 行回写角色发言；
``_write_world`` 194–241 行按发言人 character_id 隔离、``find_by_turn`` 幂等）。
本文件不新增任何 world.service 写入调用，只验证现有链路落账正确：

- D3：用户触发消息落到在场成员账本；角色发言只落发言人账本；turn_id 幂等；跨用户隔离；
- D4(B18)：存量 ``user_facts.character_id`` 保守回填——可唯一归属的绑定角色，
  来源不明共享事实保持 ``''`` 共享可见，第二遍 0 行更新；
- D1：BYOK 两用户交替并发取网关实例，base_url / api_key 各自一致、实例隔离、
  密钥不串；A 换 key 并 invalidate 后拿到新实例，B 不受影响。

全部离线：不打真实外网、不碰 ``data/`` 真实库（世界账本走 ``AGF_WORLD_DB`` 沙箱，
事实库走 tmp_path 独立 sqlite）。
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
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
from llm_provider import (  # noqa: E402
    invalidate_user_llm,
    select_request_llm,
)
from shisi.memory.legacy.structured_memory import StructuredMemory  # noqa: E402
from world import ledger  # noqa: E402

UID_A = 9101
UID_B = 9102
MEMBERS = ["shisi", "alan"]
ROOM = "g_wave9"


def _ledger_events(uid: int, character_id: str | None = None) -> list[dict[str, Any]]:
    return [e.as_dict() for e in ledger.recent_events(uid, character_id, limit=50)]


def _make_rt(members: list[str]) -> GroupRuntime:
    store = GroupStore()
    room = RoomState(
        room_id=ROOM,
        user_id=UID_A,
        name="Wave9 测试群",
        members=members,
        created_at=now_ts(),
    )
    store.upsert_room(room)
    rt = GroupRuntime(user_id=UID_A, state=room, store=store, llm=None)
    rt.participants = [
        Participant(character_id=m, private_scope=f"character:{UID_A}:{m}") for m in members
    ]
    rt._load_static()
    return rt


def _user_event(text: str, mentions: tuple[str, ...] = ()) -> GroupEvent:
    return GroupEvent(
        id=new_event_id(),
        room_id=ROOM,
        ts=now_ts(),
        sender_id=f"user:{UID_A}",
        text=text,
        mentions=mentions,
    )


# ── D3 群聊世界账本回写（验证现有 group_runtime/runtime.py 链路）─────────────


def test_group_trigger_user_message_writes_member_ledgers() -> None:
    """用户群发言：未 @ 时落到全体在场成员账本，事件带 room_id 与角色归属。"""
    rt = _make_rt(MEMBERS)
    trigger = _user_event("今晚下班一起去吃饭吧")

    rt._write_world(trigger, None)

    for cid in MEMBERS:
        events = [e for e in _ledger_events(UID_A, cid) if e["source"] == "user"]
        assert events, f"成员 {cid} 账本缺用户触发消息"
        evt = events[-1]
        assert evt["room_id"] == ROOM
        assert evt["character_id"] == cid
        assert f"user:{UID_A}" in evt["witnesses"]
        assert "今晚下班一起去吃饭吧" in evt["cause"]


def test_group_character_speech_writes_speaker_ledger_only() -> None:
    """角色发言：只回写发言人自己的账本，不串写其他角色。"""
    rt = _make_rt(MEMBERS)
    speech = GroupEvent(
        id=new_event_id(),
        room_id=ROOM,
        ts=now_ts(),
        sender_id="character:alan",
        text="我都行，你们定",
    )

    rt._write_world(speech, None)

    alan_events = [e for e in _ledger_events(UID_A, "alan") if e["action"] == "群聊发言"]
    assert alan_events, "alan 发言未回写到自己账本"
    assert alan_events[-1]["character_id"] == "alan"

    shisi_events = [e for e in _ledger_events(UID_A, "shisi") if e["action"] == "群聊发言"]
    assert not shisi_events, "不应串写到 shisi 账本"


def test_group_world_writeback_idempotent_by_turn_id() -> None:
    """同一事件重复回写：账本不重复落账（turn_id 幂等去重）。"""
    rt = _make_rt(MEMBERS)
    trigger = _user_event("晚上有什么安排")

    rt._write_world(trigger, None)
    rt._write_world(trigger, None)

    for cid in MEMBERS:
        user_events = [e for e in _ledger_events(UID_A, cid) if e["source"] == "user"]
        assert len(user_events) == 1, "重复回写产生了重复账本事件"
    assert ledger.find_by_turn(UID_A, "shisi", trigger.id) is not None


def test_group_world_events_isolated_across_users() -> None:
    """群世界事件按 user_id 隔离：另一用户账本查不到本群事件。"""
    rt = _make_rt(MEMBERS)
    trigger = _user_event("跨用户隔离校验")
    rt._write_world(trigger, None)

    other = _ledger_events(UID_B)
    assert not [e for e in other if e["room_id"] == ROOM], "跨用户串账本"


# ── D4(B18) 存量 user_facts.character_id 保守回填 �─────────────────────────


def _seed_facts(sm: StructuredMemory) -> dict[str, int]:
    a = sm.add_fact_receipt("对芒果过敏，不能碰", user_key="k-a")
    b = sm.add_fact_receipt("周末常去骑行和爬山", user_key="k-b")
    shared = sm.add_fact_receipt("喜欢吃火锅和串串", user_key="k-s")
    return {"a": a["fact_id"], "b": b["fact_id"], "shared": shared["fact_id"]}


def test_backfill_binds_only_unambiguous_facts(tmp_path: Path) -> None:
    """可唯一推断的空串事实归各自角色；来源不明共享事实保持 '' 共享可见。"""
    sm = StructuredMemory(str(tmp_path / "facts.sqlite3"))
    ids = _seed_facts(sm)

    report = sm.backfill_facts_character_id(
        fact_character_map={ids["a"]: "charA", ids["b"]: "charB"},
    )

    assert report["bound"] == 2
    a_ids = {f["id"] for f in sm.get_facts(character_id="charA")}
    b_ids = {f["id"] for f in sm.get_facts(character_id="charB")}
    assert ids["a"] in a_ids
    assert ids["b"] in b_ids
    # 不串写：B 专属事实不出现在 A 画像
    assert ids["b"] not in a_ids
    # 共享事实仍对两个角色可见（保持 ''，未被误绑）
    assert ids["shared"] in a_ids
    assert ids["shared"] in b_ids

    shared_row = next(
        r for r in sm._conn().__enter__().execute(  # noqa: SLF001
            "SELECT character_id FROM user_facts WHERE id = ?", (ids["shared"],)
        )
    )
    assert shared_row["character_id"] == ""


def test_backfill_is_idempotent_second_run_zero_update(tmp_path: Path) -> None:
    """第二遍回填 0 行更新；已归属行不被改写。"""
    sm = StructuredMemory(str(tmp_path / "facts2.sqlite3"))
    ids = _seed_facts(sm)

    first = sm.backfill_facts_character_id(
        fact_character_map={ids["a"]: "charA", ids["b"]: "charB"},
    )
    second = sm.backfill_facts_character_id(
        fact_character_map={ids["a"]: "charA", ids["b"]: "charB"},
    )

    assert first["bound"] == 2
    assert second["bound"] == 0
    a_ids = {f["id"] for f in sm.get_facts(character_id="charA")}
    assert ids["a"] in a_ids


def test_backfill_conflicting_session_mapping_stays_shared(tmp_path: Path) -> None:
    """同一事实被两处会话映射到不同角色 → 冲突，保持 '' 不绑。"""
    sm = StructuredMemory(str(tmp_path / "facts3.sqlite3"))
    ids = _seed_facts(sm)

    report = sm.backfill_facts_character_id(
        session_fact_map={"s1": [ids["a"]], "s2": [ids["a"]]},
        session_character_map={"s1": "charA", "s2": "charB"},
    )

    assert report["bound"] == 0
    row = next(
        r for r in sm._conn().__enter__().execute(  # noqa: SLF001
            "SELECT character_id FROM user_facts WHERE id = ?", (ids["a"],)
        )
    )
    assert row["character_id"] == ""


# ── D1 BYOK 双用户并发隔离探针 ───────────────────────────────────────────


def _byok_config(base: str, key: str, model: str) -> dict[str, Any]:
    return {"provider": "custom", "api_key": key, "api_base": base, "model": model}


def _reset_user_gateways() -> None:
    import llm_provider

    llm_provider._user_gateways.clear()  # noqa: SLF001


def test_byok_two_users_concurrent_isolation(monkeypatch: Any) -> None:
    """交替并发 20 次取网关：实例隔离，base_url / api_key 各自一致，密钥不串。"""
    # 离线探针：跳过真实 DNS 解析的公网地址护栏（隔离断言不依赖 URL 可达性）。
    import tools.url_guard as url_guard

    monkeypatch.setattr(url_guard, "assert_public_http_url", lambda _url: None)
    _reset_user_gateways()
    cfg_a = _byok_config("https://a.example/v1", "sk-aaaa1111", "model-a")
    cfg_b = _byok_config("https://b.example/v1", "sk-bbbb2222", "model-b")

    results: dict[int, list[Any]] = {UID_A: [], UID_B: []}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for i in range(20):
            uid = UID_A if i % 2 == 0 else UID_B
            cfg = cfg_a if uid == UID_A else cfg_b
            futures.append(pool.submit(select_request_llm, None, uid, cfg))
        for fut in futures:
            target = fut.result()
            results[UID_A if target.api_base == cfg_a["api_base"] else UID_B].append(target)

    for target in results[UID_A]:
        assert target.api_base == "https://a.example/v1"
        assert target.api_key == "sk-aaaa1111"
    for target in results[UID_B]:
        assert target.api_base == "https://b.example/v1"
        assert target.api_key == "sk-bbbb2222"

    # 实例隔离：两用户后端不是同一对象；B 后端绝不持有 A 的 key
    assert results[UID_A][0] is not results[UID_B][0]
    for target in results[UID_B]:
        assert "sk-aaaa1111" not in (target.api_key or "")


def test_byok_key_rotation_invalidate_keeps_other_user_isolated(monkeypatch: Any) -> None:
    """A 更新 key 并 invalidate 后拿到新实例；B 缓存与配置不受影响。"""
    import tools.url_guard as url_guard

    monkeypatch.setattr(url_guard, "assert_public_http_url", lambda _url: None)
    _reset_user_gateways()
    cfg_a1 = _byok_config("https://a.example/v1", "sk-aaaa-old", "model-a")
    cfg_b = _byok_config("https://b.example/v1", "sk-bbbb2222", "model-b")

    ta1 = select_request_llm(None, UID_A, cfg_a1)
    tb = select_request_llm(None, UID_B, cfg_b)

    cfg_a2 = _byok_config("https://a.example/v1", "sk-aaaa-new", "model-a")
    invalidate_user_llm(UID_A)
    ta2 = select_request_llm(None, UID_A, cfg_a2)

    assert ta2 is not ta1
    assert ta2.api_key == "sk-aaaa-new"

    tb2 = select_request_llm(None, UID_B, cfg_b)
    assert tb2 is tb
    assert tb2.api_key == "sk-bbbb2222"
