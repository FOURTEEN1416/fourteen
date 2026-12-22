"""Wave6 聊天内确认 / 客户端回执续写闭环（2.0.0）。

覆盖：
1. 策略三档 auto / ask / deny；敏感工具不能落到 auto；
2. 确认 allow 真执行工具并续写同一角色回复；deny 不执行并自然拒绝；
3. 过期挂起自动 expired，不再执行；
4. client_tool_call 挂起 → client-result 回执 → 续写闭环；
5. 挂起状态跨 worker 持久化（重开 store 仍可加载 messages / context）；
6. 多步 ≥8 轮 fake LLM 循环不崩。

纪律：fake LLM / 假工具注入、独立 sqlite、不联网、不连真实 LLM。
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import pytest

from agent_runtime import registry, store, turn_runner
from api.deps import deps as core_deps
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


class _StubOrch:
    """最小编排器：挂组件 + 复用真实工具循环 / 调度方法。"""

    def __init__(self, llm: ScriptedLLM, dispatcher: ToolDispatcher) -> None:
        self.components: dict[str, Any] = {"llm": llm, "tools": dispatcher, "memory": _FakeMemory()}


class _FakeMemory:
    def __init__(self) -> None:
        self.outbound: list[dict[str, Any]] = []

    def record_outbound_message(self, message: str, **kw: Any) -> bool:
        self.outbound.append({"message": message, **kw})
        return True

    def write_chat_history_sync(self, **kw: Any) -> bool:
        return True


def _build(tools: list[FakeTool], replies: list[dict[str, Any]]) -> tuple[_StubOrch, ScriptedLLM]:
    tool_registry = ToolRegistry()
    for tool in tools:
        tool_registry.register(tool)
    # 测试关闭分钟级限流，避免多步循环被真实限流截断。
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
    messages: list[dict[str, Any]] = [{"role": "system", "content": ctx["system_prompt"]}]
    messages.append({"role": "user", "content": ctx["query"]})
    return messages


@pytest.fixture(autouse=True)
def _restore_orch() -> Any:
    original = core_deps.orch
    yield
    core_deps.orch = original


def _inject(orch: _StubOrch) -> None:
    core_deps.orch = orch


# ── 策略三档 ────────────────────────────────────────────────


def test_policy_classification_auto_ask_deny() -> None:
    assert registry.classify_server_tool("weather") == "auto"
    assert registry.classify_server_tool("forget_facts") == "ask"
    assert registry.classify_server_tool("unknown_tool") == "ask"

    spec = registry.resolve_spec(1, "client_open_page")
    assert spec is not None
    assert registry.policy_for(1, spec) == "auto"
    spec_sensitive = registry.resolve_spec(1, "client_device_tap")
    assert spec_sensitive is not None
    assert registry.policy_for(1, spec_sensitive) == "ask"


def test_sensitive_tool_cannot_be_auto() -> None:
    with pytest.raises(PermissionError):
        registry.set_policy(1, "forget_facts", "auto")
    with pytest.raises(PermissionError):
        registry.set_policy(1, "client_device_tap", "auto")


@pytest.mark.asyncio
async def test_policy_deny_tool_is_skipped() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("search", {"query": "x"}, "s1")]),
        _reply("我这边没查到，先不瞎说。"),
    ])
    # 显式 deny search（search 不在内置规格表，覆盖仍须生效）。
    store.put_policy(1, "search", "deny")
    _inject(orch)
    ctx = _ctx(orch)
    outcome = await turn_runner.run_rounds(ctx, _initial_messages(ctx))

    assert outcome.status == "ok"
    assert "没查到" in outcome.reply
    # deny 工具未进调度器；weather 也未被调用。
    assert weather.calls == []
    tool_msgs = [m for m in outcome.events if m.get("type") == "tool_status"]
    assert any("不能替你做" in m["label"] for m in tool_msgs)


# ── 确认 allow / deny / expired ──────────────────────────────


@pytest.mark.asyncio
async def test_confirm_allow_executes_and_continues() -> None:
    weather = FakeTool("weather", data={"city": "昆明", "temp": "22℃"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("查好了，昆明今天二十二度。"),
    ])
    # weather 默认 auto；这里改成 ask 走确认挂起。
    store.put_policy(1, "weather", "ask")
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"
    pending = first.pending
    assert pending is not None
    confirm = first.confirm
    assert confirm["tool"] == "weather" and confirm["expires_in"] == store.PENDING_TTL_SECONDS

    # 确认允许 → 真执行工具，结果回灌后续写同一角色回复。
    resumed = await turn_runner.resume_pending(pending, allow=True)
    assert resumed.status == "ok"
    assert "昆明" in resumed.reply
    assert len(weather.calls) == 1  # 仅在确认后执行一次
    # 终回复落库（只写助手行）。
    assert orch.components["memory"].outbound[-1]["message"] == resumed.reply


@pytest.mark.asyncio
async def test_confirm_deny_does_not_execute_and_natural_refusal() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    orch, llm = _build([weather], [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, "w1")]),
        _reply("那我先不问了，你想说的时候再说。"),
    ])
    store.put_policy(1, "weather", "ask")
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"

    resumed = await turn_runner.resume_pending(first.pending, allow=False)
    assert resumed.status == "denied"
    assert weather.calls == []  # 拒绝后工具一次都没执行
    assert "先不问了" in resumed.reply


@pytest.mark.asyncio
async def test_expired_pending_is_not_executed() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    orch, llm = _build([weather], [_reply("不该走到这里")])
    _inject(orch)

    past = int(time.time()) - store.PENDING_TTL_SECONDS - 10
    pending = store.create_pending(
        user_id=1, session_id="s1", character_id="default",
        status="awaiting_confirm", kind="server", tool="weather",
        args={"city": "昆明"}, messages=[{"role": "user", "content": "天气"}],
        context={"query": "天气", "system_prompt": "你是小伴"}, round=0,
    )
    # 强制过期。
    store.update_pending(pending["id"], 1, expires_at=past)

    loaded = store.get_pending(pending["id"], 1)
    assert loaded is not None and loaded["status"] == "expired"
    resumed = await turn_runner.resume_pending(loaded, allow=True)
    assert resumed.status == "expired"
    assert resumed.reply == turn_runner.EXPIRED_REPLY
    # 过期回复也走终回复落库链路：有 message_id 且写入记忆出站行。
    assert resumed.message_id
    assert orch.components["memory"].outbound[-1]["message"] == turn_runner.EXPIRED_REPLY
    assert weather.calls == []


# ── 客户端工具回执闭环 ────────────────────────────────────────


@pytest.mark.asyncio
async def test_client_tool_call_then_client_result_continues() -> None:
    orch, llm = _build([], [
        _reply(tool_calls=[_tc("client_open_page", {"page": "home"}, "c1")]),
        _reply("页面已经替你打开了。"),
    ])
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_client"
    client_call = first.client_call
    assert client_call is not None
    assert client_call["name"] == "client_open_page"
    assert client_call["args"] == {"page": "home"}

    # 客户端执行完成 → 回执回灌 → 续写。
    resumed = await turn_runner.resume_pending(
        first.pending, allow=True,
        client_result={"ok": True, "result": "opened"},
    )
    assert resumed.status == "ok"
    assert "页面" in resumed.reply
    # 回执结果确实进了工具消息。
    tool_msgs = [m for m in resumed.events if m.get("type") == "tool_status"]
    assert tool_msgs  # 续写轮有工具状态


@pytest.mark.asyncio
async def test_client_high_risk_secret_is_denied() -> None:
    orch, llm = _build([], [
        _reply(tool_calls=[_tc("client_device_type", {"text": "我的短信验证码 123456"}, "d1")]),
        _reply("密码和验证码我不能替你输。"),
    ])
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    # 含验证码：策略直接 deny，不进入待客户端执行。
    assert first.status in ("denied", "ok")
    assert "验证码" in first.reply or "密码" in first.reply


# ── 持久化 / 多步循环 ────────────────────────────────────────


def test_pending_persists_across_store_reopen() -> None:
    pending = store.create_pending(
        user_id=7, session_id="s7", character_id="char",
        status="awaiting_confirm", kind="server", tool="forget_facts",
        args={"topic": "生日"},
        messages=[{"role": "user", "content": "忘记生日"}],
        context={"query": "忘记生日", "system_prompt": "你是小伴"},
        round=2,
    )
    # 重新经连接池读取（模拟跨 worker / 重开进程）。
    loaded = store.get_pending(pending["id"], 7)
    assert loaded is not None
    assert loaded["tool"] == "forget_facts"
    assert loaded["args"] == {"topic": "生日"}
    assert loaded["messages"] == [{"role": "user", "content": "忘记生日"}]
    assert loaded["context"]["query"] == "忘记生日"
    assert loaded["round"] == 2
    # 跨用户隔离：user 8 读不到。
    assert store.get_pending(pending["id"], 8) is None


def test_write_text_file_lands_app_media_isolated() -> None:
    from api.app_v1 import threads

    ctx = {"user_id": 1, "character_id": "default"}
    res = registry.execute_server(
        ctx, "write_text_file", {"content": "会议纪要正文", "filename": "note.md"}
    )
    assert res["ok"], res
    data = res["data"]
    assert data["media_id"] and data["filename"] == "note.md"
    assert data["mime"] == "text/markdown"
    # 正文不回灌工具结果（不撑爆上下文）。
    assert "content" not in data

    row = threads.get_media(1, data["media_id"])
    assert row is not None
    assert row["filename"] == "note.md"
    assert bytes(row["data"]).decode("utf-8") == "会议纪要正文"
    # 跨用户读不到。
    assert threads.get_media(2, data["media_id"]) is None


@pytest.mark.asyncio
async def test_run_rounds_collects_files_and_response() -> None:
    orch, llm = _build([], [
        _reply(tool_calls=[_tc("write_text_file", {"content": "清单", "filename": "list.txt"}, "f1")]),
        _reply("整理好了，文件发你。"),
    ])
    _inject(orch)

    ctx = _ctx(orch)
    outcome = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert outcome.status == "ok"
    assert len(outcome.files) == 1
    f = outcome.files[0]
    assert f["kind"] == "file" and f["media_id"]
    assert f["filename"] == "list.txt" and f["size"] > 0
    assert any(e.get("type") == "tool_files" for e in outcome.events)
    resp = turn_runner.outcome_response(outcome)
    assert resp["files"] == outcome.files


@pytest.mark.asyncio
async def test_multi_step_eight_round_loop() -> None:
    weather = FakeTool("weather", data={"city": "昆明"})
    replies: list[dict[str, Any]] = [
        _reply(tool_calls=[_tc("weather", {"city": "昆明"}, f"w{i}")])
        for i in range(7)
    ]
    replies.append(_reply("连着查了好几轮，今天晴。"))
    orch, llm = _build([weather], replies)
    _inject(orch)

    ctx = _ctx(orch)
    outcome = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    # 8 轮 LLM 调用跑完不崩；最终自然回复落库。
    assert len(llm.calls) == 8
    assert outcome.status == "ok"
    assert "晴" in outcome.reply
    assert len(weather.calls) == 7


# ── 设备操控会话授权（多步不再逐次弹确认） ─────────────────────────

def test_sensitive_app_package_hints() -> None:
    assert registry.is_sensitive_app_package("com.eg.android.AlipayGphone")
    assert registry.is_sensitive_app_package("com.icbc.mobilebank")
    assert registry.is_sensitive_app_package("com.guosen.zszq")
    assert not registry.is_sensitive_app_package("com.android.settings")
    assert not registry.is_sensitive_app_package("")


@pytest.mark.asyncio
async def test_device_session_grant_continues_without_reconfirm() -> None:
    orch, llm = _build([], [
        # 首轮：打开系统设置（敏感 → 先问）
        _reply(tool_calls=[_tc("client_device_open_app", {"package": "com.android.settings"}, "d0")]),
        # 用户同意后，同轮点击坐标（应走会话授权，不再问）
        _reply(tool_calls=[_tc("client_device_tap", {"x": 100, "y": 200}, "d1")]),
        # 回执后：返回键（同样不再问）
        _reply(tool_calls=[_tc("client_device_back", {}, "d2")]),
        _reply("已经打开设置、点了一下，又退回来了。"),
    ])
    _inject(orch)

    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    assert first.status == "needs_confirm"
    assert first.confirm["tool"] == "client_device_open_app"

    # 允许 → 转为待客户端执行
    allowed = await turn_runner.resume_pending(first.pending, allow=True)
    assert allowed.status == "needs_client"
    assert allowed.client_call["name"] == "client_device_open_app"

    # 回执 open_app 成功 → 下一轮 tap 自动执行（无需确认）
    step2 = await turn_runner.resume_pending(
        allowed.pending, allow=True,
        client_result={"ok": True, "result": {"opened": True}},
    )
    assert step2.status == "needs_client"
    assert step2.client_call["name"] == "client_device_tap"
    assert step2.pending["context"]["device_granted"] is True

    step3 = await turn_runner.resume_pending(
        step2.pending, allow=True,
        client_result={"ok": True, "result": {"tapped": True}},
    )
    assert step3.status == "needs_client"
    assert step3.client_call["name"] == "client_device_back"

    final = await turn_runner.resume_pending(
        step3.pending, allow=True,
        client_result={"ok": True, "result": {"back": True}},
    )
    assert final.status == "ok"
    assert "设置" in final.reply


@pytest.mark.asyncio
async def test_device_session_grant_still_asks_sensitive_app() -> None:
    orch, llm = _build([], [
        _reply(tool_calls=[_tc("client_device_open_app", {"package": "com.android.settings"}, "d0")]),
        _reply(tool_calls=[_tc("client_device_open_app", {"package": "com.eg.android.AlipayGphone"}, "d1")]),
    ])
    _inject(orch)
    ctx = _ctx(orch)
    first = await turn_runner.run_rounds(ctx, _initial_messages(ctx))
    allowed = await turn_runner.resume_pending(first.pending, allow=True)
    step2 = await turn_runner.resume_pending(
        allowed.pending, allow=True,
        client_result={"ok": True, "result": {"opened": True}},
    )
    # 支付类应用：即使已有设备会话授权也必须重新确认
    assert step2.status == "needs_confirm"
    assert step2.confirm["tool"] == "client_device_open_app"
