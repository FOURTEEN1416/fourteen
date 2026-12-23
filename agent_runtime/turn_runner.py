"""聊天内多步工具循环的共享执行器。

初始单聊轮次与「确认 / 客户端回执」续写都走这里：

- 策略三档：``auto``（自动执行）/ ``ask``（挂起等确认）/ ``deny``（拒绝并自然说明）；
- 敏感工具永不落到 ``auto``；高风险密码 / 验证码内容由策略直接 deny；
- 挂起状态持久化到 ``agent_pending``，跨 worker 可恢复；
- 工具结果回灌同一角色人格，由模型用自己的口吻自然转述。

LLM 来源：``ctx["llm"]``（编排器组件或测试注入的 fake LLM）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from agent_runtime import registry, store

logger = logging.getLogger("agent_runtime.turn_runner")

AGENT_TURN_MAX_ROUNDS = 8
AGENT_TURN_ROUND_TIMEOUT_SECONDS = 45.0

_CONFIRM_LABELS: dict[str, str] = {
    "forget_facts": "要忘记这条记忆吗？",
    "manage_reminder": "要修改这条提醒吗？",
    "update_user_profile": "要更新你的资料吗？",
    "client_share_text": "要把这段文本分享出去吗？",
    "client_device_screen": "要截取当前屏幕吗？",
    "client_device_tap": "要在屏幕上点击吗？",
    "client_device_type": "要代为输入这段文字吗？",
    "client_device_back": "要触发返回键吗？",
    "client_device_open_app": "要打开这个应用吗？",
}

_AUTO_LABELS: dict[str, str] = {
    "weather": "正在查天气",
    "search": "正在查资料",
    "web_search": "正在查资料",
    "calendar": "正在看日程",
    "calculator": "正在算一下",
    "time_awareness": "正在看时间",
    "web_summary": "正在读网页",
    "memory": "正在回忆",
    "query_reminders": "正在看提醒",
    "query_profile": "正在看你的资料",
    "remember_facts": "正在记下",
    "set_reminder": "正在设提醒",
    "agent_memory_add": "正在记下",
    "agent_memory_search": "正在回忆",
    "agent_knowledge_add": "正在整理知识",
    "agent_knowledge_search": "正在查角色资料",
    "agent_world_state": "正在看状态",
    "agent_reminder_create": "正在设提醒",
    "fetch_webpage": "正在读网页",
    "write_text_file": "正在保存文件",
}


@dataclass
class TurnOutcome:
    """一轮工具循环的结果，端点 / SSE 按 ``status`` 转契约。"""

    status: str = "ok"
    reply: str = ""
    bubbles: list[str] = field(default_factory=list)
    message_id: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)
    files: list[dict[str, Any]] = field(default_factory=list)
    client_call: dict[str, Any] | None = None
    confirm: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


def confirm_label(name: str) -> str:
    return _CONFIRM_LABELS.get(name, "要执行这个操作吗？")


def confirm_detail(name: str, args: dict[str, Any]) -> str:
    """把工具参数转成一句人话，不把 JSON 直接展示给用户。"""
    if not isinstance(args, dict):
        return ""
    if name == "forget_facts":
        topic = str(args.get("topic") or args.get("query") or args.get("fact") or "").strip()
        return f"关于「{topic}」" if topic else "这条记忆"
    if name == "manage_reminder":
        action = str(args.get("action") or "").strip()
        content = str(args.get("content") or "").strip()
        lead = {"delete": "删除提醒", "update": "修改提醒", "complete": "完成提醒"}.get(
            action, "调整提醒"
        )
        return f"{lead}：{content}" if content else lead
    if name == "update_user_profile":
        values = [str(v).strip() for v in args.values() if str(v or "").strip()]
        return "、".join(values[:2])[:80] or "更新个人资料"
    if name == "client_share_text":
        text = str(args.get("text") or "").strip()
        return f"分享内容：{text[:60]}" if text else "分享这段文本"
    if name == "client_device_open_app":
        return f"打开应用：{args.get('package') or ''}"
    if name == "client_device_type":
        return f"输入内容：{str(args.get('text') or '')[:60]}"
    if name == "client_device_tap":
        return f"点击坐标：x={args.get('x')}, y={args.get('y')}"
    return ""


def _sources_from_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    data = result.get("data") if isinstance(result, dict) else None
    candidates: list[Any] = []
    if isinstance(data, list):
        candidates = data
    elif isinstance(data, dict):
        candidates = data.get("results") or data.get("chunks") or [data]
    for item in candidates:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("href") or "")
        if not url:
            continue
        title = str(item.get("title") or item.get("source") or url)
        sources.append({"title": title, "url": url})
    return sources


def _builtin_specs(orch: Any, affinity_level: int) -> list[dict[str, Any]]:
    """编排器内置工具 → 统一 spec（kind=server）。"""
    tools = getattr(orch, "components", {}).get("tools")
    tool_registry = getattr(tools, "registry", None)
    specs: list[dict[str, Any]] = []
    if tool_registry is None:
        return specs
    try:
        defs = list(tool_registry.get_tools_by_permission(affinity_level))
    except Exception:  # noqa: BLE001
        return specs
    for tool_def in defs:
        fn = tool_def.get("function") if isinstance(tool_def, dict) else {}
        name = str(fn.get("name") or "")
        if not name:
            continue
        specs.append(
            {
                "name": name,
                "title": name,
                "description": str(fn.get("description") or ""),
                "kind": "server",
                "parameters": fn.get("parameters")
                or {"type": "object", "properties": {}},
                "sensitive": name in registry.SENSITIVE_SERVER,
            }
        )
    return specs


def _registry_specs(user_id: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for spec in registry._all_specs(user_id):  # noqa: SLF001 —— 同包组装
        out.append(
            {
                "name": spec["name"],
                "title": spec["title"],
                "description": spec["description"],
                "kind": spec["kind"],
                "parameters": spec["parameters"],
                "sensitive": bool(spec["sensitive"]),
            }
        )
    return out


def gather_specs(orch: Any, user_id: int, affinity_level: int) -> list[dict[str, Any]]:
    """合并内置工具 + 自研 server 工具 + 客户端工具，去重（内置优先）。"""
    specs = _builtin_specs(orch, affinity_level)
    seen = {s["name"] for s in specs}
    for spec in _registry_specs(user_id):
        if spec["name"] not in seen:
            specs.append(spec)
            seen.add(spec["name"])
    return specs


def _to_openai(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        },
    }


def _resolve_spec(specs: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    for spec in specs:
        if spec["name"] == name:
            return spec
    return None


def _policy_for(orch: Any, specs: list[dict[str, Any]], spec: dict[str, Any] | None, name: str, user_id: int) -> str:
    # 显式策略覆盖优先（含未进规格表的内置工具）；敏感工具兜底不落 auto。
    override = store.get_policy(user_id, name)
    if override is not None:
        if spec is not None and name in registry.SENSITIVE_TOOLS and override == "auto":
            return "ask"
        return override
    if spec is not None:
        return registry.policy_for(user_id, spec)
    return registry.classify_server_tool(name)


async def _execute_server(
    orch: Any,
    ctx: dict[str, Any],
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """执行服务端工具：自研 handler 优先，否则走编排器调度器。"""
    if name in registry._CUSTOM_SERVER:  # noqa: SLF001
        return registry.execute_server(ctx, name, args)
    disp = getattr(orch, "components", {}).get("tools")
    if disp is None:
        return {"ok": False, "error": "tool_dispatcher_unavailable", "data": None}
    exec_args = dict(args)
    # wants_call_context 的内置工具（提醒 / 资料 / 记忆）从 _meta 取
    # user_id / session_key / character_id；缺了会落到空身份，破坏多用户隔离。
    registry_obj = getattr(disp, "registry", None)
    tool_inst = registry_obj.get(name) if registry_obj is not None else None
    if tool_inst is not None and getattr(tool_inst, "wants_call_context", False):
        exec_args["_meta"] = {
            "session_key": str(ctx.get("session_key") or ctx.get("session_id") or ""),
            "user_id": int(ctx["user_id"]),
            "turn_id": str(ctx.get("turn_id") or ""),
            "message_id": "",
            "call_id": "",
            "character_id": str(ctx.get("character_id") or ""),
        }
    try:
        result = disp.dispatch(
            name,
            exec_args,
            affinity_level=int(ctx.get("affinity_level") or 0),
            caller_id=str(ctx["user_id"]),
        )
        rd = result.to_dict()
        ok = bool(rd.get("success", True)) and not rd.get("error")
        return {"ok": ok, "data": rd.get("data"), "error": str(rd.get("error") or "")}
    except Exception as exc:  # noqa: BLE001
        logger.exception("server tool %s failed", name)
        return {"ok": False, "error": f"tool_execution_failed: {exc}", "data": None}


def _file_from_result(result: dict[str, Any]) -> dict[str, Any] | None:
    """从工具结果里识别已落库的文件产物（write_text_file 等）。"""
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, dict):
        return None
    media_id = str(data.get("media_id") or "").strip()
    if not media_id:
        return None
    return {
        "media_id": media_id,
        "filename": str(data.get("filename") or ""),
        "mime": str(data.get("mime") or ""),
        "size": int(data.get("size") or 0),
        "kind": "file",
    }


def _dedupe_files(files: list[dict[str, Any]], new: dict[str, Any]) -> bool:
    for existing in files:
        if existing.get("media_id") == new["media_id"]:
            return False
    files.append(new)
    return True


def _append_tool_message(
    messages: list[dict[str, Any]], call_id: str, payload: str
) -> None:
    messages.append(
        {"role": "tool", "tool_call_id": call_id, "content": payload[:4000]}
    )


def _pending_record(
    *,
    ctx: dict[str, Any],
    status: str,
    kind: str,
    tool: str,
    args: dict[str, Any],
    messages: list[dict[str, Any]],
    round_idx: int,
) -> dict[str, Any]:
    return store.create_pending(
        user_id=int(ctx["user_id"]),
        session_id=str(ctx.get("session_id") or ""),
        character_id=str(ctx.get("character_id") or ""),
        status=status,
        kind=kind,
        tool=tool,
        args=args,
        messages=messages,
        context={
            "query": ctx.get("query", ""),
            "device_granted": bool(ctx.get("device_granted")),
            "system_prompt": ctx.get("system_prompt", ""),
            "history": ctx.get("history", []),
            "attachments": ctx.get("attachments"),
            "affinity_level": ctx.get("affinity_level", 0),
            "session_key": ctx.get("session_key", ""),
            "turn_id": ctx.get("turn_id", ""),
            "voice_decision": ctx.get("voice_decision"),
            "temperature": ctx.get("temperature", 0.85),
            "max_tokens": ctx.get("max_tokens", 2048),
        },
        round=round_idx,
    )


async def run_rounds(
    ctx: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    specs: list[dict[str, Any]] | None = None,
    sources: list[dict[str, Any]] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> TurnOutcome:
    """从给定 messages 继续多步循环，直到终回复 / 挂起 / 拒绝。"""
    orch = ctx["orch"]
    user_id = int(ctx["user_id"])
    specs = specs or gather_specs(orch, user_id, int(ctx.get("affinity_level") or 0))
    openai_tools = [_to_openai(s) for s in specs]
    sources = sources if sources is not None else []
    events = events if events is not None else []
    files: list[dict[str, Any]] = []
    llm = ctx["llm"]
    max_rounds = AGENT_TURN_MAX_ROUNDS

    for round_idx in range(max_rounds):
        kwargs: dict[str, Any] = dict(
            messages=messages,
            system_prompt=ctx.get("system_prompt", ""),
            history=None,
            query="",
            temperature=ctx.get("temperature", 0.85),
            max_tokens=ctx.get("max_tokens", 2048),
            tools=openai_tools,
        )
        if round_idx == 0 and ctx.get("attachments"):
            kwargs["attachments"] = ctx["attachments"]
        try:
            resp = await asyncio.wait_for(
                llm.chat_with_tools(**kwargs),
                timeout=AGENT_TURN_ROUND_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 —— 单步失败降级，不拖垮整轮
            logger.warning("[runner] 第 %d 步调用失败: %s", round_idx + 1, exc)
            break
        if not isinstance(resp, dict):
            break

        tool_calls = resp.get("tool_calls") or []
        content = str(resp.get("content") or "").strip()
        if not tool_calls:
            return _finalize(ctx, messages, content, sources, events, files)

        messages.append(
            {"role": "assistant", "content": str(resp.get("content") or ""),
             "tool_calls": tool_calls}
        )

        for tc in tool_calls:
            fn = tc.get("function", {}) if isinstance(tc, dict) else {}
            name = str(fn.get("name") or "")
            args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
            call_id = str(tc.get("id") or uuid.uuid4().hex[:12])
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
            except (TypeError, ValueError, json.JSONDecodeError):
                args = {}
            spec = _resolve_spec(specs, name)
            policy = _policy_for(orch, specs, spec, name, user_id)
            kind = spec["kind"] if spec else "server"

            # 设备操控会话授权：用户本轮已确认过一次设备操控后，同一轮后续非敏感设备动作
            # （读屏 / 点按 / 输入 / 返回 / 打开普通 App）不再逐次弹确认；打开 App 后退到后台
            # 也能继续执行。打开支付/银行/券商类应用仍逐次确认；密码/验证码始终 deny。
            session_auto = False
            if (
                policy == "ask"
                and kind == "client"
                and ctx.get("device_granted")
                and name.startswith("client_device_")
                and not registry.contains_high_risk_secret(args)
                and not (
                    name == "client_device_open_app"
                    and registry.is_sensitive_app_package(str(args.get("package") or ""))
                )
            ):
                policy = "auto"
                session_auto = True

            if policy == "deny":
                _append_tool_message(
                    messages, call_id, '{"ok":false,"error":"policy_denied"}'
                )
                events.append(
                    {"type": "tool_status", "phase": "done",
                     "label": "这个操作我不能替你做", "sources": []}
                )
                continue

            if policy == "ask" or (spec is not None and spec["sensitive"] and not session_auto):
                # 高风险密码 / 验证码内容：即便用户到了确认步，后端策略也直接 deny。
                if kind == "client" and registry.contains_high_risk_secret(args):
                    _append_tool_message(
                        messages, call_id,
                        '{"ok":false,"error":"high_risk_secret_denied"}',
                    )
                    events.append(
                        {"type": "tool_status", "phase": "done",
                         "label": "密码和验证码我不能代输", "sources": []}
                    )
                    continue
                pending = _pending_record(
                    ctx=ctx, status="awaiting_confirm", kind=kind, tool=name,
                    args=args, messages=messages, round_idx=round_idx,
                )
                confirm = {
                    "id": pending["id"],
                    "label": confirm_label(name),
                    "detail": confirm_detail(name, args),
                    "tool": name,
                    "expires_in": store.PENDING_TTL_SECONDS,
                }
                events.append({"type": "tool_confirm", **confirm})
                return TurnOutcome(
                    status="needs_confirm", pending=pending, confirm=confirm,
                    sources=sources, files=files, events=events,
                )

            # auto
            if kind == "client":
                pending = _pending_record(
                    ctx=ctx, status="awaiting_client", kind="client", tool=name,
                    args=args, messages=messages, round_idx=round_idx,
                )
                client_call = {
                    "id": pending["id"],
                    "name": name,
                    "args": args,
                    "label": "正在操作手机",
                }
                events.append({"type": "tool_status", "phase": "start", "label": "正在操作手机"})
                events.append({"type": "client_tool_call", **client_call})
                return TurnOutcome(
                    status="needs_client", pending=pending, client_call=client_call,
                    sources=sources, files=files, events=events,
                )

            label = _AUTO_LABELS.get(name, "正在处理")
            events.append({"type": "tool_status", "phase": "start", "label": label})
            result = await _execute_server(orch, ctx, name, args)
            tool_sources = _sources_from_result(result)
            for src in tool_sources:
                if src not in sources:
                    sources.append(src)
            file_item = _file_from_result(result)
            if file_item is not None and len(files) < 3 and _dedupe_files(files, file_item):
                events.append({"type": "tool_files", "files": [file_item]})
            payload = json.dumps(result, ensure_ascii=False, default=str)
            _append_tool_message(messages, call_id, payload)
            events.append(
                {"type": "tool_status", "phase": "done", "label": label, "sources": tool_sources}
            )

    # 循环耗尽：用最后一条助手文本兜底；为空则交给调用方兜底链路。
    last = ""
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("content"):
            last = str(msg["content"]).strip()
            break
    return _finalize(ctx, messages, last, sources, events, files)


def _finalize(
    ctx: dict[str, Any],
    messages: list[dict[str, Any]],
    reply: str,
    sources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    files: list[dict[str, Any]] | None = None,
) -> TurnOutcome:
    """终回复落库（只写助手行），返回带 bubbles / message_id 的结果。"""
    reply = str(reply or "").strip()
    message_id = ""
    if reply:
        memory = getattr(ctx["orch"], "components", {}).get("memory")
        # record_outbound_message 经 structured_memory.add_chat 写同一 chat_history
        # 助手行（与普通单聊出站链路同表），用户行入站时已落库，此处不重复写。
        writer = getattr(memory, "record_outbound_message", None)
        if writer is not None:
            try:
                writer(
                    message=reply,
                    session_id=str(ctx.get("session_id") or ""),
                    character_id=str(ctx.get("character_id") or ""),
                    channel="app",
                )
            except Exception:  # noqa: BLE001
                logger.debug("终回复落库失败（忽略）", exc_info=True)
        message_id = _new_message_id()
    bubbles = _plan_bubbles(reply)
    return TurnOutcome(
        status="ok", reply=reply, bubbles=bubbles, message_id=message_id,
        sources=sources, files=list(files or []), events=events,
    )


def _new_message_id() -> str:
    return "m" + uuid.uuid4().hex[:16]


def _plan_bubbles(reply: str) -> list[str]:
    try:
        from api.app_v1 import style

        cfg = style.style_of("")
        return style.plan_bubbles(reply, style=cfg)
    except Exception:  # noqa: BLE001
        return [reply] if reply else []


# ── 确认 / 客户端回执续写 ─────────────────────────────────────

EXPIRED_REPLY = "刚才那件事有点久了，我没动它，需要的话再跟我说一次。"


def _orch() -> Any:
    from api.app_v1 import deps

    return deps.orchestrator()


def _llm() -> Any:
    from api.app_v1 import deps

    orch = _orch()
    return deps.llm_of(orch)


def _ctx_from_pending(pending: dict[str, Any]) -> dict[str, Any]:
    c = pending.get("context") or {}
    return {
        "orch": _orch(),
        "llm": _llm(),
        "user_id": int(pending["user_id"]),
        "session_id": str(pending.get("session_id") or ""),
        "character_id": str(pending.get("character_id") or ""),
        "query": str(c.get("query") or ""),
        "system_prompt": str(c.get("system_prompt") or ""),
        "history": c.get("history") or [],
        "attachments": c.get("attachments"),
        "affinity_level": int(c.get("affinity_level") or 0),
        "session_key": str(c.get("session_key") or ""),
        "turn_id": str(c.get("turn_id") or ""),
        "voice_decision": c.get("voice_decision"),
        "device_granted": bool(c.get("device_granted")),
        "temperature": float(c.get("temperature") or 0.85),
        "max_tokens": int(c.get("max_tokens") or 2048),
    }


def _last_tool_call(messages: list[dict[str, Any]]) -> dict[str, Any]:
    for msg in reversed(messages):
        if msg.get("role") != "assistant":
            continue
        calls = msg.get("tool_calls") or []
        if calls:
            tc = calls[0]
            fn = tc.get("function", {}) if isinstance(tc, dict) else {}
            name = str(fn.get("name") or "")
            args_raw = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
            except (TypeError, ValueError, json.JSONDecodeError):
                args = {}
            return {
                "name": name,
                "args": args,
                "call_id": str(tc.get("id") or uuid.uuid4().hex[:12]),
            }
    return {"name": "", "args": {}, "call_id": uuid.uuid4().hex[:12]}


async def resume_pending(
    pending: dict[str, Any],
    *,
    allow: bool = True,
    client_result: dict[str, Any] | None = None,
) -> TurnOutcome:
    """从挂起记录续写：确认 / 拒绝 / 客户端回执后继续同一角色循环。"""
    ctx = _ctx_from_pending(pending)
    messages = list(pending.get("messages") or [])
    call = _last_tool_call(messages)
    name = call["name"]
    args = call["args"]
    call_id = call["call_id"]

    if pending["status"] == "expired":
        # 过期回复也走终回复落库链路，生成 message_id / bubbles，避免重进会话丢失。
        outcome = _finalize(ctx, messages, EXPIRED_REPLY, [], [], [])
        outcome.status = "expired"
        return outcome

    # 旧挂起已被本次续写接手：先结案，再由循环在需要时落新的挂起。
    store.update_pending(pending["id"], pending["user_id"], status="done")

    if client_result is not None:
        payload = json.dumps(
            {
                "ok": bool(client_result.get("ok")),
                "result": client_result.get("result"),
                "error": client_result.get("error"),
            },
            ensure_ascii=False,
            default=str,
        )
        _append_tool_message(messages, call_id, payload)
        store.update_pending(
            pending["id"], pending["user_id"], messages=messages,
            status="awaiting_client",
        )
        receipt_events = [
            {"type": "tool_status", "phase": "done", "label": "已收到手机回执", "sources": []}
        ]
        return await run_rounds(ctx, messages, events=receipt_events)

    if not allow:
        _append_tool_message(messages, call_id, '{"ok":false,"error":"rejected_by_user"}')
        store.update_pending(
            pending["id"], pending["user_id"], messages=messages, status="denied"
        )
        outcome = await run_rounds(ctx, messages)
        outcome.status = "denied"
        return outcome

    # allow=True
    if pending["kind"] == "client":
        if registry.contains_high_risk_secret(args):
            _append_tool_message(
                messages, call_id, '{"ok":false,"error":"high_risk_secret_denied"}'
            )
            store.update_pending(
                pending["id"], pending["user_id"], messages=messages, status="denied"
            )
            outcome = await run_rounds(ctx, messages)
            outcome.status = "denied"
            return outcome
        # 用户已同意本轮设备操控：后续同轮设备动作走会话授权（敏感应用与密码仍拦）。
        if name.startswith("client_device_") and not (
            name == "client_device_open_app"
            and registry.is_sensitive_app_package(str(args.get("package") or ""))
        ):
            ctx["device_granted"] = True
        grant_ctx = dict(pending.get("context") or {})
        grant_ctx["device_granted"] = bool(ctx.get("device_granted"))
        pending["context"] = grant_ctx
        store.update_pending(
            pending["id"], pending["user_id"], messages=messages,
            status="awaiting_client", context=grant_ctx,
        )
        client_call = {
            "id": pending["id"],
            "name": name,
            "args": args,
            "label": "正在操作手机",
        }
        return TurnOutcome(
            status="needs_client", pending=pending, client_call=client_call
        )

    result = await _execute_server(ctx["orch"], ctx, name, args)
    _append_tool_message(
        messages, call_id, json.dumps(result, ensure_ascii=False, default=str)
    )
    store.update_pending(pending["id"], pending["user_id"], messages=messages)
    outcome = await run_rounds(ctx, messages)
    resumed_file = _file_from_result(result)
    if resumed_file is not None and len(outcome.files) < 3:
        _dedupe_files(outcome.files, resumed_file)
    return outcome


def outcome_response(outcome: TurnOutcome) -> dict[str, Any]:
    """统一端点响应信封（契约见任务 A）。"""
    resp: dict[str, Any] = {"ok": True, "status": outcome.status}
    if outcome.reply:
        resp["reply"] = outcome.reply
        resp["text"] = outcome.reply
        resp["bubbles"] = outcome.bubbles
    if outcome.message_id:
        resp["message_id"] = outcome.message_id
    if outcome.sources:
        resp["sources"] = outcome.sources
    if outcome.files:
        resp["files"] = outcome.files
    if outcome.client_call:
        resp["client_call"] = outcome.client_call
    if outcome.confirm:
        resp["confirm"] = outcome.confirm
    return resp
