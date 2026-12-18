"""1.8.0 角色资产 BFF 回归（P1-9：导出 / 预设 / 克隆 / 训练）。

覆盖：
- JSON / PNG 角色卡导出内容非空；
- 预设列表与模板实例化生成新角色（owner 归当前账号，可改名）；
- 语音/风格克隆数据集落本人分区并回风格预览；
- 训练状态可读；训练数据集登记。

不联网；外部模型/训练任务用本地替身，角色卡文件落 tmp_path。
"""

from __future__ import annotations

import base64
import json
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
            "email": f"as_{tag}@example.com",
            "username": f"as_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"as_{tag}",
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


def _seed_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from api.routers import character_routes

    monkeypatch.setattr(character_routes, "_get_characters_dir", lambda: tmp_path)


async def _create_card(c: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await c.post(
        f"{API_PREFIX}/characters",
        headers=headers,
        json={
            "name": "资产小满",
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


def test_export_json_nonempty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)

            js = await c.get(f"{API_PREFIX}/characters/{cid}/card/export?format=json", headers=headers)
            assert js.status_code == 200, js.text
            jb = js.json()
            assert jb["format"] == "json"
            assert jb["card"]["id"] == cid
            assert jb["card"]["name"] == "资产小满"

    import asyncio

    asyncio.run(_run())


def test_export_png_nonempty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    pytest.importorskip("PIL", reason="verify 环境未装 Pillow，PNG 编解码跳过")
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)

            png = await c.get(f"{API_PREFIX}/characters/{cid}/card/export?format=png", headers=headers)
            assert png.status_code == 200, png.text
            pb = png.json()
            assert pb["format"] == "png"
            raw = base64.b64decode(pb["data_base64"])
            assert len(raw) > 0
            assert pb["mime"] == "image/png"

    import asyncio

    asyncio.run(_run())


def test_templates_list_and_instantiate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)
    from api.routers import character_template_routes

    # 策展白名单只放本测试种子模板
    monkeypatch.setattr(
        character_template_routes,
        "_load_template_config",
        lambda: {"enabled": True, "visible_ids": ["tpl_alpha"], "hidden_ids": [], "seed_on_register": []},
    )
    (tmp_path / "tpl_alpha.json").write_text(
        json.dumps(
            {
                "id": "tpl_alpha",
                "name": "预设阿岚",
                "description": "策展预设角色",
                "personality": {"温柔": 0.6},
                "core_anchors": ["早安"],
                "user_id": "",
            }
        ),
        encoding="utf-8",
    )

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            lst = await c.get(f"{API_PREFIX}/character-templates", headers=headers)
            assert lst.status_code == 200, lst.text
            items = lst.json()["templates"]
            assert any(t["id"] == "tpl_alpha" for t in items)

            created = await c.post(
                f"{API_PREFIX}/characters/from-template",
                headers=headers,
                json={"template_id": "tpl_alpha", "name": "我的阿岚"},
            )
            assert created.status_code == 200, created.text
            body = created.json()
            new_id = body["character_id"]
            assert new_id != "tpl_alpha"
            assert body["name"] == "我的阿岚"

            # 新角色归当前账号，且可在角色库看到
            mine = await c.get(f"{API_PREFIX}/characters", headers=headers)
            assert any(x["id"] == new_id for x in mine.json())

    import asyncio

    asyncio.run(_run())


def test_voice_clone_persists_dataset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)
            convos = [
                {"user": "今天下班去哪", "reply": "陪你去吃粉"},
                {"user": "冷不冷", "reply": "有你在就不冷"},
            ]
            r = await c.post(
                f"{API_PREFIX}/characters/{cid}/voice-clone",
                headers=headers,
                json={"conversations": convos, "name": f"vc_{cid}"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["persisted"] is True
            assert body["sample_count"] == 2
            assert body["person_id"]
            assert body["persona"] is not None

            # 训练状态可读
            st = await c.get(f"{API_PREFIX}/characters/{cid}/training", headers=headers)
            assert st.status_code == 200, st.text
            sb = st.json()
            assert "available" in sb
            assert isinstance(sb["state"], dict)

            # 训练数据集登记
            ds = await c.post(
                f"{API_PREFIX}/characters/{cid}/training/datasets",
                headers=headers,
                json={"conversations": convos},
            )
            assert ds.status_code == 200, ds.text
            assert ds.json()["sample_count"] == 2
            assert ds.json()["persisted"] is True

    import asyncio

    asyncio.run(_run())


def test_clone_rejects_empty_conversations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _seed_dir(monkeypatch, tmp_path)

    async def _run() -> None:
        async with await _client() as c:
            headers = await _consented(c)
            cid = await _create_card(c, headers)
            r = await c.post(
                f"{API_PREFIX}/characters/{cid}/voice-clone",
                headers=headers,
                json={"conversations": []},
            )
            assert r.status_code == 422, r.text
            assert r.json()["error_code"] == "APP_INVALID_INPUT"

    import asyncio

    asyncio.run(_run())
