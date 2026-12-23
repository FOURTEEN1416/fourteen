"""跨 App 票据 / 结果回写 / 事件流路由（指南 §3.4、§9.3）。

链路：
- ``POST /integration/tickets``：App 端签发一次性票据，绑定当前 user_id 与可选 problem_id；
- ``GET /integration/tickets/{ticket}``：外部 App 兑换（一次性，兑换即作废）；
- ``POST /integration/results``：外部 App 回写结果，重复写返回 ``RESULT_CONFLICT``；
- ``GET /integration/stream``：App 端 SSE，订阅当前用户的 ``integration.result`` 事件。

存储口径
--------
票据以 App BFF 自有 SQLite 表 ``app_v18_integration_ticket`` 为准（与其它
``app_v18_*`` 表同一库文件，WAL）。生产 uvicorn 跑多 worker，进程内字典 / 队列
只承担本进程只读缓存与即时推送：
- 签发 / 兑换 / 回写的状态判定一律以 DB 事务为准；
- 兑换用条件 UPDATE 一次性消费，避免两个 worker 同时兑换成功；
- SSE 除本进程队列即时推送外，每 ``_STREAM_POLL_SEC`` 轮询一次 DB 中属于本用户的
  已完成票据，跨 worker 写入的结果由此兜底送达。

时钟经 ``_now`` 可注入，测试可控 TTL。路由前缀由 ``api/app_v1/router.py`` 统一挂载；
外部兑换 / 回写端点可由装配层再挂到 ``/api`` 根路径（见施工指南 §9.3）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent_runtime import store as agent_store
from api.app_v1 import _db, deps, store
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
_STREAM_POLL_SEC = float(os.environ.get("INTEGRATION_STREAM_POLL_SEC", "1"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_v18_integration_ticket (
  ticket TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  result TEXT,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  consumed_at REAL
);
"""

_DB_LOCK = threading.Lock()
_DB_INIT: set[str] = set()

# ── 进程内只读缓存 + 本进程订阅队列（DB 为准；多 worker 下缓存仅缩短本进程读路径）──
_state: dict[str, TicketRecord] = {}
_lock = threading.Lock()
_subscribers: dict[int, list[asyncio.Queue[dict[str, Any]]]] = {}
_sub_lock = threading.Lock()


def _ensure() -> None:
    key = str(store.db_path().resolve())
    if key in _DB_INIT:
        return
    with _DB_LOCK:
        if key in _DB_INIT:
            return
        with sqlite3.connect(store.db_path(), timeout=10.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        _DB_INIT.add(key)


@contextmanager
def _connect() -> Any:
    _ensure()
    with _db.pooled(store.db_path()) as conn:
        yield conn


def _now() -> float:
    """当前时间戳（秒）；测试可 monkeypatch 注入可控时钟。"""
    return time.time()


class TicketRecord:
    """一张跨端票据的服务端记录（由 DB 行重建；判定以 DB 为准）。"""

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


def _row_to_record(row: sqlite3.Row) -> TicketRecord:
    """把 DB 行重建为 TicketRecord；``payload`` 内携带 problem_id 等深链参数。"""
    payload = json.loads(row["payload"] or "{}")
    record = TicketRecord(
        ticket=row["ticket"],
        user_id=int(row["user_id"]),
        problem_id=str(payload.get("problem_id") or ""),
        src_session=str(payload.get("src_session") or ""),
        scheme=str(payload.get("scheme") or ""),
        host=str(payload.get("host") or ""),
        package=str(payload.get("package") or ""),
        issued_at=float(row["created_at"]),
        expires_at=float(row["expires_at"]),
    )
    record.used = row["status"] in ("consumed", "done")
    record.result = json.loads(row["result"]) if row["result"] else None
    record.result_at = (
        float(row["consumed_at"]) if row["result"] and row["consumed_at"] is not None else None
    )
    return record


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


def _poll_done_events(user_id: int, yielded: set[str]) -> list[dict[str, Any]]:
    """跨 worker 兜底：读 DB 中本用户已完成、本连接尚未送达的票据结果。"""
    events: list[dict[str, Any]] = []
    with _connect() as conn:
        rows = conn.execute(
            "SELECT ticket, result, payload FROM app_v18_integration_ticket "
            "WHERE user_id=? AND status='done'",
            (user_id,),
        ).fetchall()
    for row in rows:
        ticket = row["ticket"]
        if ticket in yielded:
            continue
        yielded.add(ticket)
        payload = json.loads(row["payload"] or "{}")
        events.append(
            {
                "ticket": ticket,
                "judge_result": json.loads(row["result"]) if row["result"] else None,
                "problem_id": str(payload.get("problem_id") or ""),
            }
        )
    return events


def _sse(event: dict[str, Any]) -> str:
    return f"event: integration.result\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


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
    problem_id = body.problem_id.strip()
    src_session = body.src_session.strip()
    payload = json.dumps(
        {
            "problem_id": problem_id,
            "src_session": src_session,
            "scheme": scheme,
            "host": host,
            "package": package,
        },
        ensure_ascii=False,
    )
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_v18_integration_ticket"
            "(ticket, user_id, payload, status, result, created_at, expires_at, consumed_at) "
            "VALUES(?,?,?,'pending',NULL,?,?,NULL)",
            (ticket, int(user.id), payload, now, now + body.ttl_sec),
        )

    record = TicketRecord(
        ticket=ticket,
        user_id=int(user.id),
        problem_id=problem_id,
        src_session=src_session,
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
    with _connect() as conn:
        # 条件 UPDATE 在 DB 层完成一次性消费：多 worker 并发时只有一个能命中 pending。
        cur = conn.execute(
            "UPDATE app_v18_integration_ticket SET status='consumed', consumed_at=? "
            "WHERE ticket=? AND status='pending' AND expires_at>?",
            (now, ticket, now),
        )
        row = conn.execute(
            "SELECT * FROM app_v18_integration_ticket WHERE ticket=?", (ticket,)
        ).fetchone()

    if row is None:
        raise AppError(ERR_TICKET_NOT_FOUND, "票据不存在", status_code=404)
    if now >= row["expires_at"]:
        raise AppError(ERR_TICKET_EXPIRED, "票据已过期", status_code=410)
    if cur.rowcount == 0:
        raise AppError(ERR_TICKET_USED, "票据已使用", status_code=410)

    record = _row_to_record(row)
    with _lock:
        _state[ticket] = record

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
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM app_v18_integration_ticket WHERE ticket=?", (body.ticket,)
        ).fetchone()
        if row is None:
            raise AppError(ERR_TICKET_NOT_FOUND, "票据不存在", status_code=404)
        if now >= row["expires_at"]:
            raise AppError(ERR_TICKET_EXPIRED, "票据已过期", status_code=410)
        record = _row_to_record(row)
        if record.result is not None:
            raise AppError(ERR_RESULT_CONFLICT, "结果已回写，重复提交被拒绝", status_code=409)
        if not record.problem_id:
            raise AppError(ERR_PROBLEM_NOT_FOUND, "票据未关联问题", status_code=404)
        cur = conn.execute(
            "UPDATE app_v18_integration_ticket SET status='done', result=? "
            "WHERE ticket=? AND status IN ('pending','consumed')",
            (json.dumps(body.judge_result, ensure_ascii=False), body.ticket),
        )
        if cur.rowcount == 0:
            raise AppError(ERR_RESULT_CONFLICT, "结果已回写，重复提交被拒绝", status_code=409)

    record.result = body.judge_result
    record.result_at = now
    with _lock:
        _state[body.ticket] = record

    _publish(
        record.user_id,
        {"ticket": body.ticket, "judge_result": record.result, "problem_id": record.problem_id},
    )
    logger.info("integration.result.recorded ticket=%s user_id=%s", body.ticket, record.user_id)
    _audit(record.user_id, body.ticket, "integration.result.recorded", f"problem={record.problem_id}")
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
        yielded: set[str] = set()
        last_heartbeat = _now()
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=_STREAM_POLL_SEC)
                    yield _sse(event)
                except asyncio.TimeoutError:
                    pass
                # 跨 worker 兜底：DB 中本用户已完成的票据，本连接尚未送达即补发。
                for event in _poll_done_events(uid, yielded):
                    yield _sse(event)
                if _now() - last_heartbeat >= _HEARTBEAT_SEC:
                    yield ": heartbeat\n\n"
                    last_heartbeat = _now()
        finally:
            _unsubscribe(uid, queue)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
