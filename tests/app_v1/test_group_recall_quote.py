"""多人聊天：引用回复 & 消息撤回（P0-1 / P0-2）。

口径：不是「有字段就算通」，而是四段全部成立——
App 发得出去 → 后端收得到 → 落库真的带上 → 下一次回复/历史真的用上。

* 引用：``reply_to`` 落库；下次生成时 query 里必须出现被引那句原话（否则模型接不住）；
* 撤回：只认自己发的；清正文 + 留墓碑；重复撤回 / 撤别人的一律 404；
* 老库：1.2.0 建出来的 event 表没有 ``recalled_at``，升级后必须自动补列。

全部离线：假模型 + tmp 库，不连真实 LLM、不写 data/。
"""

from __future__ import annotations

import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pytest  # noqa: E402

from api.app_v1 import API_PREFIX  # noqa: E402
from group_runtime import room_store, service  # noqa: E402
from group_runtime.models import GroupEvent, new_event_id, now_ts  # noqa: E402

MEMBERS = ["default", "alan", "xiaoman"]


class FakeLLM:
    """按脚本回放，记录 query（我们要断言引用原话进了 query）。"""

    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies = list(replies or ["行吧"])
        self.calls: list[dict[str, Any]] = []

    async def chat(self, *, query: str = "", system_prompt: str = "",
                   messages: list | None = None, **_kw: Any) -> str:
        self.calls.append({"query": query, "system_prompt": system_prompt})
        return self.replies.pop(0) if self.replies else "…"

    async def chat_stream(self, *, query: str = "", system_prompt: str = "",
                          messages: list | None = None, **_kw: Any):
        for ch in await self.chat(query=query, system_prompt=system_prompt, messages=messages):
            yield ch


@pytest.fixture(autouse=True)
def _isolate_llm():
    service.set_llm_for_tests(None)
    yield
    service.set_llm_for_tests(None)


@pytest.fixture(autouse=True)
def _fix_seed_roster(monkeypatch: pytest.MonkeyPatch):
    """产品固定班底（十四/阿岚/小满）靠这个开关才在可见名单里，否则建群 404。"""
    monkeypatch.setenv("APP_CAST_ONLY", "default,alan,xiaoman")
    yield


# ── 1. 存储层：墓碑 + 老库迁移 ────────────────────────────────


def _store(tmp_path: Path) -> room_store.GroupStore:
    return room_store.GroupStore(tmp_path / "rooms.sqlite3")


def _seed(store: room_store.GroupStore, uid: int, room_id: str, sender: str, text: str) -> GroupEvent:
    evt = GroupEvent(
        id=new_event_id(),
        room_id=room_id,
        ts=now_ts(),
        sender_id=sender,
        text=text,
    )
    store.append_event(uid, evt)
    return evt


def test_recall_clears_text_and_keeps_tombstone(tmp_path: Path) -> None:
    store = _store(tmp_path)
    evt = _seed(store, 1, "g1", "user:1", "周末去吃那家新开的")
    ts = now_ts() + 5

    assert store.recall_event(1, "g1", evt.id, ts) is True

    rows = store.load_events(1, "g1")
    got = next(e for e in rows if e.id == evt.id)
    assert got.text == ""                     # 正文真的清了
    assert got.recalled_at == ts              # 墓碑在
    assert got.sender_id == "user:1"          # 归属没丢，客户端才能渲染「你撤回了一条消息」
    assert got.as_dict()["recalled_at"] == ts  # 投影给 App 的字段同口径


def test_recall_rejects_others_message_and_double_recall(tmp_path: Path) -> None:
    store = _store(tmp_path)
    mine = _seed(store, 1, "g1", "user:1", "我先到了")
    hers = _seed(store, 1, "g1", "character:alan", "嗯")

    # 别人的（角色说的）撤不掉
    assert store.recall_event(1, "g1", hers.id, now_ts()) is False
    # 自己的撤一次就行，第二次 False（不重复打墓碑）
    assert store.recall_event(1, "g1", mine.id, now_ts()) is True
    assert store.recall_event(1, "g1", mine.id, now_ts()) is False
    # 别人的用户撤不了我的
    assert store.recall_event(2, "g1", mine.id, now_ts()) is False


def test_legacy_db_without_recalled_at_gets_migrated(tmp_path: Path) -> None:
    """1.2.0 的库没有 recalled_at 列，升级后开库必须自动补上，且老数据能读。"""
    path = tmp_path / "rooms.sqlite3"
    legacy = sqlite3.connect(str(path))
    legacy.executescript(
        """
        CREATE TABLE event (
            id TEXT NOT NULL, user_id INTEGER NOT NULL, room_id TEXT NOT NULL,
            ts INTEGER NOT NULL, sender_id TEXT NOT NULL, text TEXT NOT NULL,
            mentions TEXT NOT NULL DEFAULT '[]', reply_to TEXT,
            visibility TEXT NOT NULL DEFAULT 'group', impulse REAL,
            PRIMARY KEY (user_id, id)
        );
        """
    )
    legacy.execute(
        "INSERT INTO event (id, user_id, room_id, ts, sender_id, text, mentions)"
        " VALUES ('old1', 7, 'g9', 1700000000, 'user:7', '老消息', '[]')"
    )
    legacy.commit()
    legacy.close()

    store = room_store.GroupStore(path)   # 开库即迁移
    old = store.get_event(7, "g9", "old1")   # 任何一次真实读写都会触发迁移
    cols = {
        row[1]
        for row in sqlite3.connect(str(path)).execute("PRAGMA table_info(event)").fetchall()
    }
    assert "recalled_at" in cols
    assert old is not None and old.text == "老消息" and old.recalled_at is None
    # 迁移后仍可正常撤回
    assert store.recall_event(7, "g9", "old1", now_ts()) is True


def test_get_event_reads_outside_recent_window(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old = _seed(store, 1, "g1", "character:alan", "我明天要出差")
    for i in range(5):
        _seed(store, 1, "g1", "user:1", f"闲聊{i}")
    assert store.get_event(1, "g1", old.id).text == "我明天要出差"
    assert store.get_event(1, "g1", "nope") is None


# ── 2. 引用：真的进了下一次生成的 query ───────────────────────


async def test_quote_reaches_llm_query() -> None:
    first = FakeLLM(["我明天不走"])
    service.set_llm_for_tests(first)
    room = await service.create_room(1, "她们", list(MEMBERS))
    rid = room["room_id"]

    quoted = [e async for e in service.stream_from_user(1, rid, "@alan 明天不是要出差吗", mentions=["alan"])]
    assert any(e["type"] == "done" for e in quoted), quoted

    transcript = service.transcript(1, rid, limit=50)
    target = next(
        (e for e in transcript if str(e.get("sender_id", "")).startswith("character:")),
        None,
    )
    assert target is not None, transcript

    second = FakeLLM(["改到下周了"])
    service.set_llm_for_tests(second)
    events = [
        e
        async for e in service.stream_from_user(
            1, rid, "那你刚才说的还算吗", client_msg_id="q1", reply_to=str(target["id"])
        )
    ]

    # 落库：引用关系必须记上
    mine = [e for e in service.transcript(1, rid, limit=50) if e.get("reply_to")]
    assert any(str(e["reply_to"]) == str(target["id"]) for e in mine), mine
    assert any(e["type"] in {"speech_start", "silence"} for e in events), events

    # 真进了生成输入：被引原话出现在 query 里
    assert second.calls, events
    assert str(target["text"])[:6] in second.calls[-1]["query"]


async def test_quote_wording_mentions_original_line() -> None:
    """直接测 prompt 组装：被引那句原话必须出现在 query 里。"""
    from group_runtime import compose
    from group_runtime.models import Consideration, Participant

    quoted = GroupEvent(
        id="e_old", room_id="g1", ts=now_ts(), sender_id="character:alan",
        text="我明天要出差", mentions=(),
    )
    trigger = GroupEvent(
        id="e_new", room_id="g1", ts=now_ts() + 1, sender_id="user:1",
        text="那晚饭还吃吗", mentions=(), reply_to="e_old",
    )
    _, query = compose.build_prompt(
        user_id=1,
        room_id="g1",
        participant=Participant(character_id="alan", private_scope="character:1:alan", relations={}),
        members=["alan"],
        name_map={"alan": "阿岚"},
        cards={},
        events=[quoted, trigger],
        trigger=trigger,
        consideration=Consideration(
            character_id="alan", impulse=1.0, parts={}, decided="speak", reason="t"
        ),
        quoted=quoted,
    )
    assert "我明天要出差" in query
    assert "晚饭还吃吗" in query
    assert "引" in query


# ── 3. HTTP 全链：发→落库→撤回 ────────────────────────────────


async def _client() -> httpx.AsyncClient:
    from api.app_factory import create_api_app
    from api.database import init_db

    await init_db()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_api_app()), base_url="http://test"
    )


async def _headers(c: httpx.AsyncClient, tag: str) -> dict[str, str]:
    from api.consent import CURRENT_AGREEMENT_VERSION

    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"{tag}@example.com",
            "username": tag,
            "password": "Passw0rd!123",
            "display_name": tag,
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


def test_group_recall_endpoint_end_to_end() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _headers(c, f"gq_{tag}")

            created = await c.post(
                f"{API_PREFIX}/groups",
                headers=h,
                json={"name": "周末晚饭局", "member_ids": MEMBERS},
            )
            assert created.status_code == 200, created.text
            rid = created.json()["room_id"]

            sent = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers=h,
                json={"client_msg_id": f"q-{tag}", "text": "我先到了", "mentions": []},
            )
            assert sent.status_code == 200, sent.text
            first_id = None
            for line in sent.text.splitlines():
                if line.startswith("data: ") and "ack" in line:
                    import json as _json

                    first_id = _json.loads(line[6:]).get("event_id")
                    break
            assert first_id, sent.text

            # 引用它：reply_to 必须原样落库
            body = (
                f'{{"client_msg_id":"q2-{tag}","text":"你到哪了","mentions":[],'
                f'"reply_to":"{first_id}"}}'
            )
            quoted = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages",
                headers={**h, "Content-Type": "application/json"},
                content=body.encode(),
            )
            assert quoted.status_code == 200, quoted.text

            hist = await c.get(f"{API_PREFIX}/groups/{rid}/transcript", headers=h)
            assert hist.status_code == 200, hist.text
            events = hist.json()["events"]
            assert any(str(e.get("reply_to") or "") == first_id for e in events), events

            # 撤回自己的第一条
            rc = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages/{first_id}/recall", headers=h
            )
            assert rc.status_code == 200, rc.text
            assert rc.json()["recalled_at"] > 0

            hist2 = await c.get(f"{API_PREFIX}/groups/{rid}/transcript", headers=h)
            tomb = next(e for e in hist2.json()["events"] if e["id"] == first_id)
            assert tomb["text"] == ""
            assert tomb["recalled_at"]

            # 再撤一次 / 撤别人的：都 404，不泄露存在性
            again = await c.post(
                f"{API_PREFIX}/groups/{rid}/messages/{first_id}/recall", headers=h
            )
            assert again.status_code == 404, again.text
            other = next(
                (e for e in hist2.json()["events"] if e["sender_id"].startswith("character:")),
                None,
            )
            if other is not None:
                bad = await c.post(
                    f"{API_PREFIX}/groups/{rid}/messages/{other['id']}/recall", headers=h
                )
                assert bad.status_code == 404, bad.text

    import asyncio

    asyncio.run(_run())
