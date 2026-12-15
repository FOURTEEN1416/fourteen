"""App BFF 安全边界钉死测试（00-README §1 禁令 / §3 错误码）。

覆盖：
- 无 token / 伪造 token / 过期 token → 401 APP_AUTH_REQUIRED，不泄露用户是否存在；
- 越权：A 的 room_id / character_id 访问 → 404，不回 B 的消息内容；
- token 轮换：refresh 后旧 refresh 立即 401；旧 access 按既有实现行为断言；
- 未同意协议：读路径 200 且 needs_consent=true，写路径被 require_consent 拦截；
- 幂等键不跨用户复用；
- 设备注册：非法平台 422；重复注册不产生重复行；
- 响应体递归遍历，不含敏感字段名（password / api_key / secret / token_hash 等）。

纪律：不联网、不打真实 LLM；编排器/角色卡/可见名单均由测试内桩注入。
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import deps as app_deps
from api.auth_jwt import create_access_token
from api.database import init_db
from group_runtime import service as group_service

# ── 桩件 ──────────────────────────────────────────────────────


class _FakeLLM:
    async def chat(self, *, query: str = "", system_prompt: str = "",
                   messages: list | None = None, **_kw: Any) -> str:
        return "嗯。"

    async def chat_stream(self, *, query: str = "", system_prompt: str = "",
                          messages: list | None = None, **_kw: Any):
        for ch in "嗯。":
            yield ch


class _FakeOrch:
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


_SENSITIVE_KEYS = {
    "password", "hashed_password", "api_key", "secret",
    "token_hash", "refresh_token", "access_token",
}


def _walk_keys(obj: Any, acc: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            acc.append(str(k).lower())
            _walk_keys(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _walk_keys(v, acc)


# ── 1. 鉴权：401 与不泄露账号存在性 ─────────────────────────────


async def test_no_token_is_401(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/app/v1/bootstrap")
    assert r.status_code == 401
    body = r.json()
    assert body["error_code"] == "APP_AUTH_REQUIRED"
    assert body["detail"] == "登录已过期，请重新登录"
    # 不回显任何账号标识（防枚举）
    assert "appv1_" not in str(body)


async def test_forged_token_is_401(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/app/v1/bootstrap",
                         headers=_auth("forged.token.value"))
    assert r.status_code == 401
    body = r.json()
    assert body["error_code"] == "APP_AUTH_REQUIRED"
    assert body["detail"] == "登录已过期，请重新登录"


async def test_expired_token_is_401(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    payload = {"sub": str(reg["user"]["id"]), "email": reg["user"]["email"], "tv": 0}
    expired = create_access_token(payload, expires_delta=timedelta(minutes=-30))
    r = await client.get("/api/app/v1/bootstrap", headers=_auth(expired))
    assert r.status_code == 401
    body = r.json()
    assert body["error_code"] == "APP_AUTH_REQUIRED"
    assert body["detail"] == "登录已过期，请重新登录"


# ── 2. 越权：跨用户 404，不回消息内容 ─────────────────────────


async def test_cross_user_room_is_404_without_content(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg_a = await _register(client)
    reg_b = await _register(client)
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])

    room = await group_service.create_room(reg_a["user"]["id"], "她们", ["shisi", "alan"])
    room_id = room["room_id"]

    # B 访问 A 的房间：404 产品语义，绝不 403
    r = await client.get(f"/api/app/v1/groups/{room_id}/transcript",
                         headers=_auth(reg_b["access_token"]))
    assert r.status_code == 404
    body = r.json()
    assert body["error_code"] == "APP_CHARACTER_NOT_FOUND"

    # A 的群事件文本不出现在 B 的响应里
    transcript = group_service.transcript(reg_a["user"]["id"], room_id)
    for evt in transcript:
        assert evt["text"] not in str(body)


async def test_cross_user_character_is_404(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.get("/api/app/v1/characters/owned_by_other_party",
                         headers=_auth(reg["access_token"]))
    assert r.status_code == 404
    body = r.json()
    assert body["error_code"] == "APP_CHARACTER_NOT_FOUND"


# ── 3. token 轮换 ──────────────────────────────────────────────


async def test_refresh_rotates_old_refresh_401(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    old_refresh = reg["refresh_token"]

    r1 = await client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert r1.status_code == 200, r1.text
    new_access = r1.json()["access_token"]
    new_refresh = r1.json()["refresh_token"]
    assert new_refresh != old_refresh

    # 新 access 可用
    me = await client.get("/api/auth/me", headers=_auth(new_access))
    assert me.status_code == 200

    # 旧 refresh 立即作废
    r2 = await client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert r2.status_code == 401

    # 旧 access：按既有实现行为断言（refresh 不递增 token_version，旧 access 未被吊销）
    me_old = await client.get("/api/auth/me", headers=_auth(reg["access_token"]))
    assert me_old.status_code == 200


# ── 4. 协议同意闸门 ────────────────────────────────────────────


async def test_consent_blocks_write_paths_but_read_open(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    # 新注册用户无协议记录：读路径仍 200，needs_consent=true
    reg = await _register(client)
    token = reg["access_token"]
    read = await client.get("/api/app/v1/bootstrap", headers=_auth(token))
    assert read.status_code == 200, read.text
    assert read.json()["needs_consent"] is True

    # 写路径一：单聊发消息 → 403 APP_CONSENT_REQUIRED
    w_chat = await client.post(
        "/api/app/v1/chat/default/messages",
        headers=_auth(token),
        json={"client_msg_id": "", "text": "在吗", "message_type": "text"},
    )
    assert w_chat.status_code == 403
    assert w_chat.json()["error_code"] == "APP_CONSENT_REQUIRED"

    # 写路径二：建群 → 403
    w_group = await client.post(
        "/api/app/v1/groups",
        headers=_auth(token),
        json={"name": "她们", "member_ids": ["default", "alan"]},
    )
    assert w_group.status_code == 403
    assert w_group.json()["error_code"] == "APP_CONSENT_REQUIRED"

    # 写路径三：切角色 → 403
    w_activate = await client.post(
        "/api/app/v1/characters/default/activate",
        headers=_auth(token),
    )
    assert w_activate.status_code == 403
    assert w_activate.json()["error_code"] == "APP_CONSENT_REQUIRED"


# ── 5. 幂等键不跨用户复用 ────────────────────────────────────


async def test_idempotency_key_not_shared_across_users(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    reg_a = await _consented(client)
    reg_b = await _consented(client)
    key = uuid.uuid4().hex

    ra = await client.post(
        "/api/app/v1/chat/default/messages",
        headers=_auth(reg_a["access_token"]),
        json={"client_msg_id": key, "text": "A 发的", "message_type": "text"},
    )
    assert ra.status_code == 200, ra.text
    a_msg = ra.json()["message_id"]

    rb = await client.post(
        "/api/app/v1/chat/default/messages",
        headers=_auth(reg_b["access_token"]),
        json={"client_msg_id": key, "text": "B 发的", "message_type": "text"},
    )
    assert rb.status_code == 200, rb.text
    b_body = rb.json()
    # B 不得命中 A 的结果：消息 id 不同，duplicate 为 False
    assert b_body["message_id"] != a_msg
    assert b_body["duplicate"] is False


# ── 6. 设备注册 ──────────────────────────────────────────────


async def test_device_register_invalid_platform_422(client: httpx.AsyncClient) -> None:
    reg = await _register(client)
    r = await client.post(
        "/api/app/v1/devices",
        headers=_auth(reg["access_token"]),
        json={"device_id": "dev12345678", "platform": "linux"},
    )
    assert r.status_code == 422


async def test_device_register_duplicate_no_extra_row(
    client: httpx.AsyncClient,
) -> None:
    reg = await _register(client)
    body = {"device_id": "dev12345678", "platform": "android",
            "push_token": "tok", "app_version": "1.0.0", "model": "Pixel"}

    r1 = await client.post("/api/app/v1/devices", headers=_auth(reg["access_token"]), json=body)
    assert r1.status_code == 200, r1.text
    count1 = r1.json()["device_count"]

    r2 = await client.post("/api/app/v1/devices", headers=_auth(reg["access_token"]), json=body)
    assert r2.status_code == 200, r2.text
    count2 = r2.json()["device_count"]

    # upsert 语义：重复注册不产生重复行，设备数不增长
    assert count1 == 1
    assert count2 == count1


# ── 7. 响应体不含敏感字段名 ──────────────────────────────────


async def test_response_bodies_have_no_sensitive_fields(
    client: httpx.AsyncClient, stubbed_orch: _FakeOrch,
) -> None:
    reg = await _register(client)
    token = reg["access_token"]

    bodies: list[Any] = []
    bodies.append((await client.get("/api/app/v1/bootstrap", headers=_auth(token))).json())
    bodies.append((await client.get("/api/app/v1/characters", headers=_auth(token))).json())
    bodies.append((await client.get("/api/app/v1/groups", headers=_auth(token))).json())
    bodies.append((await client.post(
        "/api/app/v1/devices",
        headers=_auth(token),
        json={"device_id": "dev12345678", "platform": "ios"},
    )).json())

    for body in bodies:
        keys: list[str] = []
        _walk_keys(body, keys)
        leaked = [k for k in keys if k in _SENSITIVE_KEYS]
        assert not leaked, f"响应体泄露敏感字段: {leaked}"
