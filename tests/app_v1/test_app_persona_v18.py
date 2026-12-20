"""1.8.0 人设编辑 BFF 回归（P0-3）。

覆盖：
- 人设写后读一致：description/personality/system_prompt/anchors/example_dialogs；
- 基础字段 PATCH：name/relationship/description/personality/relation_tags；
- persona-card 代理往返（假替身 character_manager，不联网）；
- 跨用户隔离：他人角色按 404 语义拒绝；内置角色拒改；
- 局部更新保留未传字段。

不联网、不连真实 LLM；角色卡文件落 tmp_path，绝不碰 config/characters 真库。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.database import init_db


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"pv_{tag}@example.com",
            "username": f"pv_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"pv_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers


def _seed_char_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from api.routers import character_routes

    monkeypatch.setattr(character_routes, "_get_characters_dir", lambda: tmp_path)


async def _create_card(c: httpx.AsyncClient, headers: dict[str, str], **over: Any) -> str:
    draft = {
        "name": "测试小满",
        "description": "巷口咖啡店的女孩",
        "relationship": "老同学",
        "personality": "温柔慢热",
        "speaking_style": "短句带语气词",
        "anchors": ["慢慢来"],
        "example_dialogues": ["今天天气不错"],
    }
    draft.update(over)
    r = await c.post(f"{API_PREFIX}/characters", headers=headers, json=draft)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def test_persona_write_then_readback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_char_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)

            put = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona",
                headers=headers,
                json={
                    "description": "在旧巷开咖啡店，午后总在窗边擦杯子",
                    "personality": {"温柔": 0.8, "慢热": 0.6},
                    "system_prompt": "她说话简短，不使用书面长句",
                    "anchors": ["慢慢来", "别急"],
                    "example_dialogs": ["今天想喝什么", "我等你下班"],
                },
            )
            assert put.status_code == 200, put.text
            body = put.json()
            assert body["description"] == "在旧巷开咖啡店，午后总在窗边擦杯子"
            assert body["personality"]["温柔"] == 0.8
            assert body["personality"]["慢热"] == 0.6
            assert body["system_prompt"] == "她说话简短，不使用书面长句"
            assert body["anchors"] == ["慢慢来", "别急"]
            assert body["example_dialogs"] == ["今天想喝什么", "我等你下班"]

            got = await c.get(f"{API_PREFIX}/characters/{cid}/persona", headers=headers)
            assert got.status_code == 200, got.text
            again = got.json()
            assert again["description"] == body["description"]
            assert again["personality"]["温柔"] == body["personality"]["温柔"]
            assert again["personality"]["慢热"] == body["personality"]["慢热"]
            assert again["system_prompt"] == body["system_prompt"]
            assert again["anchors"] == body["anchors"]
            assert again["example_dialogs"] == body["example_dialogs"]

    import asyncio

    asyncio.run(_run())


def test_persona_partial_update_keeps_other_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_char_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)
            await c.put(
                f"{API_PREFIX}/characters/{cid}/persona",
                headers=headers,
                json={
                    "description": "完整描述甲",
                    "personality": {"温柔": 0.7},
                    "anchors": ["老锚点"],
                },
            )
            put = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona",
                headers=headers,
                json={"personality": {"慢热": 0.5}},
            )
            assert put.status_code == 200, put.text
            body = put.json()
            # 性格字典合并，未传的描述/锚点保留
            assert body["personality"]["温柔"] == 0.7
            assert body["personality"]["慢热"] == 0.5
            assert body["description"] == "完整描述甲"
            assert body["anchors"] == ["老锚点"]

    import asyncio

    asyncio.run(_run())


def test_profile_patch_updates_base_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_char_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)
            r = await c.patch(
                f"{API_PREFIX}/characters/{cid}/profile",
                headers=headers,
                json={
                    "name": "林小满",
                    "relationship": "女朋友",
                    "description": "新开咖啡店的女孩",
                    "personality": {"开朗": 0.6},
                    "relation_tags": ["温柔", "独立"],
                },
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["name"] == "林小满"
            card = body["card"]
            assert card["relationship"] == "女朋友"
            assert card["description"] == "新开咖啡店的女孩"
            assert card["personality"]["开朗"] == 0.6
            assert card["tags"] == ["温柔", "独立"]

            got = await c.get(f"{API_PREFIX}/characters/{cid}", headers=headers)
            assert got.status_code == 200, got.text
            assert got.json()["card"]["name"] == "林小满"

    import asyncio

    asyncio.run(_run())


def test_persona_card_roundtrip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """persona-card 读写走 App 真源角色卡文件（不依赖 shisi character_manager）——1.8.1 实机修正。"""
    _seed_char_dir(monkeypatch, tmp_path)
    from api.deps import deps as core_deps

    class _NoManager:
        character_manager = None

    async def _run() -> None:
        async with await _client() as c:
            # create_api_app 会把 shisi_reg 重置为真实装配值；这里故意不给 character_manager，
            # 证明 persona-card 不再依赖它（实机 37c1fb39 曾因 char_mgr 无此卡回 404）。
            monkeypatch.setattr(core_deps, "shisi_reg", _NoManager())
            headers = await _consented(c)
            cid = await _create_card(c, headers)

            got = await c.get(f"{API_PREFIX}/characters/{cid}/persona-card", headers=headers)
            assert got.status_code == 200, got.text
            first = got.json()
            assert first["name"] == "测试小满"
            assert first["description"] == "巷口咖啡店的女孩"
            assert first["spec"] == "chara_card_v2"
            assert first["personality"]  # 草稿性格折叠为文本

            put = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona-card",
                headers=headers,
                json={
                    "card": {
                        "spec": "chara_card_v2",
                        "data": {
                            "name": "测试小满",
                            "description": "改成新描述",
                            "personality": first["personality"],
                            "scenario": "深夜书店",
                            "first_mes": "欢迎光临",
                            "mes_example": "要看哪本",
                            "creator_notes": "新备注",
                            "tags": ["慢热"],
                        },
                    }
                },
            )
            assert put.status_code == 200, put.text

            again = await c.get(f"{API_PREFIX}/characters/{cid}/persona-card", headers=headers)
            assert again.status_code == 200, again.text
            body = again.json()
            assert body["description"] == "改成新描述"
            assert body["scenario"] == "深夜书店"
            assert body["first_mes"] == "欢迎光临"
            assert body["mes_example"] == "要看哪本"
            assert body["creator_notes"] == "新备注"
            assert body["tags"] == ["慢热"]

            # 写回的是真源角色卡文件：/characters/{cid} 同步可见
            detail = await c.get(f"{API_PREFIX}/characters/{cid}", headers=headers)
            assert detail.status_code == 200, detail.text
            assert detail.json()["card"]["description"] == "改成新描述"

            # 性格未改时不被字符串覆盖（保留草稿里的原值形态）
            raw_personality = detail.json()["card"]["personality"]
            put2 = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona-card",
                headers=headers,
                json={
                    "card": {
                        "spec": "chara_card_v2",
                        "data": {
                            "name": "测试小满",
                            "description": "只改描述",
                            "personality": body["personality"],
                            "scenario": "深夜书店",
                            "first_mes": "欢迎光临",
                            "mes_example": "要看哪本",
                            "creator_notes": "新备注",
                            "tags": ["慢热"],
                        },
                    }
                },
            )
            assert put2.status_code == 200, put2.text
            detail2 = await c.get(f"{API_PREFIX}/characters/{cid}", headers=headers)
            assert detail2.json()["card"]["personality"] == raw_personality

            # 改了性格文本则落新值
            put3 = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona-card",
                headers=headers,
                json={
                    "card": {
                        "spec": "chara_card_v2",
                        "data": {
                            "name": "测试小满",
                            "description": "只改描述",
                            "personality": "改成新性格",
                            "scenario": "深夜书店",
                            "first_mes": "欢迎光临",
                            "mes_example": "要看哪本",
                            "creator_notes": "新备注",
                            "tags": ["慢热"],
                        },
                    }
                },
            )
            assert put3.status_code == 200, put3.text
            after = await c.get(f"{API_PREFIX}/characters/{cid}/persona-card", headers=headers)
            assert after.json()["personality"] == "改成新性格"

    import asyncio

    asyncio.run(_run())


def test_persona_card_builtin_readable() -> None:
    """内置 default 不在角色卡库，persona-card 读面仍应回 200 只读默认卡（1.8.1）。"""

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            got = await c.get(f"{API_PREFIX}/characters/default/persona-card", headers=headers)
            assert got.status_code == 200, got.text
            body = got.json()
            assert body["name"]
            assert "内置" in body["tags"]
            assert body["spec"] == "chara_card_v2"
            assert body["description"]

    import asyncio

    asyncio.run(_run())


def test_write_rejected_for_foreign_user_and_builtin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_char_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            h1 = await _consented(c)
            cid = await _create_card(c, h1)
            h2 = await _consented(c)

            # 另一账号不可见、不可写
            r = await c.put(
                f"{API_PREFIX}/characters/{cid}/persona",
                headers=h2,
                json={"description": "串号写入"},
            )
            assert r.status_code in (404, 422), r.text
            assert r.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

            pr = await c.patch(
                f"{API_PREFIX}/characters/{cid}/profile",
                headers=h2,
                json={"name": "改名串号"},
            )
            assert pr.status_code in (404, 422), pr.text

            # 内置角色拒改
            b = await c.put(
                f"{API_PREFIX}/characters/default/persona",
                headers=h1,
                json={"description": "改内置"},
            )
            assert b.status_code == 422, b.text

    import asyncio

    asyncio.run(_run())
