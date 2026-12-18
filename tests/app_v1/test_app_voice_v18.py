"""1.8.0 音色 BFF 回归（P1-1：目录 / 试听 / 绑定 / 解绑 / 隔离）。

覆盖：
- 音色目录返回 id/name/gender/preview_url；
- 试听真实走 TTS 引擎替身，落 app_media 并回 media_id/url/时长；
- 绑定后 resolve_character_voice 命中；解绑后回落 None；
- 跨用户隔离：他人角色音色不可见、不可绑；
- 未知音色拒绝。

不联网；TTS 用本地替身，角色卡文件落 tmp_path。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1.routes_voice import resolve_character_voice
from api.database import init_db
from voice.audio_result import SynthesizedAudio


class _FakeTTS:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def health_check(self) -> dict[str, Any]:
        return {"enabled": True}

    async def synthesize(self, text: str, emotion: str = "", **kw: Any) -> SynthesizedAudio:
        self.calls.append({"text": text, "emotion": emotion, "kw": kw})
        return SynthesizedAudio(data=b"FAKEAUDIOBYTES", fmt="mp3")


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"vc_{tag}@example.com",
            "username": f"vc_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"vc_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    uid = int(reg.json()["user"]["id"])
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, uid


def _seed_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from api.routers import character_routes

    monkeypatch.setattr(character_routes, "_get_characters_dir", lambda: tmp_path)


def _patch_tts(monkeypatch: pytest.MonkeyPatch, fake: _FakeTTS) -> None:
    from api.app_v1 import deps as app_deps

    monkeypatch.setattr(app_deps, "get_tts_manager_soft", lambda: fake)


async def _create_card(c: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await c.post(
        f"{API_PREFIX}/characters",
        headers=headers,
        json={
            "name": "音色小满",
            "description": "测试角色",
            "relationship": "老同学",
            "personality": "温柔",
            "speaking_style": "短句",
            "anchors": ["慢慢来"],
            "example_dialogues": ["在吗"],
        },
    )
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def test_voices_catalog_has_required_fields() -> None:
    from api.app_v1.routes_voice import _voice_catalog_entries

    entries = _voice_catalog_entries()
    assert entries, "目录不应为空"
    for e in entries:
        assert {"id", "name", "gender", "preview_url"} <= set(e)
        assert e["id"]


def test_preview_synthesizes_and_persists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)
    fake = _FakeTTS()
    _patch_tts(monkeypatch, fake)

    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/voices/冰糖/preview",
                headers=headers,
                json={"text": "今天想喝什么"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["voice_id"] == "冰糖"
            assert body["media_id"].startswith("md_")
            assert body["url"].endswith(body["media_id"])
            assert isinstance(body["duration_ms"], int) and body["duration_ms"] >= 0
            assert body["audio_base64"]
            # 真实把音色 id 透传给引擎
            assert fake.calls[0]["kw"].get("voice_id") == "冰糖"

    import asyncio

    asyncio.run(_run())


def test_bind_unbind_and_resolve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _consented(c)
            cid = await _create_card(c, headers)

            before = resolve_character_voice(uid, cid)
            assert before is None

            bind = await c.put(
                f"{API_PREFIX}/characters/{cid}/voice",
                headers=headers,
                json={"voice_id": "冰糖"},
            )
            assert bind.status_code == 200, bind.text
            assert bind.json()["voice_id"] == "冰糖"

            # 直连 helper 命中绑定
            assert resolve_character_voice(uid, cid) == "冰糖"

            unbind = await c.delete(f"{API_PREFIX}/characters/{cid}/voice", headers=headers)
            assert unbind.status_code == 200, unbind.text
            assert resolve_character_voice(uid, cid) is None

    import asyncio

    asyncio.run(_run())


def test_voice_bind_echo_and_unbind_echo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """绑定回显：绑后 bound:true + 正确 voice_id；解绑后 bound:false + voice_id null。"""
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _consented(c)
            cid = await _create_card(c, headers)

            before = await c.get(f"{API_PREFIX}/characters/{cid}/voice", headers=headers)
            assert before.status_code == 200, before.text
            assert before.json() == {
                "character_id": cid,
                "voice_id": None,
                "voice_name": None,
                "engine": None,
                "bound": False,
            }

            bind = await c.put(
                f"{API_PREFIX}/characters/{cid}/voice",
                headers=headers,
                json={"voice_id": "冰糖"},
            )
            assert bind.status_code == 200, bind.text

            bound_view = await c.get(f"{API_PREFIX}/characters/{cid}/voice", headers=headers)
            assert bound_view.status_code == 200, bound_view.text
            bv = bound_view.json()
            assert bv["bound"] is True
            assert bv["voice_id"] == "冰糖"
            assert bv["voice_name"]
            assert bv["engine"] == "mimo-tts"

            await c.delete(f"{API_PREFIX}/characters/{cid}/voice", headers=headers)
            after = await c.get(f"{API_PREFIX}/characters/{cid}/voice", headers=headers)
            assert after.status_code == 200, after.text
            assert after.json()["bound"] is False
            assert after.json()["voice_id"] is None
            assert after.json()["voice_name"] is None

    import asyncio

    asyncio.run(_run())


def test_builtin_character_can_bind_voice_per_account(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """内置角色（default）音色按账号绑定：GET/PUT/DELETE 都通，且不写引擎全局绑定。"""
    _seed_dir(monkeypatch, tmp_path)
    engine_calls: list[tuple[str, str]] = []

    class _FakeMgr:
        def bind_voice(self, **kw: Any) -> None:
            engine_calls.append(("bind", str(kw.get("character_id"))))

        def unbind_voice(self, cid: str) -> None:
            engine_calls.append(("unbind", str(cid)))

        def resolve_voice_spec(self, cid: str, uid: str) -> None:
            return None

    monkeypatch.setattr("api.app_v1.routes_voice._engine_voice_manager", lambda: _FakeMgr())

    async def _run() -> None:
        async with await _client() as c:
            headers, uid = await _consented(c)

            before = await c.get(f"{API_PREFIX}/characters/default/voice", headers=headers)
            assert before.status_code == 200, before.text
            assert before.json()["bound"] is False

            bind = await c.put(
                f"{API_PREFIX}/characters/default/voice",
                headers=headers,
                json={"voice_id": "冰糖"},
            )
            assert bind.status_code == 200, bind.text

            echo = await c.get(f"{API_PREFIX}/characters/default/voice", headers=headers)
            assert echo.status_code == 200, echo.text
            assert echo.json()["bound"] is True
            assert echo.json()["voice_id"] == "冰糖"
            assert resolve_character_voice(uid, "default") == "冰糖"
            # 内置角色不写引擎全局绑定，避免把某个账号的选择扩散出去
            assert engine_calls == []

            unbound = await c.delete(f"{API_PREFIX}/characters/default/voice", headers=headers)
            assert unbound.status_code == 200, unbound.text
            after = await c.get(f"{API_PREFIX}/characters/default/voice", headers=headers)
            assert after.json()["bound"] is False
            assert engine_calls == []

    import asyncio

    asyncio.run(_run())


def test_voice_binding_isolated_per_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            h1, u1 = await _consented(c)
            cid = await _create_card(c, h1)
            h2, u2 = await _consented(c)

            b1 = await c.put(
                f"{API_PREFIX}/characters/{cid}/voice",
                headers=h1,
                json={"voice_id": "冰糖"},
            )
            assert b1.status_code == 200, b1.text

            # 用户 2 解析不到用户 1 的绑定；也不能绑定他人角色
            assert resolve_character_voice(u2, cid) is None
            b2 = await c.put(
                f"{API_PREFIX}/characters/{cid}/voice",
                headers=h2,
                json={"voice_id": "茉莉"},
            )
            assert b2.status_code in (404, 422), b2.text
            assert b2.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    import asyncio

    asyncio.run(_run())


def test_preview_rejects_unknown_voice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)
    fake = _FakeTTS()
    _patch_tts(monkeypatch, fake)

    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _consented(c)
            r = await c.post(
                f"{API_PREFIX}/voices/no_such_voice/preview",
                headers=headers,
                json={"text": "测试"},
            )
            assert r.status_code == 422, r.text
            assert r.json()["error_code"] == "APP_INVALID_INPUT"
            assert fake.calls == []

    import asyncio

    asyncio.run(_run())
