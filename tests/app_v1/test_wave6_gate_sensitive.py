"""Wave6 P1#1：旧 L1 工具门不得绕过敏感工具确认链路。

回归基线：
1. 敏感工具（forget_facts / manage_reminder / update_user_profile）不进 L1 复核工具表；
2. 即使 L1 硬返回敏感调用，旧门也不调度、不包 pending_confirmation 进 tool_results，
   避免非流式 process_message 据此跳过主 `_run_agent_turn`；
3. 混合调用（weather + forget_facts）整批不交旧门，落主 agent turn 产出确认挂起。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from agent_runtime import store, turn_runner
from orchestrator.optimized_orchestrator import OptimizedOrchestrator
from tools.base_tool import BaseTool, ToolDispatcher, ToolRegistry, ToolResult


class FakeTool(BaseTool):
    def __init__(self, name: str, data: Any = None) -> None:
        self.name = name
        self._data = data
        self.calls: list[dict[str, Any]] = []

    def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(True, data=self._data)


class _Mem:
    structured_memory = None

    def record_outbound_message(self, **_: Any) -> bool:
        return True

    def write_chat_history_sync(self, **_: Any) -> bool:
        return True


class _GateStub:
    def __init__(self, dispatcher: ToolDispatcher) -> None:
        self.components: dict[str, Any] = {
            "tools": dispatcher,
            "memory": _Mem(),
            "config": {},
        }


class _ReviewLLM:
    """L1 复核假模型：按脚本回放 tool_calls，记录收到的工具表。"""

    def __init__(self, tool_calls: list[dict[str, Any]]) -> None:
        self.tool_calls = tool_calls
        self.calls: list[dict[str, Any]] = []

    async def chat_with_tools(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"content": "", "tool_calls": self.tool_calls}


def _tc(name: str, args: dict[str, Any], call_id: str | None = None) -> dict[str, Any]:
    return {
        "id": call_id or uuid.uuid4().hex[:8],
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def _make_dispatcher(weather: FakeTool) -> ToolDispatcher:
    registry = ToolRegistry()
    registry.register(weather)
    return ToolDispatcher(registry, rate_limit_per_minute=10_000)


async def _run_gate(dispatcher: ToolDispatcher, llm: _ReviewLLM) -> tuple[str, str]:
    stub = _GateStub(dispatcher)
    return await OptimizedOrchestrator._run_tools_if_needed(
        stub, llm,
        query="今天天气怎么样",
        system_prompt="你是小伴",
        history=[],
        affinity_level=0,
        session_key="1:app:s1",
        user_id=1,
        turn_id="t1",
        character_id="default",
    )


@pytest.mark.asyncio
async def test_gate_sensitive_only_not_dispatched_and_no_tool_results() -> None:
    weather = FakeTool("weather", {"city": "昆明"})
    dispatcher = _make_dispatcher(weather)
    llm = _ReviewLLM([_tc("forget_facts", {"fact_id": "f1"})])

    tool_results, direct_reply = await _run_gate(dispatcher, llm)

    # 旧门不产生任何 tool_results / 直接回复，主 agent turn 不被跳过。
    assert tool_results == ""
    assert direct_reply == ""
    # 敏感工具无删除副作用；内置天气工具也未被旧门调度。
    assert weather.calls == []
    # 复核工具表根本没露出敏感工具。
    offered = llm.calls[0]["tools"]
    names = [d["function"]["name"] for d in offered]
    assert "forget_facts" not in names
    assert "manage_reminder" not in names
    assert "update_user_profile" not in names


@pytest.mark.asyncio
async def test_gate_mixed_sensitive_declines_whole_batch() -> None:
    weather = FakeTool("weather", {"city": "昆明"})
    dispatcher = _make_dispatcher(weather)
    llm = _ReviewLLM([
        _tc("weather", {"city": "昆明"}, "w1"),
        _tc("forget_facts", {"fact_id": "f1"}, "f1"),
    ])

    tool_results, direct_reply = await _run_gate(dispatcher, llm)

    # 混合批次整批不交旧门：不包 pending_confirmation，也不提前跑天气。
    assert tool_results == ""
    assert direct_reply == ""
    assert weather.calls == []


@pytest.mark.asyncio
async def test_main_agent_turn_persists_confirm_pending() -> None:
    """旧门放行后，主 agent turn 对敏感工具落确认挂起记录。"""
    weather = FakeTool("weather", {"city": "昆明"})
    dispatcher = _make_dispatcher(weather)

    class _RunnerLLM:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def chat_with_tools(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            return {
                "content": "",
                "tool_calls": [_tc("forget_facts", {"fact_id": "f1"}, "x1")],
            }

    runner_llm = _RunnerLLM()
    orch = type(
        "StubOrch", (),
        {"components": {"llm": runner_llm, "tools": dispatcher, "memory": _Mem()}},
    )()
    ctx: dict[str, Any] = {
        "orch": orch,
        "llm": runner_llm,
        "user_id": 1,
        "session_id": "s1",
        "character_id": "default",
        "query": "忘记生日",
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
    outcome = await turn_runner.run_rounds(
        ctx,
        [{"role": "system", "content": "你是小伴"},
         {"role": "user", "content": "忘记生日"}],
    )
    assert outcome.status == "needs_confirm"
    pending = store.get_pending(outcome.confirm["id"], 1)
    assert pending is not None
    assert pending["tool"] == "forget_facts"
    assert pending["status"] == "awaiting_confirm"
