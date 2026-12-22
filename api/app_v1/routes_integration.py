"""跨 App 票据 / 结果回写 / 事件流路由（指南 §3.4、§9.3）。

链路：
- ``POST /integration/tickets``：App 端签发一次性票据，绑定当前 user_id 与可选 problem_id；
- ``GET /integration/tickets/{ticket}``：外部 App 兑换（一次性，兑换即作废）；
- ``POST /integration/results``：外部 App 回写结果，重复写返回 ``RESULT_CONFLICT``；
- ``GET /integration/stream``：App 端 SSE，订阅当前用户的 ``integration.result`` 事件。

存储为进程内字典 + 线程锁；时钟经 ``_now`` 可注入，测试可控 TTL。
路由前缀由 ``api/app_v1/router.py`` 统一挂载；外部兑换 / 回写端点可由装配层再挂到
``/api`` 根路径（见施工指南 §9.3）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent_runtime import store as agent_store
from api.app_v1 import deps
from api.app_v1.contracts import AppError
from api.database import User

logger = logging.getLogger("api.app_v1.integration")
router = APIRouter(tags=["app-v1-integration"])


def _audit(uid: int, ticket: str, action: str, detail: str = "") -> None:
    """写既有 agent_v2_audit 表，`/agent/audit` 可查 plugin.* 与 integration.* 事件。"""
    try:
        agent_store.add_audit(
            user_id=uid,
            task_id=ticket[:32],
            step_id=action,
            tool="integration",
            args_preview=detail[:200],
            decision=action,
            policy="",
            status="ok",
            duration_ms=0,
        )
    except Exception:  # noqa: BLE001 - 审计失败不影响主流程
        logger.warning("integration audit write failed action=%s", action)

# ── 错误码（指南 §3.4）──────────────────────────────────
ERR_TICKET_NOT_FOUND = "TICKET_NOT_FOUND"
ERR_TICKET_EXPIRED = "TICKET_EXPIRED"
ERR_TICKET_USED = "TICKET_USED"
ERR_RESULT_CONFLICT = "RESULT_CONFLICT"
ERR_TARGET_APP_MISSING = "TARGET_APP_MISSING"
ERR_PROBLEM_NOT_FOUND = "PROBLEM_NOT_FOUND"

_TICKET_TTL_DEFAULT = 600
_TICKET_TTL_MIN = 30
_TICKET_TTL_MAX = 3600
_HEARTBEAT_SEC = float(os.environ.get("INTEGRATION_HEARTBEAT_SEC", "15"))

# ── 进程内存储（线程安全；多副本部署时换 SQLite / Redis，契约不变）───────────
_state: dict[str, TicketRecord] = {}
_lock = threading.Lock()
_subscribers: dict[int, list[asyncio.Queue[dict[str, Any]]]] = {}
_sub_lock = threading.Lock()


def _now() -> float:
    """当前时间戳（秒）；测试可 monkeypatch 注入可控时钟。"""
    return time.time()


class TicketRecord:
    """一张跨端票据的服务端记录。"""

    __slots__ = (
        "ticket",
        "user_id",
        "problem_id",
        "src_session",
        "scheme",
        "host",
        "package",
        "issued_at",
        "expires_at",
        "used",
        "result",
        "result_at",
    )

    def __init__(
        self,
        ticket: str,
        user_id: int,
        problem_id: str,
        src_session: str,
        scheme: str,
        host: str,
        package: str,
        issued_at: float,
        expires_at: float,
    ) -> None:
        self.ticket = ticket
        self.user_id = user_id
        self.problem_id = problem_id
        self.src_session = src_session
        self.scheme = scheme
        self.host = host
        self.package = package
        self.issued_at = issued_at
        self.expires_at = expires_at
        self.used = False
        self.result: dict[str, Any] | None = None
        self.result_at: float | None = None


class TicketBody(BaseModel):
    problem_id: str = Field("", max_length=128)
    src_session: str = Field("", max_length=128)
    ttl_sec: int = Field(_TICKET_TTL_DEFAULT, ge=_TICKET_TTL_MIN, le=_TICKET_TTL_MAX)
    scheme: str | None = Field(None, max_length=64)
    host: str | None = Field(None, max_length=64)
    package: str | None = Field(None, max_length=128)


class ResultBody(BaseModel):
    ticket: str = Field(..., min_length=8, max_length=128)
    judge_result: dict[str, Any] = Field(default_factory=dict)


def _build_launch_uri(
    scheme: str,
    host: str,
    ticket: str,
    problem_id: str,
) -> str:
    query = f"ticket={ticket}&src=aiy"
    if problem_id:
        query = f"problem={problem_id}&{query}"
    return f"{scheme}://{host}?{query}"


def _subscribe(user_id: int) -> asyncio.Queue[dict[str, Any]]:
    """登记一条当前用户的事件订阅队列；返回队列供 SSE 生成器消费。"""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    with _sub_lock:
        _subscribers.setdefault(user_id, []).append(queue)
    return queue


def _unsubscribe(user_id: int, queue: asyncio.Queue[dict[str, Any]]) -> None:
    with _sub_lock:
        subs = _subscribers.get(user_id)
        if subs and queue in subs:
            subs.remove(queue)


def _publish(user_id: int, event: dict[str, Any]) -> None:
    with _sub_lock:
        subs = list(_subscribers.get(user_id) or [])
    for queue in subs:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # 慢消费者丢弃旧事件，不阻塞发布方。
            continue


@router.post("/integration/tickets")
async def issue_ticket(
    body: TicketBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """签发一次性票据，返回深链 URI 与过期时间。"""
    scheme = body.scheme.strip() if body.scheme is not None else os.environ.get(
        "MARKET_TEST_SCHEME", "aiy_test"
    ).strip()
    host = body.host.strip() if body.host is not None else os.environ.get(
        "MARKET_TEST_HOST", "open"
    ).strip()
    package = (body.package or "").strip()
    if not scheme or not host:
        raise AppError(ERR_TARGET_APP_MISSING, "目标应用未安装", status_code=404)

    ticket = secrets.token_urlsafe(24)
    now = _now()
    record = TicketRecord(
        ticket=ticket,
        user_id=int(user.id),
        problem_id=body.problem_id.strip(),
        src_session=body.src_session.strip(),
        scheme=scheme,
        host=host,
        package=package,
        issued_at=now,
        expires_at=now + body.ttl_sec,
    )
    with _lock:
        _state[ticket] = record

    logger.info("integration.ticket.issued ticket=%s user_id=%s", ticket, record.user_id)
    _audit(record.user_id, ticket, "integration.ticket.issued", f"problem={record.problem_id}")
    return {
        "ticket": ticket,
        "launch_uri": _build_launch_uri(scheme, host, ticket, record.problem_id),
        "expires_at": int(record.expires_at),
    }


@router.get("/integration/tickets/{ticket}")
async def redeem_ticket(ticket: str) -> dict[str, Any]:
    """兑换票据：一次性，兑换即作废；返回关联的问题 / 用户 / 来源会话。"""
    now = _now()
    with _lock:
        record = _state.get(ticket)
        if record is None:
            raise AppError(ERR_TICKET_NOT_FOUND, "票据不存在", status_code=404)
        if now >= record.expires_at:
            raise AppError(ERR_TICKET_EXPIRED, "票据已过期", status_code=410)
        if record.used:
            raise AppError(ERR_TICKET_USED, "票据已使用", status_code=410)
        record.used = True

    logger.info("integration.ticket.redeemed ticket=%s user_id=%s", ticket, record.user_id)
    _audit(record.user_id, ticket, "integration.ticket.redeemed", f"session={record.src_session}")
    return {
        "problem_id": record.problem_id,
        "user_id": record.user_id,
        "src_session": record.src_session,
    }


@router.post("/integration/results")
async def post_result(body: ResultBody) -> dict[str, Any]:
    """回写外部 App 的结果；同一张票据重复写返回 ``RESULT_CONFLICT``。"""
    now = _now()
    with _lock:
        record = _state.get(body.ticket)
        if record is None:
            raise AppError(ERR_TICKET_NOT_FOUND, "票据不存在", status_code=404)
        if now >= record.expires_at:
            raise AppError(ERR_TICKET_EXPIRED, "票据已过期", status_code=410)
        if record.result is not None:
            raise AppError(ERR_RESULT_CONFLICT, "结果已回写，重复提交被拒绝", status_code=409)
        if not record.problem_id:
            raise AppError(ERR_PROBLEM_NOT_FOUND, "票据未关联问题", status_code=404)
        record.result = body.judge_result
        record.result_at = now
        user_id = record.user_id
        ticket = record.ticket
        problem_id = record.problem_id

    _publish(
        user_id,
        {"ticket": ticket, "judge_result": record.result, "problem_id": problem_id},
    )
    logger.info("integration.result.recorded ticket=%s user_id=%s", ticket, user_id)
    _audit(user_id, ticket, "integration.result.recorded", f"problem={problem_id}")
    return {"ok": True}


root_router = APIRouter(tags=["integration-root"])


@root_router.get("/integration/tickets/{ticket}")
async def redeem_ticket_root(ticket: str) -> dict[str, Any]:
    """外部 App 兑换入口（根路径 /api/integration，指南 §9.3）。"""
    return await redeem_ticket(ticket)


@root_router.post("/integration/results")
async def post_result_root(body: ResultBody) -> dict[str, Any]:
    """外部 App 回写入口（根路径 /api/integration，指南 §9.3）。"""
    return await post_result(body)


@router.get("/integration/stream")
async def integration_stream(
    user: User = Depends(deps.current_user),
) -> StreamingResponse:
    """App 端 SSE：订阅当前用户的 ``integration.result`` 事件，心跳保活，断开即清理。"""
    uid = int(user.id)
    queue = _subscribe(uid)

    async def _gen():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_SEC)
                    yield (
                        "event: integration.result\n"
                        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    )
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            _unsubscribe(uid, queue)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
