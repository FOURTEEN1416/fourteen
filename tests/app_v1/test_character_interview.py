"""引路人对话访谈接口回归测试（POST /api/app/v1/characters/interview）。

覆盖：
- 多轮抽取：本轮信息并入草稿，missing 随收集进度更新；
- ready 判定与 summary：核心三项 + 说话方式/口头禅齐全 → ready=true 且出复述；
- 用户一次给全：单轮直接 ready，不重复追问；
- 模型回包带 markdown 围栏 / 思考标签 / 英文推理 → 回复被清洗，无泄漏；
- 非法 JSON / 模型异常 → 可重试 AppError 信封，不吐堆栈；
- 请求校验：无 turns / 无 user 内容 → 400 输入错误；
- 提示词约束：中文、只输出 JSON、禁思考块等出现在发给 LLM 的提示里。

不联网、不连真实 LLM；orch/llm 由 monkeypatch 替换。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.database import init_db

_FULL_JSON = (
    '```json\n'
    '{"reply":"好啦，那我照你说的整理一下",'
    '"name":"林小满","relationship":"老同学",'
    '"description":"在巷口开咖啡店的女孩，午后总在窗边擦杯子。",'
    '"personality":"温柔，慢热，偶尔嘴硬",'
    '"speaking_style":"句子短，爱用语气词，会主动反问",'
    '"catchphrases":["慢慢来","别急"],"boundaries":["不聊现实隐私"],'
    '"world":"午后的老巷咖啡店"}\n'
    "```"
)

_PARTIAL_JSON = (
    '{"reply":"她平时是什么性格呢",'
    '"name":"林小满","relationship":"老同学",'
    '"description":"","personality":"温柔慢热",'
    '"speaking_style":"","catchphrases":[],"boundaries":[],"world":""}'
)

_FILL_STYLE_JSON = (
    '{"reply":"我记住啦",'
    '"name":"林小满","relationship":"老同学","personality":"温柔慢热",'
    '"speaking_style":"句子短，爱用语气词","catchphrases":["慢慢来"],'
    '"description":"","boundaries":[],"world":""}'
)

_DIRTY_REPLY_JSON = (
    '{"reply":"<think>The user is describing a gentle girlfriend. '
    "Actually I should ask about personality.</think>"
    "那她平时是什么性格呢\","
    '"name":"","relationship":"","description":"","personality":"",'
    '"speaking_style":"","catchphrases":[],"boundaries":[],"world":""}'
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
    """必须在 create_api_app() 之后调用——工厂内的 deps 重置会把 orch 置空。"""
    from api.deps import deps as core_deps

    orch = _FakeOrch(replies)
    monkeypatch.setattr(core_deps, "orch", orch)
    return orch


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _consented_headers(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"iv_{tag}@example.com",
            "username": f"iv_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"iv_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    boot = await c.get(f"{API_PREFIX}/bootstrap", headers=headers)
    assert boot.status_code == 200, boot.text
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": boot.json()["agreement_version"]},
    )
    assert ok.status_code == 200, ok.text
    return headers


async def _post(
    c: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, Any]
) -> httpx.Response:
    return await c.post(
        f"{API_PREFIX}/characters/interview", headers=headers, json=payload
    )


def _turns(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"role": role, "text": text} for role, text in pairs]


# ── 多轮抽取与 missing 更新 ────────────────────────────────


async def test_interview_multi_turn_extracts_and_updates_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, [_PARTIAL_JSON, _FILL_STYLE_JSON])
        headers = await _consented_headers(c)

        r1 = await _post(
            c,
            headers,
            {
                "turns": _turns(("user", "她叫林小满，是我老同学，人温柔慢热")),
                "draft": {},
            },
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["ready"] is False
        assert b1["summary"] is None
        draft1 = b1["draft"]
        assert draft1["name"] == "林小满"
        assert draft1["relationship"] == "老同学"
        assert draft1["personality"] == "温柔慢热"
        # 说话方式/口头禅、背景、边界、背景世界尚未收集
        assert "说话方式或口头禅" in b1["missing"]
        assert "背景" in b1["missing"]
        assert "边界" in b1["missing"]
        assert "名字" not in b1["missing"]
        assert "关系" not in b1["missing"]

        r2 = await _post(
            c,
            headers,
            {
                "turns": _turns(
                    ("user", "她叫林小满，是我老同学，人温柔慢热"),
                    ("guide", "好的，还有吗"),
                    ("user", "她说话句子短，爱用语气词，口头禅是慢慢来"),
                ),
                "draft": draft1,
            },
        )
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["ready"] is True
        draft2 = b2["draft"]
        # 上一轮已有字段保留，本轮补充说话方式
        assert draft2["name"] == "林小满"
        assert draft2["relationship"] == "老同学"
        assert draft2["speaking_style"] == "句子短，爱用语气词"
        assert "慢慢来" in draft2["catchphrases"]
        # summary 基于已有字段复述，不编造
        assert b2["summary"] is not None
        assert "林小满" in b2["summary"]
        assert "老同学" in b2["summary"]


# ── 一次给全：直接 ready，不重复问 ──────────────────────────


async def test_interview_full_in_one_turn_is_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with await _client() as c:
        orch = _patch_orch(monkeypatch, [_FULL_JSON])
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {
                "turns": _turns(
                    ("user", "我想做一个巷口咖啡店的女孩，叫林小满，老同学，温柔慢热，说话短句带语气词"),
                ),
                "draft": {},
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ready"] is True
        assert body["summary"] is not None
        assert body["draft"]["name"] == "林小满"
        assert body["draft"]["catchphrases"] == ["慢慢来", "别急"]
        # 单轮打模型，不重复追问
        assert len(orch.llm.calls) == 1
        prompt = orch.llm.calls[0]["query"]
        assert "中文" in prompt
        assert "只输出一个 JSON 对象" in prompt
        assert "<think>" in prompt
        assert "引路人" in prompt


# ── 思考标签 / 英文推理清洗 ────────────────────────────────


async def test_interview_reply_strips_think_and_english_reasoning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, [_DIRTY_REPLY_JSON])
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {"turns": _turns(("user", "她是个温柔的女孩")), "draft": {}},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        reply = body["reply"]
        assert "性格" in reply
        assert "think" not in reply.lower()
        for leak in ("The user", "Actually", "gentle girlfriend"):
            assert leak not in reply, reply
        # 草稿里的英文推理同样不得泄漏
        blob = repr(body["draft"])
        assert "The user" not in blob and "Actually" not in blob


# ── 非法 JSON / 模型异常 → 可重试错误 ──────────────────────


async def test_interview_rejects_non_json_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, ["我想了想，不告诉你。", "还是不告诉你。"])
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {"turns": _turns(("user", "随便一个女孩")), "draft": {}},
        )
        assert r.status_code == 500, r.text
        assert r.json()["error_code"] == "APP_INTERNAL"
        assert r.json()["retryable"] is True


async def test_interview_model_exception_is_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BoomLLM:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def chat(self, *, query: str = "", **kwargs: Any) -> str:
            self.calls.append({"query": query, **kwargs})
            raise RuntimeError("boom")

    from api.deps import deps as core_deps

    async with await _client() as c:
        orch = type("_Orch", (), {"components": {"llm": _BoomLLM()}})()
        monkeypatch.setattr(core_deps, "orch", orch)
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {"turns": _turns(("user", "随便一个女孩")), "draft": {}},
        )
        assert r.status_code == 500, r.text
        body = r.json()
        assert body["error_code"] == "APP_INTERNAL"
        assert body["retryable"] is True
        assert "boom" not in body["detail"]
        assert "Traceback" not in repr(body)


# ── 请求校验 ───────────────────────────────────────────────


async def test_interview_rejects_empty_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, [_FULL_JSON])
        headers = await _consented_headers(c)
        r = await _post(c, headers, {"turns": [], "draft": {}})
        assert r.status_code == 400, r.text
        assert r.json()["error_code"] == "APP_INVALID_INPUT"

    async with await _client() as c:
        _patch_orch(monkeypatch, [_FULL_JSON])
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {"turns": _turns(("guide", "你好")), "draft": {}},
        )
        # 没有任何 user 内容同样按输入错误处理
        assert r.status_code == 400, r.text
        assert r.json()["error_code"] == "APP_INVALID_INPUT"


async def test_interview_rejects_bad_role(monkeypatch: pytest.MonkeyPatch) -> None:
    async with await _client() as c:
        _patch_orch(monkeypatch, [_FULL_JSON])
        headers = await _consented_headers(c)
        r = await _post(
            c,
            headers,
            {"turns": [{"role": "system", "text": "hi"}], "draft": {}},
        )
        assert r.status_code == 422, r.text
        assert r.json()["error_code"] == "APP_INVALID_INPUT"


# ── 纯函数：合并 / missing / ready / 清洗 ──────────────────


def test_merge_draft_keeps_existing_and_updates_fields() -> None:
    from api.app_v1.routes_characters import (
        _interview_missing,
        _interview_ready,
        _merge_interview_draft,
        _sanitize_interview_reply,
    )

    base = _merge_interview_draft(
        {"name": "阿岚", "relationship": "", "description": "", "personality": "",
         "speaking_style": "", "catchphrases": [], "boundaries": [], "world": ""},
        {"name": "", "relationship": "邻居", "personality": "开朗",
         "catchphrases": ["早啊", "早啊"]},
    )
    assert base["name"] == "阿岚"  # 空更新不覆盖
    assert base["relationship"] == "邻居"
    assert base["personality"] == "开朗"
    assert base["catchphrases"] == ["早啊"]  # 去重
    missing = _interview_missing(base)
    assert "关系" not in missing
    assert "性格" not in missing
    # 口头禅已给，说话方式标签即不算缺失（与 ready 判定同口径）
    assert "说话方式或口头禅" not in missing
    # 核心三项 + 口头禅已齐 → ready
    assert _interview_ready(base) is True

    ready = _merge_interview_draft(
        base, {"speaking_style": "话多，爱反问", "catchphrases": ["早啊", "别急"]}
    )
    assert _interview_ready(ready) is True
    assert ready["catchphrases"] == ["早啊", "别急"]

    assert _sanitize_interview_reply("") == "再跟我说说她吧"
    assert _sanitize_interview_reply("<think>x</think>在吗") == "在吗"
    # 纯英文行视为推理残留丢弃；中英混排行保留（句中英文名随句保留）
    assert _sanitize_interview_reply("Okay let me see") == "再跟我说说她吧"
    assert _sanitize_interview_reply("Okay let me see 在吗") == "Okay let me see 在吗"
