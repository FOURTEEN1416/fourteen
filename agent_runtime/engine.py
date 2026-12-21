"""任务引擎：多步规划-执行-观察-修正循环，审批 / 客户端回执 / 插话 / 取消 / 恢复。

LLM 来源：默认取 ``deps.orchestrator().components["llm"]``；测试可经
``set_agent_llm_factory`` 注入 fake llm，不连真实网络。MCP 传输可经
``set_mcp_transport`` 注入（测试用 ASGI transport）。
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections.abc import Callable
from typing import Any

from agent_runtime import registry, store
from agent_runtime.mcp_client import (
    DEMO_SERVER_ID,
    McpClient,
    McpError,
    demo_asgi_transport,
)

logger = logging.getLogger("agent_runtime.engine")

TERMINAL_STATUSES = {"completed", "failed", "cancelled", "max_steps"}

# ── 可注入钩子 ─────────────────────────────────────────────

_llm_factory: Callable[[], Any] | None = None
_mcp_transport: Any = None


def set_agent_llm_factory(factory: Callable[[], Any] | None) -> None:
    """注入 LLM 对象工厂（测试用）；传 None 回落 orchestrator。"""
    global _llm_factory
    _llm_factory = factory


def set_mcp_transport(transport: Any) -> None:
    """注入 MCP HTTP 传输（测试用 ASGI transport）。"""
    global _mcp_transport
    _mcp_transport = transport


def mcp_transport() -> Any:
    """当前 MCP 传输（可能为 None，走默认 httpx 客户端）。"""
    return _mcp_transport


def _get_llm() -> Any:
    if _llm_factory is not None:
        return _llm_factory()
    from api.app_v1 import deps

    orch = deps.orchestrator()
    llm = orch.components.get("llm") if hasattr(orch, "components") else None
    if llm is None:
        from api.app_v1.contracts import ERR_OFFLINE, AppError

        raise AppError(ERR_OFFLINE, "模型还没接上", retryable=True, retry_after_sec=5)
    return llm


def default_max_steps() -> int:
    raw = os.environ.get("AGF_AGENT_MAX_STEPS", "").strip()
    try:
        value = int(raw) if raw else 10
    except ValueError:
        value = 10
    return max(8, value)


# ── 步骤 / 状态构造 ─────────────────────────────────────────


def _new_step(
    index: int,
    kind: str,
    *,
    tool: str | None = None,
    title: str = "",
    args: dict[str, Any] | None = None,
    status: str = "pending",
    result: Any = None,
    error: str = "",
    duration_ms: float = 0.0,
    sensitive: bool = False,
    policy: str = "ask",
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:16],
        "index": index,
        "kind": kind,
        "tool": tool,
        "title": title or tool or "",
        "args": args,
        "status": status,
        "result": result,
        "error": error,
        "duration_ms": duration_ms,
        "sensitive": sensitive,
        "policy": policy,
        "approval": None,
    }


def _initial_state(max_steps: int) -> dict[str, Any]:
    return {
        "messages": [],
        "steps": [],
        "pending_interjections": [],
        "pending_approval": None,
        "pending_client": None,
        "max_steps": max_steps,
    }


def _persist(task: dict[str, Any]) -> None:
    store.save_task_state(
        task["id"],
        task["user_id"],
        status=task["status"],
        state=task["state"],
        final_answer=task["final_answer"],
        error=task["error"],
    )


def _load_task(task_id: str, user_id: int) -> dict[str, Any]:
    task = store.get_task(task_id, user_id)
    if task is None:
        from api.app_v1.contracts import ERR_CHARACTER, AppError

        raise AppError(ERR_CHARACTER, "任务不存在", retryable=False)
    return task


# ── System prompt ─────────────────────────────────────────


def _memory_brief(user_id: int, character_id: str) -> str:
    try:
        sm = registry._structured_memory()  # noqa: SLF001 —— 同包复用
        if sm is None:
            return ""
        rows = sm.get_facts(
            limit=5, user_key=str(user_id), character_id=character_id
        )
        if not rows:
            return ""
        return "\n".join(f"· {r.get('fact')}" for r in rows if r.get("fact"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("memory brief failed: %s", exc)
        return ""


def _build_system_prompt(task: dict[str, Any]) -> str:
    user_id = task["user_id"]
    character_id = task["character_id"]
    lines = [
        "你是用户的智能助手，在一个可调用工具的工作台中完成任务。",
        "工作方式：先规划，再调用工具执行，观察结果，必要时修正；不要编造工具返回的数据。",
        f"任务目标：{task['goal']}",
    ]
    if character_id:
        try:
            from world import service as world_service

            block = world_service.prompt_block(user_id, character_id)
            if block:
                lines.append(f"[世界状态]\n{block}")
        except Exception as exc:  # noqa: BLE001
            logger.debug("world block failed: %s", exc)
    brief = _memory_brief(user_id, character_id)
    if brief:
        lines.append(f"[近期记忆]\n{brief}")
    lines.append("可用工具的说明见工具清单；需要用户确认的工具会暂停等待审批。")
    return "\n".join(lines)


# ── 工具执行 ──────────────────────────────────────────────


async def _run_mcp(task: dict[str, Any], spec: dict[str, Any],
                   args: dict[str, Any]) -> dict[str, Any]:
    server_id = spec["server"]
    tool_name = spec["mcp_tool"]
    if server_id == DEMO_SERVER_ID:
        client = McpClient("http://demo/", transport=demo_asgi_transport())
    else:
        servers = {s["id"]: s for s in store.list_mcp(task["user_id"])}
        server = servers.get(server_id)
        if server is None:
            return {"ok": False, "error": "mcp_server_not_found", "data": None}
        client = McpClient(server["url"], transport=_mcp_transport)
    try:
        await client.initialize()
        result = await client.call_tool(tool_name, args)
        return {"ok": True, "data": {"result": result}, "error": ""}
    except McpError as exc:
        return {"ok": False, "error": str(exc), "data": None}
    except Exception as exc:  # noqa: BLE001
        logger.exception("mcp tool %s failed", tool_name)
        return {"ok": False, "error": f"mcp_execution_failed: {exc}", "data": None}
    finally:
        await client.close()


async def _handle_tool_call(
    task: dict[str, Any], tc: dict[str, Any]
) -> dict[str, Any]:
    state = task["state"]
    messages = state["messages"]
    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
    name = str(fn.get("name") or "")
    args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
    call_id = str(tc.get("id") or uuid.uuid4().hex[:12])
    try:
        args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        args = {}

    spec = registry.resolve_spec(task["user_id"], name)
    step = _new_step(
        len(state["steps"]), "tool", tool=name,
        title=spec["title"] if spec else name, args=args,
    )
    if spec is None:
        step["status"] = "failed"
        step["error"] = "tool_not_found"
        messages.append(
            {"role": "tool", "tool_call_id": call_id,
             "content": '{"error": "tool_not_found"}'}
        )
        store.add_audit(
            task["user_id"], task["id"], step["id"], name,
            str(args)[:200], "denied", "ask", "failed", 0.0,
        )
        return step

    policy = registry.policy_for(task["user_id"], spec)
    sensitive = spec["sensitive"]
    step["policy"] = policy
    step["sensitive"] = sensitive

    if policy == "deny":
        step["status"] = "denied"
        step["error"] = "policy_denied"
        messages.append(
            {"role": "tool", "tool_call_id": call_id,
             "content": '{"error": "policy_denied"}'}
        )
        store.add_audit(
            task["user_id"], task["id"], step["id"], name,
            str(args)[:200], "denied", policy, "denied", 0.0,
        )
        return step

    if policy == "ask" or sensitive:
        state["pending_approval"] = {
            "step_id": step["id"], "tool": name, "title": step["title"],
            "args": args, "sensitive": sensitive, "policy": policy,
            "call_id": call_id,
        }
        step["status"] = "awaiting_approval"
        task["status"] = "awaiting_approval"
        store.add_audit(
            task["user_id"], task["id"], step["id"], name,
            str(args)[:200], "ask", policy, "awaiting", 0.0,
        )
        return step

    # auto → 执行
    started = time.perf_counter()
    if spec["kind"] == "client":
        state["pending_client"] = {
            "step_id": step["id"], "tool": name, "title": step["title"],
            "args": args, "call_id": call_id,
        }
        step["status"] = "awaiting_client"
        task["status"] = "awaiting_client"
        store.add_audit(
            task["user_id"], task["id"], step["id"], name,
            str(args)[:200], "auto", policy, "awaiting_client", 0.0,
        )
        return step

    if spec["kind"] == "mcp":
        result = await _run_mcp(task, spec, args)
    else:
        ctx = {
            "user_id": task["user_id"],
            "character_id": task["character_id"],
        }
        result = registry.execute_server(ctx, name, args)

    duration_ms = (time.perf_counter() - started) * 1000.0
    step["duration_ms"] = duration_ms
    step["status"] = "ok" if result["ok"] else "failed"
    step["result"] = result.get("data")
    step["error"] = result.get("error") or ""
    payload = json.dumps(result, ensure_ascii=False, default=str)
    messages.append(
        {"role": "tool", "tool_call_id": call_id, "content": payload[:4000]}
    )
    store.add_audit(
        task["user_id"], task["id"], step["id"], name,
        str(args)[:200], "auto", policy,
        "ok" if result["ok"] else "failed", duration_ms,
    )
    return step


# ── 主循环 ─────────────────────────────────────────────────


async def _run_loop(task: dict[str, Any]) -> dict[str, Any]:
    state = task["state"]
    messages = state["messages"]
    max_steps = int(state.get("max_steps") or default_max_steps())
    llm = _get_llm()
    sys_prompt = _build_system_prompt(task)
    rounds = 0

    while True:
        if task["status"] == "cancelled":
            break

        if state["pending_interjections"]:
            for item in state["pending_interjections"]:
                messages.append({"role": "user", "content": item["text"]})
                state["steps"].append(
                    _new_step(
                        len(state["steps"]), "interject",
                        args={"message": item["text"]}, status="ok",
                    )
                )
            state["pending_interjections"] = []

        if rounds >= max_steps:
            task["status"] = "max_steps"
            task["final_answer"] = _last_assistant_content(messages)
            _persist(task)
            break

        tools = registry.openai_tools(task["user_id"])
        try:
            resp = await llm.chat_with_tools(
                messages=messages,
                system_prompt=sys_prompt,
                query="",
                history=None,
                temperature=0.85,
                max_tokens=2048,
                tools=tools,
            )
        except Exception as exc:  # noqa: BLE001
            task["status"] = "failed"
            task["error"] = f"llm_call_failed: {exc}"
            _persist(task)
            break

        rounds += 1
        if not isinstance(resp, dict):
            task["status"] = "failed"
            task["error"] = "llm_response_invalid"
            _persist(task)
            break

        tool_calls = resp.get("tool_calls") or []
        content = str(resp.get("content") or "").strip()

        if not tool_calls:
            messages.append({"role": "assistant", "content": content})
            state["steps"].append(
                _new_step(len(state["steps"]), "final", status="ok", result=content)
            )
            task["status"] = "completed"
            task["final_answer"] = content
            _persist(task)
            break

        messages.append(
            {"role": "assistant", "content": content, "tool_calls": tool_calls}
        )

        paused = False
        for tc in tool_calls:
            step = await _handle_tool_call(task, tc)
            state["steps"].append(step)
            if step["status"] in ("awaiting_approval", "awaiting_client"):
                paused = True
                break
        _persist(task)
        if paused:
            break

    return detail(task)


def _last_assistant_content(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("content"):
            return str(msg["content"])
    return ""


# ── 对外操作 ────────────────────────────────────────────────


def detail(task: dict[str, Any]) -> dict[str, Any]:
    state = task["state"]
    return {
        "id": task["id"],
        "goal": task["goal"],
        "character_id": task["character_id"],
        "status": task["status"],
        "final_answer": task["final_answer"],
        "error": task["error"],
        "created_at": task["created_at"],
        "updated_at": task["updated_at"],
        "max_steps": int(state.get("max_steps") or default_max_steps()),
        "steps": state.get("steps", []),
        "messages": state.get("messages", []),
        "pending_approval": state.get("pending_approval"),
        "pending_client": state.get("pending_client"),
        "interjections": state.get("pending_interjections", []),
    }


async def create_task(
    user_id: int, character_id: str, goal: str
) -> dict[str, Any]:
    max_steps = default_max_steps()
    state = _initial_state(max_steps)
    state["messages"].append({"role": "user", "content": goal})
    task_id = uuid.uuid4().hex[:24]
    task = store.create_task(task_id, user_id, character_id, goal, state)
    return await _run_loop(task)


async def get_task_detail(user_id: int, task_id: str) -> dict[str, Any]:
    return detail(_load_task(task_id, user_id))


def list_tasks(user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for task in store.list_tasks(user_id, limit):
        state = task["state"]
        out.append(
            {
                "id": task["id"],
                "goal": task["goal"],
                "status": task["status"],
                "character_id": task["character_id"],
                "created_at": task["created_at"],
                "updated_at": task["updated_at"],
                "step_count": len(state.get("steps", [])),
                "final_answer": task["final_answer"],
            }
        )
    return out


async def approve_task(
    user_id: int,
    task_id: str,
    step_id: str,
    allow: bool,
    remember: bool,
) -> dict[str, Any]:
    task = _load_task(task_id, user_id)
    state = task["state"]
    pending = state.get("pending_approval")
    if pending is None or pending["step_id"] != step_id:
        from api.app_v1.contracts import ERR_DUPLICATE, AppError

        raise AppError(ERR_DUPLICATE, "审批步骤不存在或已处理", retryable=False)

    step = next((s for s in state["steps"] if s["id"] == step_id), None)
    if step is not None and step["status"] not in (
        "awaiting_approval", "pending",
    ):
        from api.app_v1.contracts import ERR_DUPLICATE, AppError

        raise AppError(ERR_DUPLICATE, "步骤已处理", retryable=False)

    name = pending["tool"]
    args = pending["args"]
    call_id = pending.get("call_id") or step_id
    spec = registry.resolve_spec(user_id, name)
    sensitive = bool(pending.get("sensitive"))
    policy = pending.get("policy") or "ask"

    if not allow:
        if step is not None:
            step["status"] = "denied"
            step["error"] = "rejected_by_user"
            step["approval"] = {"allow": False, "remember": False}
        state["messages"].append(
            {"role": "tool", "tool_call_id": call_id,
             "content": '{"error": "rejected_by_user"}'}
        )
        state["pending_approval"] = None
        store.add_audit(
            user_id, task_id, step_id, name, str(args)[:200],
            "denied", policy, "denied", 0.0,
        )
        _persist(task)
        return await _run_loop(task)

    # allow=True
    if remember and not sensitive:
        registry.set_policy(user_id, name, "auto")
        policy = "auto"
    if step is not None:
        step["approval"] = {"allow": True, "remember": bool(remember and not sensitive)}
        step["policy"] = policy

    state["pending_approval"] = None

    if spec is not None and spec["kind"] == "client":
        state["pending_client"] = {
            "step_id": step_id, "tool": name, "title": pending["title"],
            "args": args, "call_id": call_id,
        }
        if step is not None:
            step["status"] = "awaiting_client"
        task["status"] = "awaiting_client"
        store.add_audit(
            user_id, task_id, step_id, name, str(args)[:200],
            "approved", policy, "awaiting_client", 0.0,
        )
        _persist(task)
        return detail(task)

    if spec is None:
        if step is not None:
            step["status"] = "failed"
            step["error"] = "tool_not_found"
        state["messages"].append(
            {"role": "tool", "tool_call_id": call_id,
             "content": '{"error": "tool_not_found"}'}
        )
        _persist(task)
        return await _run_loop(task)

    started = time.perf_counter()
    if spec["kind"] == "mcp":
        result = await _run_mcp(task, spec, args)
    else:
        ctx = {"user_id": user_id, "character_id": task["character_id"]}
        result = registry.execute_server(ctx, name, args)
    duration_ms = (time.perf_counter() - started) * 1000.0
    if step is not None:
        step["duration_ms"] = duration_ms
        step["status"] = "ok" if result["ok"] else "failed"
        step["result"] = result.get("data")
        step["error"] = result.get("error") or ""
    payload = json.dumps(result, ensure_ascii=False, default=str)
    state["messages"].append(
        {"role": "tool", "tool_call_id": call_id, "content": payload[:4000]}
    )
    store.add_audit(
        user_id, task_id, step_id, name, str(args)[:200],
        "approved", policy, "ok" if result["ok"] else "failed", duration_ms,
    )
    _persist(task)
    return await _run_loop(task)


async def client_result(
    user_id: int,
    task_id: str,
    step_id: str,
    ok: bool,
    result: Any,
    error: str,
) -> dict[str, Any]:
    task = _load_task(task_id, user_id)
    state = task["state"]
    pending = state.get("pending_client")
    if pending is None or pending["step_id"] != step_id:
        from api.app_v1.contracts import ERR_DUPLICATE, AppError

        raise AppError(ERR_DUPLICATE, "客户端步骤不存在或已处理", retryable=False)

    step = next((s for s in state["steps"] if s["id"] == step_id), None)
    call_id = pending.get("call_id") or step_id
    if step is not None:
        step["status"] = "ok" if ok else "failed"
        step["result"] = result
        step["error"] = error or ""
    payload = json.dumps(
        {"ok": ok, "result": result, "error": error}, ensure_ascii=False, default=str
    )
    state["messages"].append(
        {"role": "tool", "tool_call_id": call_id, "content": payload[:4000]}
    )
    state["pending_client"] = None
    store.add_audit(
        user_id, task_id, step_id, pending["tool"], "",
        "auto", "ask", "ok" if ok else "failed", 0.0,
    )
    _persist(task)
    return await _run_loop(task)


def interject(user_id: int, task_id: str, message: str) -> dict[str, Any]:
    task = _load_task(task_id, user_id)
    state = task["state"]
    if task["status"] in TERMINAL_STATUSES:
        from api.app_v1.contracts import ERR_INPUT, AppError

        raise AppError(ERR_INPUT, "任务已结束，无法插话", retryable=False)
    state["pending_interjections"].append(
        {"id": uuid.uuid4().hex[:16], "text": message, "created_at": int(time.time())}
    )
    _persist(task)
    return {"ok": True, "queued": True, "task": detail(task)}


def cancel_task(user_id: int, task_id: str) -> dict[str, Any]:
    task = _load_task(task_id, user_id)
    state = task["state"]
    state["pending_approval"] = None
    state["pending_client"] = None
    task["status"] = "cancelled"
    _persist(task)
    return detail(task)


async def resume_task(user_id: int, task_id: str) -> dict[str, Any]:
    task = _load_task(task_id, user_id)
    if task["status"] not in ("failed", "cancelled", "max_steps"):
        from api.app_v1.contracts import ERR_INPUT, AppError

        raise AppError(ERR_INPUT, "当前状态不可恢复", retryable=False)
    task["status"] = "running"
    _persist(task)
    return await _run_loop(task)
