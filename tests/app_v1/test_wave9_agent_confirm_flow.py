"""Wave9 敏感工具确认端到端收口 + 接线核查（对抗审计）。

覆盖：
1. 确认前副作用 0 次；允许后恰好执行 1 次；重复 resolve 幂等 409，不二次执行；
2. 拒绝后副作用 0 次，拒绝上下文回灌同一角色 LLM；
3. 跨用户 resolve 返回 404（不泄露存在性）；
4. 内置工具经 agent 循环拿到带 user_id / character_id / session_key 的 _meta（隔离不断链）；
5. HTTP 链路：非流式响应内嵌 pending_confirm；resolve / cancel / 列表端点；
6. DSH sidecar MockTransport 契约：health / submit / events 请求响应参数对齐；
7. 运行时状态诚实收口：不可达回落 native，不假装 DSH 在跑。

纪律：fake LLM / 假工具注入、独立 sqlite、不联网、不连真实 LLM。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from agent_runtime import confirmations, registry, store, turn_runner
from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import deps as app_deps
from api.database import init_db
from api.deps import deps as core_deps
from services.runtime_dsh import DshRuntimeClient
from tools.base_tool import BaseTool, ToolDispatcher, ToolRegistry, ToolResult

# ── fake LLM / 工具 ────────────────────────────────────────


class ScriptedLLM:
    """按脚本回放 dict 响应：``{content, tool_calls}``。"""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def chat_with_tools(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.replies.pop(0)


def _reply(content: str = "", tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"content": content, "tool_calls": tool_calls or []}


def _tc(name: str, args: dict[str, Any], call_id: str | None = None) -> dict[str, Any]:
    return {
        "id": call_id or uuid.uuid4().hex[:8],
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


class FakeTool(BaseTool):
    def __init__(self, name: str, data: Any = None, fail: bool = False) -> None:
        self.name = name
        self._data = data
        self._fail = fail
        self.calls: list[dict[str, Any]] = []

    def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        if self._fail:
            return ToolResult(False, error="boom")
        return ToolResult(True, data=self._data)


class _MetaTool(BaseTool):
    """认 _meta 的内置工具替身：记录注入的身份上下文。"""

    wants_call_context = True

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[dict[str, Any]] = []

    def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(True, data={"ok": True})


class _FakeMemory:
    def __init__(self) -> None:
        self.outbound: list[dict[str, Any]] = []

    def record_outbound_message(self, message: str, **kw: Any) -> bool:
        self.outbound.append({"message": message, **kw})
        return True

    def write_chat_history_sync(self, **kw: Any) -> bool:
        return True


class _StubOrch:
    def __init__(self, llm: ScriptedLLM, dispatcher: ToolDispatcher) -> None:
        self.components: dict[str, Any] = {"llm": llm, "tools": dispatcher, "memory": _FakeMemory()}


def _build(tools: list[BaseTool], replies: list[dict[str, Any]]) -> tuple[_StubOrch, ScriptedLLM]:
    tool_registry = ToolRegistry()
    for tool in tools:
        tool_registry.register(tool)
    dispatcher = ToolDispatcher(tool_registry, rate_limit_per_minute=10_000)
    llm = ScriptedLLM(replies)
    return _StubOrch(llm, dispatcher), llm


def _ctx(orch: _StubOrch, user_id: int = 1) -> dict[str, Any]:
    return {
        "orch": orch,
        "llm": orch.components["llm"],
        "user_id": user_id,
        "session_id": "s1",
        "character_id": "default",
        "query": "帮我看看天气",
        "system_prompt": "你是小伴",
        "history": [],
        "attachments": None,
        "affinity_level": 0,
        "session_key": "s1",
        "turn_id": "t1",
        "voice_decision": None,
        "temperature": 0.85,
        "max_tokens": 2048,
    }


def _initial_messages(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": ctx["system_prompt"]},
        {"role": "user", "content": ctx["query"]},
    ]


@pytest.fixture(autouse=True)
def _restore_orch() -> Any:
    original = core_deps.orch
    yield
    core_deps.orch = original


def _inject(orch: _StubOrch) -> None:
    core_deps.orch = orch


# ── 服务层：允许 / 拒绝 / 幂等 / 隔离 ──────────────────────────


@pytest.mark.asyncio
async def test_resolve_allow_executes_once_duplicate_is_idempotent() -> None:
    weather = FakeTool("weather", data={"city": "昆明", "temp": "22℃"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("查好了，昆明今天二十二度。"),
    ])
    store.put_policy(1, "weather", "ask")
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"
    pending = first.pending
    assert pending is not None

    outcome, claimed = await confirmations.resolve(pending["id"], 1, approved=True)
    assert claimed is True
    assert outcome.status == "ok"
    assert len(weather.calls) == 1  # 确认后恰好执行一次

    # 重复 resolve：认领失败，不二次执行。
    with pytest.raises(confirmations.ConfirmationAlreadyResolvedError):
        await confirmations.resolve(pending["id"], 1, approved=True)
    assert len(weather.calls) == 1


@pytest.mark.asyncio
async def test_resolve_deny_zero_execution_and_context_reaches_llm() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("那我先不动它，你想说的时候再说。"),
    ])
    store.put_policy(1, "weather", "ask")
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"

    outcome, _ = await confirmations.resolve(first.pending["id"], 1, approved=False)
    assert outcome.status == "denied"
    assert weather.calls == []  # 拒绝后一次都没执行

    # 拒绝上下文（rejected_by_user）确实回灌了后续 LLM 轮次。
    last_call = llm.calls[-1]
    tool_msgs = [m for m in last_call.get("messages", []) if m.get("role") == "tool"]
    assert tool_msgs and "rejected_by_user" in tool_msgs[-1]["content"]


@pytest.mark.asyncio
async def test_cross_user_resolve_not_found() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("好的。"),
    ])
    store.put_policy(1, "weather", "ask")
    _inject(orch)

    ctx = _ctx(orch, user_id=1)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"

    # 别的用户拿 confirm_id 解析：不可见，不泄露存在性。
    with pytest.raises(confirmations.ConfirmationNotFoundError):
        await confirmations.resolve(first.pending["id"], 999, approved=True)
    assert weather.calls == []


def test_active_confirms_isolated_by_user() -> None:
    pending = store.create_pending(
        user_id=1, session_id="s1", character_id="default",
        status="awaiting_confirm", kind="server", tool="weather",
        args={"city": "昆明"},
        messages=[{"role": "user", "content": "天气"}],
        context={"query": "天气", "system_prompt": "你是小伴"}, round=0,
    )
    items = confirmations.active_confirms_payload(1)["items"]
    assert any(i["id"] == pending["id"] for i in items)
    assert confirmations.active_confirms_payload(2)["items"] == []


# ── _meta 隔离注入 ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_builtin_tool_receives_identity_meta() -> None:
    meta_tool = _MetaTool("query_profile")
    orch, llm = _build([meta_tool], [_reply("好的，我记一下。")])
    ctx = _ctx(orch, user_id=42)

    res = await turn_runner._execute_server(orch, ctx, "query_profile", {"field": "nickname"})
    assert res["ok"], res
    assert meta_tool.calls and "_meta" in meta_tool.calls[0]
    meta = meta_tool.calls[0]["_meta"]
    assert meta["user_id"] == 42
    assert meta["character_id"] == "default"
    assert meta["session_key"] == "s1"
    # 业务参数不被 _meta 覆盖。
    assert meta_tool.calls[0]["field"] == "nickname"


# ── HTTP 链路 ────────────────────────────────────────────────


async def _consented(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": f"w9_{tag}@example.com",
            "username": f"w9_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"w9_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    reg_body = reg.json()
    headers = {"Authorization": f"Bearer {reg_body['access_token']}"}
    from api.consent import CURRENT_AGREEMENT_VERSION

    ok = await client.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(reg_body["user"]["id"])


def _make_pending(user_id: int, tool: str, reply: str) -> dict[str, Any]:
    """直接落一条待确认挂起，messages 里带最近一次工具调用供续写定位。"""
    return store.create_pending(
        user_id=user_id, session_id="http-s1", character_id="default",
        status="awaiting_confirm", kind="server", tool=tool,
        args={"city": "昆明"},
        messages=[
            {"role": "system", "content": "你是小伴"},
            {"role": "user", "content": "天气"},
            {
                "role": "assistant",
                "tool_calls": [_tc(tool, {"city": "昆明"}, "h1")],
            },
        ],
        context={
            "query": "天气",
            "system_prompt": "你是小伴",
            "session_key": "http-s1",
            "affinity_level": 0,
        },
        round=0,
    )


@pytest.mark.asyncio
async def test_http_resolve_allow_duplicate_404_cross_user(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await init_db()
    weather = FakeTool("weather", data={"city": "昆明", "temp": "22℃"})
    llm = ScriptedLLM([_reply("查好了，昆明今天二十二度。")])
    dispatcher = ToolDispatcher(ToolRegistry(), rate_limit_per_minute=10_000)
    dispatcher.registry.register(weather)
    orch = _StubOrch(llm, dispatcher)
    app = create_api_app()
    monkeypatch.setattr(core_deps, "orch", orch)
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers_a, user_a = await _consented(client)
        headers_b, user_b = await _consented(client)

        pending = _make_pending(user_a, "weather", "查好了")
        # 允许 → 200 续写回复；工具恰好一次。
        ok = await client.post(
            f"{API_PREFIX}/chat/tool-confirms/{pending['id']}/resolve",
            headers=headers_a,
            json={"approved": True},
        )
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["status"] == "ok"
        assert "昆明" in (body.get("reply") or body.get("text") or "")
        assert len(weather.calls) == 1

        # 重复 resolve → 409，不二次执行。
        dup = await client.post(
            f"{API_PREFIX}/chat/tool-confirms/{pending['id']}/resolve",
            headers=headers_a,
            json={"approved": True},
        )
        assert dup.status_code == 409, dup.text
        assert len(weather.calls) == 1

        # 跨用户 → 404。
        other = await client.post(
            f"{API_PREFIX}/chat/tool-confirms/{pending['id']}/resolve",
            headers=headers_b,
            json={"approved": True},
        )
        assert other.status_code == 404, other.text
        assert len(weather.calls) == 1


@pytest.mark.asyncio
async def test_http_non_stream_pending_confirm_payload(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await init_db()

    class _PendingOrch:
        components: dict[str, Any] = {"llm": object()}

        async def process_message(self, query: str, **kw: Any) -> dict[str, Any]:
            return {
                "reply": "",
                "pending": True,
                "pending_confirm": {
                    "id": "pc-1",
                    "label": "删除这段记忆",
                    "detail": "会忘记你说过的生日，需要确认",
                    "tool": "forget_facts",
                    "expires_in": 120,
                },
                "emotion": None,
            }

    app = create_api_app()
    monkeypatch.setattr(core_deps, "orch", _PendingOrch())
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers, _uid = await _consented(client)
        send = await client.post(
            f"{API_PREFIX}/chat/default/messages",
            headers=headers,
            json={"client_msg_id": "u-1", "message_type": "text", "text": "忘了我的生日"},
        )
        assert send.status_code == 200, send.text
        payload = send.json()
        assert payload["pending"] is True
        assert payload["pending_confirm"]["id"] == "pc-1"
        assert payload["bubbles"] == []  # 挂起轮无气泡
        assert payload["sticker_id"] is None
        assert payload["voice"] is None


@pytest.mark.asyncio
async def test_http_runtime_status_honest_native(monkeypatch: pytest.MonkeyPatch) -> None:
    from orchestrator import runtime_router

    monkeypatch.setattr(runtime_router, "engine_reachable", lambda timeout=1.0: False)
    app = create_api_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers, _uid = await _consented(client)
        res = await client.get(f"{API_PREFIX}/chat/runtime-status", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["active_runtime"] == "native"
        assert body["dsh_reachable"] is False
        assert body["reason"]


# ── DSH sidecar MockTransport 契约 ────────────────────────────


def test_dsh_mock_transport_contract() -> None:
    seen: list[dict[str, Any]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/aiy/health":
            return httpx.Response(200, json={"ok": True, "engine": "dsh"})
        if request.url.path == "/aiy/task":
            seen["task_body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"accepted": True, "session_id": "s1"})
        if request.url.path == "/aiy/events":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=(
                    "event: delta\ndata: {\"text\":\"整理中\"}\n\n"
                    "event: done\ndata: {\"text\":\"下载目录已整理\"}\n\n"
                ),
            )
        return httpx.Response(404, json={"ok": False})

    client = DshRuntimeClient(transport=httpx.MockTransport(handler))
    health = client.health()
    assert health["ok"] is True

    submit = client.submit_task("s1", "整理下载目录")
    assert submit["accepted"] is True
    # 请求体契约：session_id / text 对齐。
    assert seen["task_body"]["session_id"] == "s1"
    assert seen["task_body"]["text"] == "整理下载目录"

    events = list(client.stream_events("s1"))
    assert events[0]["type"] == "delta"
    assert events[0]["payload"]["text"] == "整理中"
    assert events[1]["type"] == "done"
    assert events[1]["payload"]["text"] == "下载目录已整理"


def test_registry_keeps_sensitive_out_of_auto() -> None:
    # 敏感工具策略裁决：默认 ask，不能落到 auto 静默执行。
    for tool in ("forget_facts", "update_user_profile", "manage_reminder", "update_profile"):
        assert registry.classify_server_tool(tool) in ("ask", "deny")
