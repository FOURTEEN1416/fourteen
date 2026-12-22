"""种子角色与种子群验收（P0-2 角色种子 + P1-3 群种子）。

覆盖：
- 角色卡目录扫描：``/characters`` 列出 default/alan/xiaoman 三个，alan / xiaoman
  可直接开聊（``GET /chat/{cid}/thread`` 返回 200）；
- 种子群幂等 ensure：两个种子群落库，member_ids / member_count 为真实存储值，
  每个群至少有一条真实历史事件；重复请求不重复建群；
- 群聊 SSE 跑通一次：simulate 流 ack → done 收尾。

纪律：离线、不写 data/（conftest 已把 AGF_GROUP_DB / AGF_APP_V1_DB 指到 tmp）；
编排器用桩，不打真实 LLM；角色卡与可见名单走真实目录扫描，不打桩。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.database import init_db
from group_runtime import service as group_service

# ── 桩件 ──────────────────────────────────────────────────────


class _FakeLLM:
    """确定性假模型：固定回复，不触网。"""

    async def chat(self, *, query: str = "", system_prompt: str = "",
                   messages: list | None = None, **_kw: Any) -> str:
        return "嗯。"

    async def chat_stream(self, *, query: str = "", system_prompt: str = "",
                          messages: list | None = None, **_kw: Any):
        for ch in "嗯。":
            yield ch


class _FakeOrch:
    """测试编排器：只挂假 LLM，不接真实记忆库。"""

    def __init__(self) -> None:
        self.components: dict[str, Any] = {"llm": _FakeLLM()}

    async def process_message(self, query: str, session_id: str = "",
                              message_type: str = "text", character_id: str = "default",
                              user_id: int | None = None, attachments=None, **_kw: Any) -> dict:
        return {"reply": "嗯。", "emotion": None}

    def process_message_stream(self, query: str, session_id: str = "",
                               message_type: str = "text", character_id: str = "default",
                               user_id: int | None = None, attachments=None, **_kw: Any):
        async def _gen():
            yield {"type": "token", "content": "嗯"}
            yield {"type": "done", "reply": "嗯。", "emotion": None}

        return _gen()


# ── 公共夹具与辅助 ───────────────────────────────────────────


@pytest.fixture
async def client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def stubbed_orch(monkeypatch: pytest.MonkeyPatch) -> _FakeOrch:
    """只桩编排器；角色卡 / 可见名单保持真实目录扫描，不走假卡。"""
    from api.deps import deps as core_deps

    fake = _FakeOrch()
    monkeypatch.setattr(core_deps, "orch", fake)
    return fake


@pytest.fixture(autouse=True)
def _reset_group_llm() -> None:
    group_service.set_llm_for_tests(None)
    yield
    group_service.set_llm_for_tests(None)


# 2026-12-15：不再用 APP_CAST_ONLY 夹具补班底。
# visible_character_ids 已修好「system 卡被 card_owner_key 归一成空串而误过滤」，
# 未配置 APP_CAST_ONLY 时也应当直接列出 default/alan/xiaoman + 账号自建角色。


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    payload = {
        "email": f"seed_{tag}@example.com",
        "username": f"seed_{tag}",
        "password": "Passw0rd!123",
        "display_name": f"s{tag}",
    }
    r = await client.post("/api/auth/register", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


async def _consented(client: httpx.AsyncClient) -> dict[str, Any]:
    reg = await _register(client)
    boot = await client.get("/api/app/v1/bootstrap", headers=_auth(reg["access_token"]))
    assert boot.status_code == 200, boot.text
    version = boot.json()["agreement_version"]
    consent = await client.post(
        "/api/app/v1/me/consent",
        headers=_auth(reg["access_token"]),
        json={"agreement_version": version},
    )
    assert consent.status_code == 200, consent.text
    return reg


def _parse_sse(body: str) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    endings: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            payload = line[len("data:"):].strip()
            if payload == "[DONE]":
                endings.append("[DONE]")
                continue
            try:
                events.append(json.loads(payload))
            except json.JSONDecodeError:
                continue
    return events, endings


# ── 1. 种子角色：目录扫描列出三个，alan / xiaoman 可直接开聊 ──


async def test_seed_characters_listed(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.get("/api/app/v1/characters", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    ids = [c["id"] for c in body]
    # 历史班底 + W9 默认三角色（学术导师 / 学习提醒 / 通用搭子）均应可见。
    assert set(ids) >= {
        "default", "alan", "xiaoman",
        "academic_mentor", "study_reminder", "companion",
    }

    by_id = {c["id"]: c for c in body}
    alan = by_id["alan"]
    assert alan["name"] == "阿岚"
    assert alan["relationship"] == "室友"
    assert alan["avatar_url"].endswith("/static/characters/alan/avatar.jpg")
    assert str(alan["tagline"] or "").strip()

    xiaoman = by_id["xiaoman"]
    assert xiaoman["name"] == "小满"
    assert xiaoman["relationship"] == "学妹"
    assert xiaoman["avatar_url"].endswith("/static/characters/xiaoman/avatar.jpg")
    assert str(xiaoman["tagline"] or "").strip()


async def test_seed_character_thread_openable(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    reg = await _register(client)
    token = _auth(reg["access_token"])
    for cid in ("alan", "xiaoman"):
        r = await client.get(f"/api/app/v1/chat/{cid}/thread", headers=token)
        assert r.status_code == 200, f"{cid} thread: {r.text}"
        body = r.json()
        assert isinstance(body["messages"], list)


async def test_seed_character_detail_card_fields(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.get("/api/app/v1/characters/alan", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    card = r.json()["card"]
    assert card["id"] == "alan"
    assert card["name"] == "阿岚"
    # 卡内保存的是素材相对路径；HTTP 列表投影再拼成 /static/... 绝对 URL。
    assert card["avatar_url"] == "assets/characters/alan/avatar.jpg"
    assert str(card.get("description") or "").strip()
    assert str(card.get("persona") or card.get("description") or "").strip()


# ── 2. 种子群：落库成员 / 计数 / 历史事件，幂等不重复建 ──


async def test_seed_groups_persisted_with_members_and_history(
    client: httpx.AsyncClient,
) -> None:
    reg = await _consented(client)
    token = _auth(reg["access_token"])

    r = await client.get("/api/app/v1/groups", headers=token)
    assert r.status_code == 200, r.text
    groups = r.json()["groups"]
    assert len(groups) == 2

    by_name = {g["name"]: g for g in groups}
    dinner = by_name["周五晚饭局"]
    assert dinner["member_ids"] == ["default", "alan", "xiaoman"]
    assert dinner["member_count"] == 3

    library = by_name["图书馆搭子"]
    assert library["member_ids"] == ["default", "xiaoman"]
    assert library["member_count"] == 2

    # 每个群至少一条真实历史事件（建群系统事件），成员落在事件文本里。
    for room in groups:
        tr = await client.get(f"/api/app/v1/groups/{room['room_id']}/transcript", headers=token)
        assert tr.status_code == 200, tr.text
        events = tr.json()["events"]
        assert len(events) >= 1
        assert events[0]["text"]


async def test_seed_groups_idempotent(client: httpx.AsyncClient) -> None:
    reg = await _consented(client)
    token = _auth(reg["access_token"])

    r1 = await client.get("/api/app/v1/groups", headers=token)
    first = {g["room_id"]: g for g in r1.json()["groups"]}
    assert len(first) == 2

    # 重复拉取：房间 id 稳定，不产生重复群。
    r2 = await client.get("/api/app/v1/groups", headers=token)
    second = {g["room_id"]: g for g in r2.json()["groups"]}
    assert set(second) == set(first)
    for room_id, room in second.items():
        assert room["member_ids"] == first[room_id]["member_ids"]
        assert room["member_count"] == first[room_id]["member_count"]


async def test_bootstrap_exposes_seed_characters_and_groups(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.get("/api/app/v1/bootstrap", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    body = r.json()

    char_ids = [c["id"] for c in body["characters"]]
    assert set(char_ids) >= {
        "default", "alan", "xiaoman",
        "academic_mentor", "study_reminder", "companion",
    }

    groups = {g["name"]: g for g in body["groups"]}
    assert set(groups) == {"周五晚饭局", "图书馆搭子"}
    assert groups["周五晚饭局"]["member_ids"] == ["default", "alan", "xiaoman"]
    assert groups["图书馆搭子"]["member_ids"] == ["default", "xiaoman"]


# ── 3. 群聊 SSE：种子群 simulate 流跑通一次 ──


async def test_seed_group_sse_runs_once(client: httpx.AsyncClient) -> None:
    reg = await _consented(client)
    token = _auth(reg["access_token"])
    group_service.set_llm_for_tests(_FakeLLM())

    rooms = (await client.get("/api/app/v1/groups", headers=token)).json()["groups"]
    dinner = next(g for g in rooms if g["name"] == "周五晚饭局")

    r = await client.post(
        f"/api/app/v1/groups/{dinner['room_id']}/simulate",
        headers=token,
        json={"rounds": 1, "seed_text": "周五晚饭吃什么"},
    )
    assert r.status_code == 200, r.text
    events, endings = _parse_sse(r.text)
    assert any(e["type"] == "ack" for e in events)
    assert any(e["type"] == "done" for e in events)
    assert endings == ["[DONE]"]

    # 发言事件已落进群历史。
    tr = await client.get(
        f"/api/app/v1/groups/{dinner['room_id']}/transcript", headers=token
    )
    assert tr.status_code == 200
    assert len(tr.json()["events"]) >= 1


def test_visible_cast_includes_system_and_own_without_cast_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """未配置 APP_CAST_ONLY 时：系统班底 + 本账号自建角色可见，别人的/公共模板不出现。"""
    from types import SimpleNamespace

    from api.app_v1 import deps as app_deps
    from api.routers import character_routes

    monkeypatch.delenv("APP_CAST_ONLY", raising=False)
    (tmp_path / "alan.json").write_text(
        json.dumps({"id": "alan", "name": "阿岚", "user_id": "system"}), encoding="utf-8"
    )
    (tmp_path / "mine.json").write_text(
        json.dumps({"id": "mine1", "name": "小夏", "user_id": "77"}), encoding="utf-8"
    )
    (tmp_path / "other.json").write_text(
        json.dumps({"id": "other1", "name": "别人的", "user_id": "88"}), encoding="utf-8"
    )
    (tmp_path / "legacy.json").write_text(
        json.dumps({"id": "legacy1", "name": "公共模板", "user_id": "default"}), encoding="utf-8"
    )
    monkeypatch.setattr(character_routes, "_get_characters_dir", lambda: tmp_path)
    ids = app_deps.visible_character_ids(SimpleNamespace(id=77, role="viewer"))
    assert ids == ["default", "alan", "mine1"], ids
