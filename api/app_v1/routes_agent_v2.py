"""内置 Agent 工作台（L2）路由：工具注册表 / 权限中心 / 任务引擎 / MCP。

前缀由 ``router.py`` 统一挂在 ``/api/app/v1``；鉴权口径同其它 BFF 路由
（``deps.current_user``）。所有读写按 ``user_id`` 隔离。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agent_runtime import engine, registry, store, turn_runner
from agent_runtime.mcp_client import McpClient, McpError, demo_handle
from api.app_v1 import deps
from api.app_v1.contracts import (
    ERR_DUPLICATE,
    ERR_INPUT,
    ERR_MODULE,
    ERR_OFFLINE,
    AppError,
)
from api.database import User

logger = logging.getLogger("api.app_v1.routes_agent_v2")

router = APIRouter(tags=["app-v1-agent-v2"])


# ── 请求体 ──────────────────────────────────────────────────


class PolicyBody(BaseModel):
    policy: str = Field(..., description="auto / ask / deny")


class TaskBody(BaseModel):
    goal: str = Field(..., min_length=1, max_length=2000)
    character_id: str = Field("", max_length=128)


class ApproveBody(BaseModel):
    step_id: str
    allow: bool
    remember: bool = False


class ClientResultBody(BaseModel):
    step_id: str
    ok: bool
    result: Any = None
    error: str = ""


class ConfirmBody(BaseModel):
    confirm_id: str = Field(..., min_length=1, max_length=64)
    allow: bool


class ConfirmClientResultBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    ok: bool
    result: Any = None
    error: str | None = None


class InterjectBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class McpBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    url: str = Field(..., min_length=1, max_length=512)
    enabled: bool = True


# ── 工具注册表 / 权限中心 ────────────────────────────────────


@router.get("/agent/tools")
async def list_tools(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    return {
        "items": registry.list_specs(int(user.id)),
        "mcp_servers": registry.list_mcp_servers(int(user.id)),
    }


@router.put("/agent/tools/{name}/policy")
async def set_tool_policy(
    name: str,
    body: PolicyBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    try:
        result = registry.set_policy(int(user.id), name, body.policy)
    except KeyError as exc:
        raise AppError(ERR_MODULE, "工具不存在", retryable=False) from exc
    except ValueError as exc:
        raise AppError(ERR_INPUT, "权限取值非法", retryable=False) from exc
    except PermissionError as exc:
        raise AppError(
            ERR_INPUT, "敏感工具不能设为自动执行（auto）", retryable=False
        ) from exc
    return result


# ── 任务 ────────────────────────────────────────────────────


@router.get("/agent/tasks")
async def list_tasks(
    limit: int = 20,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return {"items": engine.list_tasks(int(user.id), limit)}


@router.post("/agent/tasks")
async def create_task(
    body: TaskBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return await engine.create_task(int(user.id), body.character_id, body.goal)


@router.get("/agent/tasks/{task_id}")
async def get_task(
    task_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return await engine.get_task_detail(int(user.id), task_id)


@router.post("/agent/tasks/{task_id}/approve")
async def approve_task(
    task_id: str,
    body: ApproveBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return await engine.approve_task(
        int(user.id), task_id, body.step_id, body.allow, body.remember
    )


@router.post("/agent/tasks/{task_id}/client-result")
async def client_result(
    task_id: str,
    body: ClientResultBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return await engine.client_result(
        int(user.id), task_id, body.step_id, body.ok, body.result, body.error
    )


# ── 聊天内确认 / 客户端回执续写（2.0.0）───────────────────────


@router.post("/agent/confirm")
async def agent_confirm(
    body: ConfirmBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """敏感工具确认：allow 真执行并续写同一角色回复；拒绝则自然说明。"""
    user_id = int(user.id)
    pending = store.get_pending(body.confirm_id, user_id)
    if pending is None:
        raise AppError(ERR_INPUT, "确认不存在或已过期", retryable=False)
    if pending["status"] in ("done", "denied", "cancelled"):
        raise AppError(ERR_DUPLICATE, "该操作已处理", retryable=False)
    if pending["status"] == "expired":
        return {
            "ok": True,
            "status": "expired",
            "reply": turn_runner.EXPIRED_REPLY,
            "text": turn_runner.EXPIRED_REPLY,
            "bubbles": [turn_runner.EXPIRED_REPLY],
        }
    outcome = await turn_runner.resume_pending(pending, allow=body.allow)
    return turn_runner.outcome_response(outcome)


@router.post("/agent/client-result")
async def agent_client_result(
    body: ConfirmClientResultBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """客户端工具回执：把执行结果 / 错误回灌并续写同一角色回复。"""
    user_id = int(user.id)
    pending = store.get_pending(body.id, user_id)
    if pending is None:
        raise AppError(ERR_INPUT, "客户端回执不存在", retryable=False)
    if pending["status"] != "awaiting_client":
        raise AppError(ERR_DUPLICATE, "客户端回执不存在或已处理", retryable=False)
    outcome = await turn_runner.resume_pending(
        pending,
        allow=True,
        client_result={"ok": body.ok, "result": body.result, "error": body.error},
    )
    return turn_runner.outcome_response(outcome)


@router.post("/agent/tasks/{task_id}/interject")
async def interject(
    task_id: str,
    body: InterjectBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return engine.interject(int(user.id), task_id, body.message)


@router.post("/agent/tasks/{task_id}/cancel")
async def cancel_task(
    task_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return engine.cancel_task(int(user.id), task_id)


@router.post("/agent/tasks/{task_id}/resume")
async def resume_task(
    task_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return await engine.resume_task(int(user.id), task_id)


# ── 审计 ────────────────────────────────────────────────────


@router.get("/agent/audit")
async def list_audit(
    limit: int = 50,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return {"items": store.list_audit(int(user.id), limit)}


# ── MCP 服务器配置 ──────────────────────────────────────────


def _validate_url(url: str) -> None:
    if not url.startswith(("http://", "https://")):
        raise AppError(ERR_INPUT, "MCP 地址必须为 http/https", retryable=False)


async def _refresh_mcp(user_id: int, mcp_id: str) -> dict[str, Any]:
    server = store.get_mcp(user_id, mcp_id)
    if server is None:
        raise AppError(ERR_MODULE, "MCP 服务器不存在", retryable=False)
    client = McpClient(server["url"], transport=engine.mcp_transport())
    try:
        await client.initialize()
        tools = await client.list_tools()
        store.save_mcp_tools(user_id, mcp_id, tools)
    except McpError as exc:
        store.save_mcp_tools(user_id, mcp_id, [])
        raise AppError(
            ERR_OFFLINE, f"MCP 连接失败: {exc}", retryable=True, retry_after_sec=5
        ) from exc
    finally:
        await client.close()
    return store.get_mcp(user_id, mcp_id)  # type: ignore[return-value]


@router.get("/agent/mcp")
async def list_mcp(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    return {"items": store.list_mcp(int(user.id))}


@router.post("/agent/mcp")
async def create_mcp(
    body: McpBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    _validate_url(body.url)
    mcp_id = body.url.strip().rstrip("/").replace("https://", "").replace(
        "http://", ""
    ).replace("/", "_")[:64] or f"mcp-{len(store.list_mcp(int(user.id)))}"
    store.upsert_mcp(int(user.id), mcp_id, body.name, body.url, body.enabled)
    refreshed: dict[str, Any] | None = None
    refresh_error = ""
    if body.enabled:
        try:
            refreshed = await _refresh_mcp(int(user.id), mcp_id)
        except AppError as exc:
            refresh_error = exc.detail
    return {"ok": True, "server": refreshed or store.get_mcp(int(user.id), mcp_id),
            "refresh_error": refresh_error}


@router.delete("/agent/mcp/{mcp_id}")
async def delete_mcp(
    mcp_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    if not store.delete_mcp(int(user.id), mcp_id):
        raise AppError(ERR_MODULE, "MCP 服务器不存在", retryable=False)
    return {"ok": True}


@router.post("/agent/mcp/{mcp_id}/refresh")
async def refresh_mcp(
    mcp_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    return {"ok": True, "server": await _refresh_mcp(int(user.id), mcp_id)}


@router.post("/agent/mcp/demo")
async def mcp_demo(
    request: Request,
    user: User = Depends(deps.current_user),
) -> JSONResponse:
    """内置 demo JSON-RPC 端点（鉴权口径同其它路由）。"""
    body = await request.json()
    result = demo_handle(body)
    return JSONResponse(result)
