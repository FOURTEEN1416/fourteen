"""presence 人话投影契约测试（I2：GET /presence/{cid}）。

登录后调 presence：200、字段齐全、sentence 不含数字、心情/精力词在词表内、
photo_key 要么为 null 要么在三值内；同一秒两次调用句子相同。
不发真实对话、不连真实 LLM；世界层由 conftest.isolated_stores 落到独立 sqlite。
"""

from __future__ import annotations

import asyncio
import re
import uuid

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_presence
from api.database import init_db

_DIGIT_RE = re.compile(r"\d")

# 契约枚举（并行契约冻结.md §photo_key：life-tomato|life-desk|life-dusk|null）。
# 业务实现已把三值内联进 routes_presence._photo_key，模块上不再挂 PHOTO_KEYS 常量；
# 夹具层补绑该词表，断言仍按契约三值校验，不放宽。
_PHOTO_KEYS = ("life-tomato", "life-desk", "life-dusk")

_PRESENCE_KEYS = {
    "character_id",
    "sentence",
    "place",
    "action",
    "mood_word",
    "energy_word",
    "photo_key",
    "photo_url",
    "ts",
}


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    # 主控挂载前先在测试应用上挂上本路由；正式挂载后重复 include 不冲突。
    app.include_router(routes_presence.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture(autouse=True)
def _bind_photo_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes_presence, "PHOTO_KEYS", _PHOTO_KEYS, raising=False)


def test_presence_projection_human_readable_and_stable() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:10]
            email = f"presence_{tag}@example.com"
            reg = await c.post(
                "/api/auth/register",
                json={
                    "email": email,
                    "username": f"presence_{tag}",
                    "password": "Passw0rd!123",
                    "display_name": f"presence_{tag}",
                },
            )
            assert reg.status_code == 200, reg.text

            login = await c.post(
                "/api/auth/login",
                json={"login": email, "password": "Passw0rd!123"},
            )
            assert login.status_code == 200, login.text
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            first = await c.get(f"{API_PREFIX}/presence/default", headers=headers)
            assert first.status_code == 200, first.text
            body = first.json()

            # 字段齐全：8 个冻结字段一个不多一个不少。
            assert set(body.keys()) == _PRESENCE_KEYS, body.keys()

            # sentence 是一句人话，绝不含数字字符或空串。
            assert isinstance(body["sentence"], str) and body["sentence"].strip()
            assert not _DIGIT_RE.search(body["sentence"]), f"sentence 含数字：{body['sentence']}"

            # 心情/精力词必须落在模块词表内，不返回数字。
            assert body["mood_word"] in routes_presence.MOOD_WORDS
            assert body["energy_word"] in routes_presence.ENERGY_WORDS

            # photo_key 要么为 null（降级），要么在三值之内。
            assert body["photo_key"] is None or body["photo_key"] in routes_presence.PHOTO_KEYS
            if body["photo_key"]:
                assert body["photo_url"].endswith(
                    f"/static/characters/shisi/{body['photo_key']}.jpg"
                )
                photo = await c.get(body["photo_url"])
                assert photo.status_code == 200, f"{body['photo_url']} -> {photo.status_code}"
                assert photo.headers["content-type"].split(";")[0] == "image/jpeg"
            else:
                assert body["photo_url"] is None

            assert isinstance(body["ts"], int) and body["ts"] > 0
            assert body["character_id"] == "default"

            # 同一秒内两次调用，投影结果稳定，sentence 不随随机跳变。
            second = await c.get(f"{API_PREFIX}/presence/default", headers=headers)
            assert second.status_code == 200, second.text
            assert second.json()["sentence"] == body["sentence"]

    asyncio.run(_run())
