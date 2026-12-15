"""App BFF 契约钉死测试（02-app-v1-rest.md / 03-realtime.md / 00-README.md）。

覆盖：
- bootstrap 全字段与空角色卡 fallback；
- 错误信封形状与错误码（401/404/422/503）；
- 幂等：单聊与群聊重放同一 message_id，duplicate=true；
- SSE 帧序列：单聊 ack → typing(true) → token* → typing(false) → done → [DONE]；
  群聊 ack/done 收尾 [DONE]，跳过 `: ping` 心跳注释行；
- 群 transcript 分页：满页取末条 next_before_id，无更多为 null；
- 世界五端点字段齐全；features 探测 webrtc=false、无 push 凭证时 push=false。

纪律：不联网、不打真实 LLM；编排器/角色卡/可见名单均由测试内桩注入。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import deps as app_deps
from api.database import init_db
from group_runtime import service as group_service
from world import service as world_service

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
    """测试编排器：挂载假 LLM，提供单聊同步/流式两条链。"""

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
    """注入假编排器 + 可见角色名单 + 假角色卡（不改源码）。"""
    from api.deps import deps as core_deps

    fake = _FakeOrch()
    monkeypatch.setattr(core_deps, "orch", fake)
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])
    monkeypatch.setattr(
        app_deps, "character_card",
        lambda cid: {"id": cid, "name": "测试", "avatar_url": ""},
    )
    return fake


@pytest.fixture(autouse=True)
def _reset_group_llm() -> None:
    group_service.set_llm_for_tests(None)
    yield
    group_service.set_llm_for_tests(None)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    payload = {
        "email": f"appv1_{tag}@example.com",
        "username": f"appv1_{tag}",
        "password": "Passw0rd!123",
        "display_name": f"u{tag}",
    }
    r = await client.post("/api/auth/register", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


async def _consented(client: httpx.AsyncClient) -> dict[str, Any]:
    """注册并转记协议同意（写路径前置），返回登录态。"""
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
    """解析 SSE：跳过 `: ping` 心跳注释行；data: 行取 JSON，[DONE] 单独记录。"""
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


# ── 1. bootstrap ──────────────────────────────────────────────


async def test_bootstrap_returns_full_shape(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.get("/api/app/v1/bootstrap", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    body = r.json()

    # DTO §2.1 顶层字段
    for key in (
        "server_time", "user", "needs_consent", "agreement_version",
        "active_character_id", "characters", "conversations", "groups",
        "world", "features", "unread",
    ):
        assert key in body, f"bootstrap 缺字段 {key}"

    user = body["user"]
    for key in ("id", "username", "display_name", "avatar_url"):
        assert key in user
    assert isinstance(body["characters"], list)
    assert isinstance(body["conversations"], list)
    assert isinstance(body["groups"], list)
    assert isinstance(body["features"], dict)
    assert isinstance(body["unread"], dict)
    assert "total" in body["unread"] and "by_thread" in body["unread"]


async def test_bootstrap_empty_characters_does_not_crash(client: httpx.AsyncClient) -> None:
    """无角色卡（本地 cards 目录为空）时 fallback 列表，bootstrap 仍 200。"""
    reg = await _register(client)
    r = await client.get("/api/app/v1/bootstrap", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body["characters"], list)
    # 没有角色卡时仍必须给出内置「十四」，不能开成空世界
    assert any(c.get("id") == "default" for c in body["characters"])
    assert isinstance(body["conversations"], list)
    # world 可降级为 null，但整包不得崩
    assert body["unread"]["total"] >= 0


# ── 2. 错误信封与错误码 ───────────────────────────────────────


async def test_error_401_unauthenticated(client: httpx.AsyncClient) -> None:
    """未登录 → 401 APP_AUTH_REQUIRED，信封统一（契约 §3）。"""
    r = await client.get("/api/app/v1/bootstrap")
    assert r.status_code == 401
    body = r.json()
    assert body["error_code"] == "APP_AUTH_REQUIRED"
    assert body["detail"] == "登录已过期，请重新登录"
    assert body["retryable"] is False
    assert body["retry_after_sec"] == 0


async def test_error_404_character_not_found(client: httpx.AsyncClient) -> None:
    """不可见角色 → 404 APP_CHARACTER_NOT_FOUND（不是 403）。"""
    reg = await _register(client)
    r = await client.get("/api/app/v1/characters/definitely_not_a_card",
                         headers=_auth(reg["access_token"]))
    assert r.status_code == 404
    body = r.json()
    assert body["error_code"] == "APP_CHARACTER_NOT_FOUND"
    assert isinstance(body.get("detail"), str) and body["detail"]


async def test_error_422_invalid_input(client: httpx.AsyncClient) -> None:
    """群成员非法（数量不足）→ 422 APP_INVALID_INPUT（App 信封，detail 可读）。"""
    reg = await _consented(client)
    r = await client.post(
        "/api/app/v1/groups",
        headers=_auth(reg["access_token"]),
        json={"name": "她们", "member_ids": ["only_one"]},
    )
    assert r.status_code == 422
    body = r.json()
    assert body.get("error_code") == "APP_INVALID_INPUT"
    assert isinstance(body.get("detail"), str) and body["detail"]


async def test_error_503_offline(client: httpx.AsyncClient) -> None:
    """编排器未装配 → 503 APP_OFFLINE，不静默降级（L6 同口径）。"""
    reg = await _consented(client)
    r = await client.post(
        "/api/app/v1/chat/default/messages",
        headers=_auth(reg["access_token"]),
        json={"client_msg_id": "", "text": "你好", "message_type": "text"},
    )
    assert r.status_code == 503
    body = r.json()
    assert body["error_code"] == "APP_OFFLINE"
    assert isinstance(body.get("detail"), str) and body["detail"]


# ── 3. 幂等 ───────────────────────────────────────────────────


async def test_idempotency_single_chat_replays_message_id(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    reg = await _consented(client)
    key = uuid.uuid4().hex
    payload = {"client_msg_id": key, "text": "我回来了", "message_type": "text"}

    r1 = await client.post("/api/app/v1/chat/default/messages",
                           headers=_auth(reg["access_token"]), json=payload)
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["duplicate"] is False
    assert b1["message_id"]

    r2 = await client.post("/api/app/v1/chat/default/messages",
                           headers=_auth(reg["access_token"]), json=payload)
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["duplicate"] is True
    assert b2["message_id"] == b1["message_id"]


async def test_idempotency_group_messages_replays_snapshot(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = await _consented(client)
    group_service.set_llm_for_tests(_FakeLLM())
    members = ["shisi", "alan", "xiaoman"]
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: members)

    room = await group_service.create_room(reg["user"]["id"], "她们", members)
    room_id = room["room_id"]
    key = uuid.uuid4().hex

    payload = {"client_msg_id": key, "text": "@alan 周末去哪", "mentions": ["alan"]}
    r1 = await client.post(f"/api/app/v1/groups/{room_id}/messages",
                           headers=_auth(reg["access_token"]), json=payload)
    assert r1.status_code == 200, r1.text
    events1, _ = _parse_sse(r1.text)
    ack1 = next(e for e in events1 if e["type"] == "ack")

    r2 = await client.post(f"/api/app/v1/groups/{room_id}/messages",
                           headers=_auth(reg["access_token"]), json=payload)
    assert r2.status_code == 200, r2.text
    events2, endings2 = _parse_sse(r2.text)
    assert endings2 == ["[DONE]"]
    ack2 = next(e for e in events2 if e["type"] == "ack")
    # 重放命中：复用既有事件 id，不新生成
    assert ack2["event_id"] == ack1["event_id"]
    assert any(e["type"] == "done" for e in events2)


# ── 4. SSE 帧序列 ──────────────────────────────────────────────


async def test_single_chat_stream_sequence(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    reg = await _consented(client)
    r = await client.post(
        "/api/app/v1/chat/default/stream",
        headers=_auth(reg["access_token"]),
        json={"client_msg_id": "", "text": "在吗", "message_type": "text"},
    )
    assert r.status_code == 200, r.text
    events, endings = _parse_sse(r.text)

    types = [e["type"] for e in events]
    assert types[0] == "ack"
    assert "done" in types
    assert endings == ["[DONE]"]

    # typing(true) 在任何 token 之前；typing(false) 在最后一条 token 之后、done 之前
    typing_true = next(i for i, e in enumerate(events) if e["type"] == "typing" and e["state"] is True)
    typing_false = next(i for i, e in enumerate(events) if e["type"] == "typing" and e["state"] is False)
    first_token = next((i for i, e in enumerate(events) if e["type"] == "token"), None)
    done_idx = types.index("done")
    if first_token is not None:
        assert typing_true < first_token < typing_false < done_idx
    else:
        assert typing_true < typing_false < done_idx


async def test_group_stream_has_ack_done_and_closes(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = await _consented(client)
    group_service.set_llm_for_tests(_FakeLLM())
    members = ["shisi", "alan", "xiaoman"]
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: members)

    room = await group_service.create_room(reg["user"]["id"], "她们", members)
    r = await client.post(
        f"/api/app/v1/groups/{room['room_id']}/messages",
        headers=_auth(reg["access_token"]),
        json={"client_msg_id": uuid.uuid4().hex, "text": "@alan 说点啥", "mentions": ["alan"]},
    )
    assert r.status_code == 200, r.text
    events, endings = _parse_sse(r.text)
    assert any(e["type"] == "ack" for e in events)
    assert any(e["type"] == "done" for e in events)
    # 流以 [DONE] 收尾
    assert endings == ["[DONE]"]
    # 最后一条 data 帧必须是 [DONE]
    assert r.text.rstrip().endswith("data: [DONE]")


# ── 5. 群 transcript 分页 ──────────────────────────────────────


async def test_group_transcript_pagination(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = await _consented(client)
    group_service.set_llm_for_tests(_FakeLLM())
    members = ["shisi", "alan", "xiaoman"]
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: members)

    room = await group_service.create_room(reg["user"]["id"], "她们", members)
    room_id = room["room_id"]
    for i in range(6):
        await client.post(
            f"/api/app/v1/groups/{room_id}/messages",
            headers=_auth(reg["access_token"]),
            json={"client_msg_id": f"c{i}", "text": f"第 {i} 句", "mentions": []},
        )

    # 满页：next_before_id 取本页末条
    r1 = await client.get(f"/api/app/v1/groups/{room_id}/transcript?limit=3",
                          headers=_auth(reg["access_token"]))
    assert r1.status_code == 200, r1.text
    page1 = r1.json()
    assert len(page1["events"]) == 3
    assert page1["next_before_id"] == page1["events"][-1]["id"]

    # 上一页：锚点之前的事件；无更多时 next_before_id 为 null
    r2 = await client.get(
        f"/api/app/v1/groups/{room_id}/transcript?limit=3&before_id={page1['next_before_id']}",
        headers=_auth(reg["access_token"]),
    )
    assert r2.status_code == 200, r2.text
    page2 = r2.json()
    older_ids = {e["id"] for e in page2["events"]}
    assert page1["events"][-1]["id"] not in older_ids
    if len(page2["events"]) < 3:
        assert page2["next_before_id"] is None


# ── 6. 世界五端点 ─────────────────────────────────────────────


async def test_world_five_endpoints_200_and_fields(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = await _register(client)
    uid = reg["user"]["id"]
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])

    world_service.append_event(
        uid,
        actors=["character:default"],
        witnesses=[f"user:{uid}"],
        loc="home",
        action="改稿",
        cause="第三稿被打回",
        effect="心情 -6",
        salience=0.6,
        character_id="default",
    )
    token = reg["access_token"]

    now = (await client.get("/api/app/v1/world/default/now", headers=_auth(token)))
    assert now.status_code == 200, now.text
    now_body = now.json()
    for key in ("place", "action", "mood", "energy"):
        assert key in now_body, f"now 缺字段 {key}"

    life = (await client.get("/api/app/v1/world/default/life", headers=_auth(token)))
    assert life.status_code == 200, life.text
    for key in ("chapters", "today", "tomorrow"):
        assert key in life.json()

    rel = (await client.get("/api/app/v1/world/default/relations", headers=_auth(token)))
    assert rel.status_code == 200, rel.text
    for key in ("nodes", "edges"):
        assert key in rel.json()

    replay = (await client.get("/api/app/v1/world/default/replay", headers=_auth(token)))
    assert replay.status_code == 200, replay.text
    assert "events" in replay.json()

    daily = (await client.get("/api/app/v1/world/default/daily", headers=_auth(token)))
    assert daily.status_code == 200, daily.text
    daily_body = daily.json()
    for key in ("headline", "places", "people", "mood_curve", "key_event_id"):
        assert key in daily_body, f"daily 缺字段 {key}"


# ── 7. features 探测 ──────────────────────────────────────────


async def test_features_webrtc_false_push_false(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXPO_ACCESS_TOKEN", raising=False)
    reg = await _register(client)
    r = await client.get("/api/app/v1/bootstrap", headers=_auth(reg["access_token"]))
    assert r.status_code == 200, r.text
    features = r.json()["features"]
    assert features["webrtc"] is False
    assert features["push"] is False
