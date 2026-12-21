"""Wave4 内置 Agent 工作台 L2 回归。

纪律：fake LLM 注入、独立 sqlite、不联网、不连真实 LLM。
覆盖：
1. 工具列表默认 ask；auto/deny 持久化；敏感工具禁止 auto；
2. 多步任务（server 工具多轮后 final），final_answer 落库，列表 / 详情正确；
   max_steps 上限截断；
3. 审批流：ask 暂停 → approve allow 继续 → completed；deny 不执行；
   remember 写 auto（非敏感）；sensitive remember 不生效；
4. client 工具：暂停 awaiting_client → client-result → 继续完成；
5. interject 排队并进入下一轮 LLM messages；cancel；
6. MCP demo：tools/list、tools/call 真实 JSON-RPC；任务调用 mcp 工具成功；
   用户配置 MCP CRUD + refresh（fake transport）；
7. 用户隔离：B 读不到 A 的任务 / 审批 / audit / 政策；
8. 审计表有记录；goal 入参校验。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from agent_runtime import engine, registry, store
from api.app_factory import create_api_app
from api.database import init_db

# ── fake LLM ──────────────────────────────────────────────


class ScriptedLLM:
    """按脚本回放 dict 响应：``{content, tool_calls}``。"""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def chat_with_tools(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.replies.pop(0)


def _reply(content: str = "", tool_calls: list[dict] | None = None) -> dict[str, Any]:
    return {"content": content, "tool_calls": tool_calls or []}


def _tc(name: str, args: dict[str, Any], call_id: str | None = None) -> dict[str, Any]:
    return {
        "id": call_id or uuid.uuid4().hex[:8],
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── 夹具 ─────────────────────────────────────────────────


@pytest.fixture
async def client():
    await init_db()
    app = create_api_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def tokens(client: httpx.AsyncClient) -> tuple[str, str]:
    async def _register() -> str:
        tag = uuid.uuid4().hex[:10]
        r = await client.post(
            "/api/auth/register",
            json={
                "email": f"agent_{tag}@example.com",
                "username": f"agent_{tag}",
                "password": "Passw0rd!123",
                "display_name": f"u{tag}",
            },
        )
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    return await _register(), await _register()


@pytest.fixture
def inject_llm():
    holder: dict[str, Any] = {}
    engine.set_agent_llm_factory(lambda: holder["llm"])
    yield holder
    engine.set_agent_llm_factory(None)
    engine.set_mcp_transport(None)


# ── 1. 权限中心 ───────────────────────────────────────────


async def test_tools_default_ask_policy_persist_and_sensitive_guard(
    client: httpx.AsyncClient, tokens: tuple[str, str]
) -> None:
    a, _ = tokens
    r = await client.get("/api/app/v1/agent/tools", headers=_auth(a))
    assert r.status_code == 200, r.text
    items = {it["name"]: it for it in r.json()["items"]}
    assert items["agent_world_state"]["policy"] == "ask"
    assert items["client_device_tap"]["sensitive"] is True

    r = await client.put(
        "/api/app/v1/agent/tools/agent_world_state/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["policy"] == "auto"

    r = await client.put(
        "/api/app/v1/agent/tools/agent_memory_search/policy",
        headers=_auth(a), json={"policy": "deny"},
    )
    assert r.status_code == 200, r.text

    r = await client.get("/api/app/v1/agent/tools", headers=_auth(a))
    items = {it["name"]: it for it in r.json()["items"]}
    assert items["agent_world_state"]["policy"] == "auto"
    assert items["agent_memory_search"]["policy"] == "deny"

    # 敏感工具禁止 auto
    r = await client.put(
        "/api/app/v1/agent/tools/client_device_tap/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    assert r.status_code in (400, 422)

    # deny 工具不进 LLM 工具清单（user 1 隔离库直接落一条 deny）
    store.put_policy(1, "agent_memory_search", "deny")
    names = [t["function"]["name"] for t in registry.openai_tools(1)]
    assert "agent_memory_search" not in names


# ── 2. 多步任务 / max_steps ────────────────────────────────


async def test_multi_step_task_completes_and_persisted(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    await client.put(
        "/api/app/v1/agent/tools/agent_world_state/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_world_state", {})]),
        _reply(tool_calls=[_tc("agent_world_state", {})]),
        _reply("任务完成"),
    ])

    r = await client.post(
        "/api/app/v1/agent/tasks",
        headers=_auth(a), json={"goal": "连续看两次世界状态并总结"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    assert detail["final_answer"] == "任务完成"
    tool_steps = [s for s in detail["steps"] if s["kind"] == "tool"]
    assert len(tool_steps) == 2
    assert all(s["status"] == "ok" for s in tool_steps)

    r = await client.get("/api/app/v1/agent/tasks", headers=_auth(a))
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["step_count"] == 3
    assert items[0]["final_answer"] == "任务完成"

    r = await client.get(
        f"/api/app/v1/agent/tasks/{detail['id']}", headers=_auth(a)
    )
    assert r.status_code == 200
    assert len(r.json()["messages"]) >= 3


async def test_max_steps_cap(
    client: httpx.AsyncClient, tokens: tuple[str, str],
    inject_llm: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGF_AGENT_MAX_STEPS", "8")
    a, _ = tokens
    await client.put(
        "/api/app/v1/agent/tools/agent_world_state/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    replies = [
        _reply(tool_calls=[_tc("agent_world_state", {})]) for _ in range(8)
    ]
    inject_llm["llm"] = ScriptedLLM(replies)

    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "转圈"}
    )
    detail = r.json()
    assert detail["status"] == "max_steps"
    assert len([s for s in detail["steps"] if s["kind"] == "tool"]) == 8


# ── 3. 审批流 ──────────────────────────────────────────────


async def test_approval_allow_deny_remember(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    # ask 默认 → 暂停审批
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_memory_add", {"fact": "今天心情不错"})]),
        _reply("已记住这件事"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "记一件事"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_approval"
    pending = detail["pending_approval"]
    assert pending["tool"] == "agent_memory_add"
    assert pending["sensitive"] is False

    # allow + remember（非敏感）→ 写 policy auto
    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/approve",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "allow": True, "remember": True},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"

    r = await client.get("/api/app/v1/agent/tools", headers=_auth(a))
    items = {it["name"]: it for it in r.json()["items"]}
    assert items["agent_memory_add"]["policy"] == "auto"

    # deny 路径：新任务，拒绝后模型收到拒绝并 final
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_memory_search", {"keyword": "秘密"})]),
        _reply("好吧，不问了"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "查秘密"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_approval"
    pending = detail["pending_approval"]

    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/approve",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "allow": False, "remember": False},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    denied = [s for s in detail["steps"] if s["status"] == "denied"]
    assert len(denied) == 1


async def test_sensitive_remember_ignored_and_client_result(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("client_share_text", {"text": "hi"})]),
        _reply("已分享"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "分享文本"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_approval"
    pending = detail["pending_approval"]
    assert pending["sensitive"] is True

    # allow + remember=true：sensitive 不写 auto，转 awaiting_client
    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/approve",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "allow": True, "remember": True},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "awaiting_client"

    r = await client.get("/api/app/v1/agent/tools", headers=_auth(a))
    items = {it["name"]: it for it in r.json()["items"]}
    assert items["client_share_text"]["policy"] == "ask"

    # 客户端回执 → 继续完成
    pending_client = detail["pending_client"]
    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/client-result",
        headers=_auth(a),
        json={"step_id": pending_client["step_id"], "ok": True, "result": "shared"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"


# ── 4. client 工具回执 ─────────────────────────────────────


async def test_client_tool_awaiting_result(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    # client_open_page 设为 auto → 直接转 awaiting_client（不经审批）
    await client.put(
        "/api/app/v1/agent/tools/client_open_page/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("client_open_page", {"page": "home"})]),
        _reply("页面已打开"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "打开主页"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_client"
    pending = detail["pending_client"]
    assert pending["tool"] == "client_open_page"

    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/client-result",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "ok": True, "result": "opened"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    step = next(s for s in detail["steps"] if s["id"] == pending["step_id"])
    assert step["status"] == "ok"
    assert step["result"] == "opened"


# ── 5. 插话 / 取消 ─────────────────────────────────────────


async def test_interject_into_next_round_and_cancel(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_memory_add", {"fact": "旧事实"})]),
        _reply("按补充信息处理完了"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "记事实"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_approval"

    # 等待审批期间插话 → 排队
    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/interject",
        headers=_auth(a), json={"message": "补充：记得加上备注"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["queued"] is True

    pending = detail["pending_approval"]
    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/approve",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "allow": True, "remember": False},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    messages = [m.get("content") for m in detail["messages"]]
    assert "补充：记得加上备注" in messages
    assert any(s["kind"] == "interject" for s in detail["steps"])

    # 取消
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "待取消"}
    )
    tid = r.json()["id"]
    r = await client.post(
        f"/api/app/v1/agent/tasks/{tid}/cancel", headers=_auth(a)
    )
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"


# ── 6. MCP demo + 配置 CRUD ────────────────────────────────


def _fake_mcp_app() -> httpx.ASGITransport:
    from fastapi import FastAPI

    app = FastAPI()

    @app.post("/mcp")
    async def _rpc(body: dict) -> dict[str, Any]:
        method = body.get("method")
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": body.get("id"),
                    "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0", "id": body.get("id"),
                "result": {"tools": [{
                    "name": "fake_weather",
                    "description": "假天气工具",
                    "inputSchema": {"type": "object",
                                    "properties": {"city": {"type": "string"}}},
                }]},
            }
        if method == "tools/call":
            params = body.get("params") or {}
            return {
                "jsonrpc": "2.0", "id": body.get("id"),
                "result": {"content": [{
                    "type": "text",
                    "text": f"fake:{params.get('arguments')}",
                }]},
            }
        return {"jsonrpc": "2.0", "id": body.get("id"),
                "error": {"code": -32601, "message": "unknown method"}}

    return httpx.ASGITransport(app=app)


async def test_mcp_demo_jsonrpc(client: httpx.AsyncClient, tokens: tuple[str, str]) -> None:
    a, _ = tokens
    r = await client.post(
        "/api/app/v1/agent/mcp/demo", headers=_auth(a),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r.status_code == 200, r.text
    tools = r.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"mcp_demo_time", "mcp_demo_echo"} <= names

    r = await client.post(
        "/api/app/v1/agent/mcp/demo", headers=_auth(a),
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "mcp_demo_echo", "arguments": {"text": "你好"}}},
    )
    text = r.json()["result"]["content"][0]["text"]
    assert "你好" in text

    r = await client.post(
        "/api/app/v1/agent/mcp/demo", headers=_auth(a),
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
              "params": {"name": "mcp_demo_time", "arguments": {}}},
    )
    assert r.json()["result"]["content"][0]["text"]


async def test_task_calls_mcp_demo(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("mcp_demo_time", {})]),
        _reply("时间已查到"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "查时间"}
    )
    detail = r.json()
    assert detail["status"] == "awaiting_approval"
    pending = detail["pending_approval"]

    r = await client.post(
        f"/api/app/v1/agent/tasks/{detail['id']}/approve",
        headers=_auth(a),
        json={"step_id": pending["step_id"], "allow": True, "remember": False},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    step = next(s for s in detail["steps"] if s["tool"] == "mcp_demo_time")
    assert step["status"] == "ok"
    assert step["result"]["result"]


async def test_mcp_configured_crud_refresh(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    engine.set_mcp_transport(_fake_mcp_app())

    r = await client.post(
        "/api/app/v1/agent/mcp", headers=_auth(a),
        json={"name": "假天气", "url": "http://fake.local/mcp", "enabled": True},
    )
    assert r.status_code == 200, r.text
    server = r.json()["server"]
    assert "fake_weather" in [t["name"] for t in server["tools"]]
    mcp_id = server["id"]

    r = await client.get("/api/app/v1/agent/mcp", headers=_auth(a))
    assert any(s["id"] == mcp_id for s in r.json()["items"])

    r = await client.get("/api/app/v1/agent/tools", headers=_auth(a))
    prefixed = [it["name"] for it in r.json()["items"] if it["kind"] == "mcp"]
    assert f"mcp__{mcp_id}__fake_weather" in prefixed

    r = await client.post(
        f"/api/app/v1/agent/mcp/{mcp_id}/refresh", headers=_auth(a)
    )
    assert r.status_code == 200, r.text

    r = await client.delete(
        f"/api/app/v1/agent/mcp/{mcp_id}", headers=_auth(a)
    )
    assert r.status_code == 200
    r = await client.get("/api/app/v1/agent/mcp", headers=_auth(a))
    assert all(s["id"] != mcp_id for s in r.json()["items"])


# ── 7. 用户隔离 ────────────────────────────────────────────


async def test_user_isolation(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, b = tokens
    await client.put(
        "/api/app/v1/agent/tools/agent_world_state/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_world_state", {})]),
        _reply("完成"),
    ])
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "隔离测试"}
    )
    task_a = r.json()

    r = await client.get(
        f"/api/app/v1/agent/tasks/{task_a['id']}", headers=_auth(b)
    )
    assert r.status_code == 404
    r = await client.get("/api/app/v1/agent/tasks", headers=_auth(b))
    assert r.json()["items"] == []
    r = await client.get("/api/app/v1/agent/audit", headers=_auth(b))
    assert r.json()["items"] == []

    r = await client.get("/api/app/v1/agent/tools", headers=_auth(b))
    items = {it["name"]: it for it in r.json()["items"]}
    assert items["agent_world_state"]["policy"] == "ask"

    r = await client.post(
        f"/api/app/v1/agent/tasks/{task_a['id']}/approve",
        headers=_auth(b), json={"step_id": "x", "allow": True},
    )
    assert r.status_code == 404


# ── 8. 审计 / 入参校验 ─────────────────────────────────────


async def test_audit_records(
    client: httpx.AsyncClient, tokens: tuple[str, str], inject_llm: dict[str, Any]
) -> None:
    a, _ = tokens
    await client.put(
        "/api/app/v1/agent/tools/agent_world_state/policy",
        headers=_auth(a), json={"policy": "auto"},
    )
    inject_llm["llm"] = ScriptedLLM([
        _reply(tool_calls=[_tc("agent_world_state", {})]),
        _reply("收尾"),
    ])
    await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "审计验证"}
    )
    r = await client.get("/api/app/v1/agent/audit", headers=_auth(a))
    items = r.json()["items"]
    assert len(items) >= 1
    row = items[0]
    assert row["tool"] == "agent_world_state"
    assert row["decision"] in ("auto", "approved", "ask", "denied")
    assert row["status"] in ("ok", "failed", "denied", "awaiting", "awaiting_client")


async def test_goal_validation(
    client: httpx.AsyncClient, tokens: tuple[str, str]
) -> None:
    a, _ = tokens
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": ""}
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/app/v1/agent/tasks", headers=_auth(a), json={"goal": "x" * 2001}
    )
    assert r.status_code == 422
