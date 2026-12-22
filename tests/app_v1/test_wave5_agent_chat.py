"""Wave5 聊天内多步智能体循环回归（1.9.1）。

方向纠偏后：不做独立工作台页面，能力落在正常角色单聊里——模型自己判断并
调用工具、多步循环、再用人格口吻回答。本文件覆盖：

1. 多步循环：天气 → 搜索 → 最终回复；工具结果回灌同一人格；
2. SSE 极轻事件：tool_status start/done，done 带真实来源 sources；
3. 敏感工具：不自动执行，发 tool_confirm 信号；
4. 工具失败自然降级：不抛错、继续出最终回复；
5. 文件解析：txt / docx 解析注入上下文；解析失败自然说明，不假装读过；
6. HTTP 链路：上传 file 附件 → file 消息入站，解析文本真实到达编排器；
   流式事件透传 tool_status 与 done.sources。

纪律：fake LLM 注入、独立 sqlite、不联网、不连真实 LLM。
"""

from __future__ import annotations

import base64
import io
import json
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from agent_runtime import file_parser
from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX
from api.app_v1 import deps as app_deps
from api.database import init_db
from orchestrator.optimized_orchestrator import OptimizedOrchestrator
from shisi.memory.legacy.structured_memory import StructuredMemory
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
    """可编排成功 / 失败结果的假内置工具。"""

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


class _StubOrch:
    """最小编排器：只挂组件 + 复用真实的工具循环 / 调度方法。"""

    def __init__(self, llm: Any, registry: ToolRegistry, dispatcher: ToolDispatcher) -> None:
        self.components: dict[str, Any] = {"llm": llm, "tools": dispatcher}

    _run_agent_turn = OptimizedOrchestrator._run_agent_turn
    _dispatch_tool_call = OptimizedOrchestrator._dispatch_tool_call


def _build_orch(tools: list[FakeTool]) -> tuple[_StubOrch, ScriptedLLM]:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    dispatcher = ToolDispatcher(registry)
    llm = ScriptedLLM([])
    return _StubOrch(llm, registry, dispatcher), llm


def _events_by_type(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for ev in events:
        out.setdefault(ev.get("type") or "", []).append(ev)
    return out


# ── 单元：多步循环 / 事件 / 确认 / 降级 ────────────────────


@pytest.mark.asyncio
async def test_multi_step_weather_search_loop_feeds_persona() -> None:
    weather = FakeTool("weather", data={"city": "昆明", "temp": "22℃"})
    search = FakeTool(
        "search",
        data=[{"title": "昆明天气", "href": "https://example.com/weather"}],
    )
    orch, llm = _build_orch([weather, search])
    llm.replies = [
        _reply("", [_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("", [_tc("search", {"query": "昆明 天气"}, "s1")]),
        _reply("昆明今天晴，挺适合出门。"),
    ]

    reply, used, events = await orch._run_agent_turn(
        llm,
        query="今天昆明天气怎么样",
        system_prompt="你是小伴",
        history=[],
        session_key="s1",
        user_id=1,
        character_id="default",
    )

    assert used is True
    assert reply == "昆明今天晴，挺适合出门。"
    grouped = _events_by_type(events)
    starts = [e for e in grouped["tool_status"] if e["phase"] == "start"]
    dones = [e for e in grouped["tool_status"] if e["phase"] == "done"]
    assert [e["label"] for e in starts] == ["正在查天气", "正在查资料"]
    assert len(dones) == 2
    # search 结果带真实来源；天气结果无来源。
    assert dones[0]["sources"] == []
    assert dones[1]["sources"] == [{"title": "昆明天气", "url": "https://example.com/weather"}]
    # 工具结果确实回灌给下一轮模型。
    assert len(llm.calls) == 3
    second_msgs = llm.calls[1].get("messages") or []
    tool_payloads = [m for m in second_msgs if m.get("role") == "tool"]
    assert tool_payloads and "昆明" in tool_payloads[0]["content"]


@pytest.mark.asyncio
async def test_sensitive_tool_emits_confirm_and_does_not_execute() -> None:
    from agent_runtime import store

    forget = FakeTool("forget_facts", data={"ok": True})
    orch, llm = _build_orch([forget])
    llm.replies = [
        _reply("", [_tc("forget_facts", {"fact_id": "f1"}, "c1")]),
    ]

    reply, used, events = await orch._run_agent_turn(
        llm,
        query="把我记得的那条生日忘了",
        system_prompt="你是小伴",
        history=[],
        session_key="s1",
        user_id=1,
        character_id="default",
    )

    grouped = _events_by_type(events)
    confirms = grouped.get("tool_confirm", [])
    assert len(confirms) == 1
    confirm = confirms[0]
    assert confirm["tool"] == "forget_facts"
    assert "忘记" in confirm["label"]
    assert confirm["expires_in"] == store.PENDING_TTL_SECONDS
    # 敏感工具未被调度执行。
    assert forget.calls == []
    # 挂起持久化：按 owner 可重新加载待确认记录。
    pending = store.get_pending(confirm["id"], 1)
    assert pending is not None
    assert pending["status"] == "awaiting_confirm"
    assert pending["tool"] == "forget_facts"
    assert pending["messages"]
    # 本轮挂起：回复为空，不回退普通生成“等待确认”假回复。
    assert reply == ""
    assert used is True


@pytest.mark.asyncio
async def test_tool_failure_degrades_without_crash() -> None:
    weather = FakeTool("weather", fail=True)
    orch, llm = _build_orch([weather])
    llm.replies = [
        _reply("", [_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("这会儿我查不到天气，晚点再看看好不好。"),
    ]

    reply, used, events = await orch._run_agent_turn(
        llm,
        query="天气咋样",
        system_prompt="你是小伴",
        history=[],
        session_key="s1",
        user_id=1,
        character_id="default",
    )

    assert used is True
    assert reply.startswith("这会儿我查不到天气")
    grouped = _events_by_type(events)
    dones = [e for e in grouped["tool_status"] if e["phase"] == "done"]
    assert len(dones) == 1 and dones[0]["sources"] == []


# ── 单元：文件解析 ─────────────────────────────────────────


def test_parse_txt_utf8_and_context_block() -> None:
    data = "第一段：项目要做情感陪伴。\n第二段：支持天气和搜索。".encode()
    text, error = file_parser.parse_file("note.txt", data, "text/plain")
    assert error == ""
    assert "情感陪伴" in text and "天气" in text

    block = file_parser.file_context_block("note.txt", data, "text/plain")
    assert block["parse_error"] == ""
    assert block["text"].startswith("[文件：note.txt]")
    assert "情感陪伴" in block["text"]


def test_parse_docx_via_stdlib_zipfile() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", "<w:p>你好，这是文档里的句子。</w:p>")
    text, error = file_parser.parse_file("plan.docx", buf.getvalue())
    assert error == ""
    assert "你好" in text and "句子" in text


def test_parse_failure_natural_note_without_pretending() -> None:
    # 不可执行 / 二进制 / 损坏文档：返回错误标记，上下文带自然说明。
    text, error = file_parser.parse_file("evil.exe", b"MZ fake")
    assert error.startswith("unsupported_type")
    assert text == ""

    block = file_parser.file_context_block("broken.docx", b"not a zip", "application/msword")
    assert block["parse_error"] != ""
    assert "读不出来" in block["text"]
    assert block["filename"] == "broken.docx"


def test_allowed_file_rejects_executable_and_binary() -> None:
    assert file_parser.allowed_file("a.txt", "text/plain") is True
    assert file_parser.allowed_file("a.pdf", "application/pdf") is True
    assert file_parser.allowed_file("a.exe", "application/x-dosexec") is False
    assert file_parser.allowed_file("a.png", "image/png") is False


# ── HTTP：上传 / 入站注入 / 流式事件 ──────────────────────


async def _consented(c: httpx.AsyncClient) -> dict[str, str]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"w5_{tag}@example.com",
            "username": f"w5_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"w5_{tag}",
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


class _HttpOrch:
    """HTTP 假编排器：记录入站 query，写两行历史；可脚本化流式事件。"""

    def __init__(self, sm: StructuredMemory) -> None:
        self.sm = sm
        self.calls: list[dict[str, Any]] = []
        self.stream_events: list[dict[str, Any]] = []
        self.components: dict[str, Any] = {"llm": object(), "memory": type("M", (), {"structured_memory": sm})()}

    def _write_rows(self, query: str, session_id: str, cid: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.sm.get_connection() as conn:
            for role, content in (("user", query), ("assistant", "看完了，我跟你说。")):
                conn.execute(
                    "INSERT INTO chat_history(role, content, session_id, character_id, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (role, content, session_id, cid, stamp),
                )

    async def process_message(self, query: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"query": query, **kw})
        self._write_rows(query, str(kw.get("session_id") or ""), str(kw.get("character_id") or ""))
        return {"reply": "看完了，我跟你说。", "emotion": {"label": "HAPPY"}}

    def process_message_stream(self, query: str, **kw: Any):
        self.calls.append({"query": query, **kw})
        self._write_rows(query, str(kw.get("session_id") or ""), str(kw.get("character_id") or ""))

        async def _gen():
            for ev in self.stream_events:
                yield ev
            yield {"type": "done", "reply": "看完了，我跟你说。", "emotion": {"label": "HAPPY"}}

        return _gen()


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


async def _client(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[httpx.AsyncClient, _HttpOrch]:
    await init_db()
    sm = StructuredMemory(str(tmp_path / "w5.sqlite3"))
    orch = _HttpOrch(sm)
    # 必须先建 app（app_factory 会 set_deps），再用假编排器覆盖 orch。
    app = create_api_app()
    from api.deps import deps as core_deps

    monkeypatch.setattr(core_deps, "orch", orch)
    monkeypatch.setattr(app_deps, "character_card", lambda cid: {"id": cid, "name": "十四"})
    monkeypatch.setattr(app_deps, "visible_character_ids", lambda user: ["default"])
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return client, orch


@pytest.mark.asyncio
async def test_file_upload_and_inbound_inject_parsed_text(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, orch = await _client(tmp_path, monkeypatch)
    async with client:
        headers = await _consented(client)
        body = "会议要点：一、情绪陪伴优先；二、接入天气与搜索。"
        b64 = base64.b64encode(body.encode("utf-8")).decode()
        up = await client.post(
            f"{API_PREFIX}/media/upload",
            headers=headers,
            json={"kind": "file", "mime": "text/plain", "filename": "notes.txt", "data_base64": b64},
        )
        assert up.status_code == 200, up.text
        media = up.json()
        assert media["kind"] == "file" and media["filename"] == "notes.txt"

        send = await client.post(
            f"{API_PREFIX}/chat/default/messages",
            headers=headers,
            json={"client_msg_id": "u-1", "message_type": "file", "media_id": media["media_id"],
                  "text": "帮我总结下这份要点"},
        )
        assert send.status_code == 200, send.text
        inbound_query = orch.calls[0]["query"]
        assert "[文件：notes.txt]" in inbound_query
        assert "情绪陪伴" in inbound_query and "天气" in inbound_query
        # 历史 DTO 带回 media_filename。
        history = await client.get(f"{API_PREFIX}/chat/default/thread", headers=headers)
        assert history.status_code == 200, history.text
        user_rows = [m for m in history.json()["messages"] if m["sender"]["kind"] == "user"]
        assert user_rows and user_rows[-1]["media_filename"] == "notes.txt"


@pytest.mark.asyncio
async def test_file_parse_failure_still_delivers_naturally(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, orch = await _client(tmp_path, monkeypatch)
    async with client:
        headers = await _consented(client)
        # 扩展名是 docx，但字节是损坏内容：解析失败走自然说明。
        b64 = base64.b64encode(b"not a real zip document").decode()
        up = await client.post(
            f"{API_PREFIX}/media/upload",
            headers=headers,
            json={"kind": "file", "mime": "application/msword", "filename": "broken.docx",
                  "data_base64": b64},
        )
        assert up.status_code == 200, up.text
        media = up.json()

        send = await client.post(
            f"{API_PREFIX}/chat/default/messages",
            headers=headers,
            json={"client_msg_id": "u-2", "message_type": "file", "media_id": media["media_id"]},
        )
        assert send.status_code == 200, send.text
        inbound_query = orch.calls[0]["query"]
        assert "[文件：broken.docx]" in inbound_query
        assert "读不出来" in inbound_query


@pytest.mark.asyncio
async def test_stream_forwards_tool_status_and_done_sources(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, orch = await _client(tmp_path, monkeypatch)
    orch.stream_events = [
        {"type": "tool_status", "phase": "start", "label": "正在查天气"},
        {
            "type": "tool_status",
            "phase": "done",
            "label": "正在查天气",
            "sources": [{"title": "昆明天气", "url": "https://example.com/weather"}],
        },
    ]
    async with client:
        headers = await _consented(client)
        resp = await client.post(
            f"{API_PREFIX}/chat/default/stream",
            headers=headers,
            json={"text": "今天天气怎么样"},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse(resp.text)
        statuses = [e for e in events if e.get("type") == "tool_status"]
        assert len(statuses) == 2
        assert statuses[0]["phase"] == "start" and statuses[0]["label"] == "正在查天气"
        assert statuses[1]["phase"] == "done"
        assert statuses[1]["sources"] == [{"title": "昆明天气", "url": "https://example.com/weather"}]
        done = [e for e in events if e.get("type") == "done"]
        assert done and done[0]["sources"] == [
            {"title": "昆明天气", "url": "https://example.com/weather"}
        ]


@pytest.mark.asyncio
async def test_stream_tool_confirm_signal_passes_through(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, orch = await _client(tmp_path, monkeypatch)
    orch.stream_events = [
        {"type": "tool_confirm", "id": "c1", "label": "要忘记这条记忆吗？", "detail": '{"fact_id":"f1"}'},
    ]
    async with client:
        headers = await _consented(client)
        resp = await client.post(
            f"{API_PREFIX}/chat/default/stream",
            headers=headers,
            json={"text": "把我记得的那条生日忘了"},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse(resp.text)
        confirms = [e for e in events if e.get("type") == "tool_confirm"]
        assert len(confirms) == 1
        assert confirms[0]["id"] == "c1" and "忘记" in confirms[0]["label"]
