"""角色草稿预览域回归测试（POST /api/app/v1/characters/preview）。

覆盖：
- 提示词含 JSON 花括号时 `.format(...)` 不炸（曾因未转义 `{` 导致线上 500 KeyError）；
- 真打（假）模型后返回可编辑草稿：字段齐全、列表已去标点、source=ai-chat；
- 模型返回非 JSON → 可重试错误信封（APP_INTERNAL）；
- 未同意协议 → 403 信封（APP_CONSENT_REQUIRED）。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.database import init_db

_PERSONA_JSON = (
    "```json\n"
    '{"name":"林小满","relationship":"老同学",'
    '"description":"在巷口开咖啡店的女孩，午后总在窗边擦杯子。",'
    '"personality":"温柔，慢热，偶尔嘴硬",'
    '"speaking_style":"句子短，爱用语气词，会主动反问",'
    '"anchors":["慢慢来","别急","喝点什么"],'
    '"example_dialogues":["你来了呀，坐吧，今天想喝点什么？","慢慢来，我等你。"]}\n'
    "```"
)


class _FakeLLM:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def chat(self, *, query: str = "", **kwargs: Any) -> str:
        self.calls.append({"query": query, **kwargs})
        return self.replies.pop(0) if self.replies else ""


class _FakeOrch:
    def __init__(self, replies: list[str]) -> None:
        self.llm = _FakeLLM(replies)
        self.components: dict[str, Any] = {"llm": self.llm}


def _patch_orch(monkeypatch: pytest.MonkeyPatch, replies: list[str]) -> _FakeOrch:
    """必须在 create_api_app() 之后调用——工厂内的 deps.set_deps 会把 orch 重置为 None。"""
    from api.deps import deps as core_deps

    orch = _FakeOrch(replies)
    monkeypatch.setattr(core_deps, "orch", orch)
    return orch


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"prev_{tag}@example.com",
            "username": f"prev_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"prev_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


async def _consent(c: httpx.AsyncClient, headers: dict[str, str]) -> None:
    boot = await c.get(f"{API_PREFIX}/bootstrap", headers=headers)
    assert boot.status_code == 200, boot.text
    r = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": boot.json()["agreement_version"]},
    )
    assert r.status_code == 200, r.text


async def test_preview_formats_prompt_and_returns_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        orch = _patch_orch(monkeypatch, [_PERSONA_JSON])
        headers = await _register(c)
        await _consent(c, headers)

        r = await c.post(
            f"{API_PREFIX}/characters/preview",
            headers=headers,
            json={
                "description": "巷口咖啡店的女孩，温柔慢热",
                "archetype": "温柔",
                "history": [
                    {"role": "user", "text": "她叫小满"},
                    {"role": "assistant", "text": "好的，还有吗"},
                ],
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert "reply" in body and "林小满" in body["reply"]

        draft = body["draft"]
        assert draft["name"] == "林小满"
        assert draft["relationship"] == "老同学"
        assert draft["source"] == "ai-chat"
        assert draft["avatar_url"] == ""
        assert draft["anchors"] == ["慢慢来", "别急", "喝点什么"]
        # 列表项已去掉标点与括号动作
        assert draft["example_dialogues"]
        for line in draft["example_dialogues"]:
            assert not any(p in line for p in "，。？！…,.?!")

        # 提示词确实带上了用户描述与历史对话，且花括号转义正确
        prompt = orch.llm.calls[0]["query"]
        assert "巷口咖啡店的女孩，温柔慢热" in prompt
        assert "之前的对话" in prompt
        assert '"name":"2-4 个字的名字' in prompt


async def test_preview_rejects_non_json_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, ["我想了想，不告诉你。"])
        headers = await _register(c)
        await _consent(c, headers)
        r = await c.post(
            f"{API_PREFIX}/characters/preview",
            headers=headers,
            json={"description": "随便一个女孩", "archetype": "温柔", "history": []},
        )
        assert r.status_code == 500, r.text
        assert r.json()["error_code"] == "APP_INTERNAL"


async def test_preview_retries_once_on_malformed_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        orch = _patch_orch(monkeypatch, ["不是 JSON，抱歉", _PERSONA_JSON])
        headers = await _register(c)
        await _consent(c, headers)
        r = await c.post(
            f"{API_PREFIX}/characters/preview",
            headers=headers,
            json={"description": "巷口咖啡店的女孩", "archetype": "温柔", "history": []},
        )
        assert r.status_code == 200, r.text
        assert r.json()["draft"]["name"] == "林小满"
        assert len(orch.llm.calls) == 2
        assert "上一次的输出不是合法的 JSON" in orch.llm.calls[1]["query"]


async def test_preview_retries_when_name_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        orch = _patch_orch(
            monkeypatch,
            ['{"name":"","description":"没有名字的草稿"}', _PERSONA_JSON],
        )
        headers = await _register(c)
        await _consent(c, headers)
        r = await c.post(
            f"{API_PREFIX}/characters/preview",
            headers=headers,
            json={"description": "巷口咖啡店的女孩", "archetype": "温柔", "history": []},
        )
        assert r.status_code == 200, r.text
        assert r.json()["draft"]["name"] == "林小满"
        assert len(orch.llm.calls) == 2


def test_extract_persona_tolerates_fences_chatter_and_trailing_comma() -> None:
    from api.app_v1.routes_characters import _extract_persona

    assert _extract_persona('{"name":"小满"}') == {"name": "小满"}
    assert _extract_persona('好的：\n```json\n{"name":"小满",}\n```\n希望你喜欢') == {
        "name": "小满"
    }
    assert _extract_persona('前情提要 {"name":"小满"} 收尾') == {"name": "小满"}
    assert _extract_persona("没有 JSON") is None
    assert _extract_persona("") is None


async def test_preview_requires_consent(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, [_PERSONA_JSON])
        headers = await _register(c)
        r = await c.post(
            f"{API_PREFIX}/characters/preview",
            headers=headers,
            json={"description": "随便一个女孩", "archetype": "温柔", "history": []},
        )
        assert r.status_code == 403, r.text
        assert r.json()["error_code"] == "APP_CONSENT_REQUIRED"
