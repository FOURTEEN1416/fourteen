"""bootstrap 文案真实化测试（I1：投影层不外露实现说明）。

只验证投影与文案：不发真实对话、不依赖外部 LLM key。
夹具复用 test_auth_app_flow.py 的 client 与 token 获取方式。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.app_v1 import store
from api.database import init_db


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _unique() -> tuple[str, str]:
    tag = uuid.uuid4().hex[:10]
    return f"bootcopy_{tag}", f"bootcopy_{tag}@example.com"


_BANNED_TAGLINE = ("内置", "默认人设", "Web", "API")


def test_bootstrap_copy_is_product_language() -> None:
    async def _run() -> None:
        async with await _client() as c:
            username, email = _unique()
            reg = await c.post(
                "/api/auth/register",
                json={
                    "email": email,
                    "username": username,
                    "password": "Passw0rd!123",
                    "display_name": username,
                },
            )
            assert reg.status_code == 200, reg.text
            user_id = int(reg.json()["user"]["id"])

            login = await c.post(
                "/api/auth/login",
                json={"login": email, "password": "Passw0rd!123"},
            )
            assert login.status_code == 200, login.text
            token = login.json()["access_token"]

            # 一个没起名字的群：名字回落到产品词，头像栈回成员 id 列表。
            store.put_group(user_id, "g_copy_test", "", ["shisi", "alan"])

            boot = await c.get(
                "/api/app/v1/bootstrap",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert boot.status_code == 200, boot.text
            body = boot.json()

            # 角色：tagline 非空且不含实现说明词汇；关系/章节不外露标识。
            for char in body["characters"]:
                tagline = str(char["tagline"] or "")
                assert tagline, f"tagline 为空：{char['id']}"
                for banned in _BANNED_TAGLINE:
                    assert banned not in tagline, f"tagline 出现禁用词 {banned}：{tagline}"
                assert str(char["relationship"] or "").strip(), "relationship 为空"
                chapter = str(char.get("chapter") or "")
                assert not chapter.startswith("chapter_"), f"chapter 回落到了 id：{chapter}"
                assert chapter != char["id"], "chapter 回落到了角色 id"

            # 单聊会话：标题非空。
            for conv in body["conversations"]:
                assert str(conv["title"] or "").strip(), f"会话标题为空：{conv.get('thread_id')}"

            # 群：名字非空；头像栈是成员 id 列表而非空串占位。
            for group in body["groups"]:
                assert str(group["name"] or "").strip(), "群名非空"
                assert group["avatar_stack"] == group["member_ids"]
                assert all(
                    str(uid) for uid in group["avatar_stack"]
                ), "avatar_stack 不应含空串占位"

    asyncio.run(_run())
