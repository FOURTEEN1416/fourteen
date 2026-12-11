from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import verify_api_key_dep
from api.auth_jwt import (
    AuthPrincipal,
    get_current_user,
    get_optional_principal,
    require_role,
)
from api.consent import require_current_consent
from api.database import User, get_db
from api.deps import deps
from api.main_routes import ChatRequest, ChatResponse, CreateSessionRequest
from api.session_manager import resolve_owned_session
from utils.character_resolver import BUILTIN_CHARACTER_ID
from utils.local_time import now_local, to_api_utc

logger = logging.getLogger("api.routers.chat_routes")
router = APIRouter(tags=["chat"])
def _owned_session(session_id: str, user_id: int) -> str:
    try:
        return resolve_owned_session(session_id, user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="不能访问其他用户的会话") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="会话标识无效") from exc
def _as_principal(candidate: Any) -> AuthPrincipal | None:
    return candidate if isinstance(candidate, AuthPrincipal) else None
async def _resolve_character_id(character_id: str, principal: AuthPrincipal | None = None) -> str:
    if character_id and character_id != BUILTIN_CHARACTER_ID:
        _assert_character_visible(character_id, principal)
        return character_id
    if character_id == BUILTIN_CHARACTER_ID and principal is not None:
        return BUILTIN_CHARACTER_ID
    from api.routers.character_routes import get_active_character_id
    return await asyncio.to_thread(get_active_character_id)
def _assert_character_visible(character_id: str, principal: AuthPrincipal | None) -> None:
    if principal is None:
        return
    from api.routers.character_routes import (
        _load_character,
        card_access_allowed,
        card_owner_key,
    )
    data = _load_character(character_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
    if not card_owner_key(data):
        return
    if card_access_allowed(data, principal):
        return
    raise HTTPException(status_code=404, detail=f"角色不存在: {character_id}")
_CHAT_MSGS_PER_MINUTE = 20
_CHAT_MSGS_PER_DAY = 500
class _SlidingWindowLimiter:
    def __init__(self, max_events: int, window_seconds: float,
                 clock: Callable[[], float] | None = None):
        self._max = max_events
        self._window = window_seconds
        self._clock = clock or time.monotonic
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
    def check(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            hits = [t for t in self._hits.get(key, ()) if now - t < self._window]
            if len(hits) >= self._max:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True
    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
class _DailyQuotaLimiter:
    def __init__(self, max_events: int, day_provider: Callable[[], str] | None = None):
        self._max = max_events
        self._day = day_provider or (lambda: now_local().date().isoformat())
        self._counters: dict[str, tuple[str, int]] = {}
        self._lock = threading.Lock()
    def check(self, key: str) -> bool:
        today = self._day()
        with self._lock:
            if len(self._counters) > 4096:
                self._counters.clear()
            day, count = self._counters.get(key, ("", 0))
            if day != today:
                day, count = today, 0
            self._counters[key] = (day, count + 1)
            return count < self._max
    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
_chat_minute_limiter = _SlidingWindowLimiter(_CHAT_MSGS_PER_MINUTE, 60.0)
_chat_daily_limiter = _DailyQuotaLimiter(_CHAT_MSGS_PER_DAY)
def _chat_rate_guard(user_id: int) -> None:
    key = f"user:{user_id}"
    if not _chat_minute_limiter.check(key) or not _chat_daily_limiter.check(key):
        raise HTTPException(status_code=429, detail="发送太频繁，请稍后再试")
class _ChatDeliveryResponse(Response):
    media_type = "application/json"
    def __init__(self, generate, session_id: str):
        super().__init__()
        self._generate = generate
        self.session_id = session_id
    async def __call__(self, scope, receive, send):
        started = False
        attempted = False
        sent = False
        failure: Exception | None = None
        async def transport(message):
            nonlocal started
            await send(message)
            if message["type"] == "http.response.start":
                started = True
        async def publish(result):
            nonlocal attempted, sent, failure
            attempted = True
            content = ChatResponse(
                reply=result.get("reply", ""), session_id=self.session_id,
                trace_id=result.get("trace_id", ""), emotion=result.get("emotion"),
            )
            try:
                await JSONResponse(content.model_dump())(scope, receive, transport)
                sent = True
                return content.reply
            except Exception as exc:
                failure = exc
                return ""
        try:
            result = await self._generate(publish)
            if not attempted:
                await publish(result)
        except (TimeoutError, ConnectionError) as exc:
            if started:
                raise
            status = 504 if isinstance(exc, TimeoutError) else 502
            await JSONResponse({"detail": "LLM response unavailable"}, status_code=status)(scope, receive, send)
        if failure is not None:
            raise failure
        if attempted and not sent:
            logger.warning("HTTP 正文未获传输确认 session=%s", self.session_id)
@router.post("/api/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(require_current_consent),
    db: AsyncSession = Depends(get_db),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    orch = deps.orch
    if not orch:
        raise HTTPException(
            status_code=503,
            detail="Orchestrator not initialized",
            headers={"X-Error-Code": "FEATURE_UNAVAILABLE"},
        )
    _chat_rate_guard(user_id)
    session_id = _owned_session(req.session_id, user_id)
    from api.byok import load_user_llm_config
    user_llm_config = await load_user_llm_config(user_id, orch, db)
    from llm_provider import select_request_llm
    try:
        select_request_llm(orch.components.get("llm"), user_id, user_llm_config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    character_id = await _resolve_character_id(req.character_id, _as_principal(principal))
    async def generate(publish):
        return await orch.process_message(
            req.message, session_id, req.message_type, character_id,
            user_llm_config=user_llm_config, user_id=user_id, reply_sender=publish,
        )
    return _ChatDeliveryResponse(generate, session_id)
@router.post("/api/chat/stream")
async def chat_stream(
    req: ChatRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(require_current_consent),
    db: AsyncSession = Depends(get_db),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    orch = deps.orch
    if not orch or not hasattr(orch, "process_message_stream"):
        raise HTTPException(
            status_code=503,
            detail="Stream not available",
            headers={"X-Error-Code": "FEATURE_UNAVAILABLE"},
        )
    _chat_rate_guard(user_id)
    session_id = _owned_session(req.session_id, user_id)
    from api.byok import load_user_llm_config
    user_llm_config = await load_user_llm_config(user_id, orch, db)
    from llm_provider import select_request_llm
    try:
        select_request_llm(orch.components.get("llm"), user_id, user_llm_config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    character_id = await _resolve_character_id(req.character_id, _as_principal(principal))
    async def event_generator():
        stream_gen = orch.process_message_stream(
            req.message,
            session_id,
            req.message_type,
            character_id,
            user_llm_config=user_llm_config,
            user_id=user_id,
        )
        try:
            async for event in stream_gen:
                if isinstance(event, str):
                    event = {"type": "token", "content": event}
                if event.get("type") == "token":
                    yield f"data: {json.dumps({'token': event.get('content', '')}, ensure_ascii=False)}\n\n"
                    ack = event.get("_ack")
                    if callable(ack):
                        ack()
                elif event.get("type") == "done":
                    yield f"data: {json.dumps({'done': True, 'session_id': session_id, 'reply': event.get('reply', ''), 'emotion': event.get('emotion'), 'process_time': event.get('process_time')}, ensure_ascii=False)}\n\n"
                else:
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            logger.debug("SSE client disconnected, cancelling stream for session %s", req.session_id)
            raise
        except TimeoutError:
            yield f"data: {json.dumps({'type': 'error', 'error': 'LLM timeout'}, ensure_ascii=False)}\n\n"
        except Exception as e:
            logger.warning("Stream error: %s", e)
            yield f"data: {json.dumps({'type': 'error', 'error': 'stream failed'}, ensure_ascii=False)}\n\n"
        finally:
            with contextlib.suppress(Exception):
                await stream_gen.aclose()
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
@router.post("/api/session")
async def create_session(
    req: CreateSessionRequest,
    _auth: bool = Security(verify_api_key_dep),
    user_id: int = Security(require_current_consent),
):
    sessions = deps.sessions
    session_id = sessions.create_session(str(user_id), "web") if sessions else _owned_session("", user_id)
    return {"session_id": session_id}
def _session_owned_by(session_id: str, user_id: int) -> bool:
    from utils.session_key import owner_of
    return owner_of(session_id) == int(user_id)
@router.get("/api/chat/history")
async def chat_history(
    session_id: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    before: int = Query(default=0, ge=0, description="旧UTC秒时间过滤；精确分页请用before_id"),
    before_id: int = Query(default=0, ge=0, description="上一页最小消息ID，严格小于该ID"),
    _auth: bool = Security(verify_api_key_dep),
    user: User = Security(get_current_user),
):
    sid = str(session_id or "").strip()
    if sid and user.role != "admin" and not _session_owned_by(sid, int(user.id)):
        raise HTTPException(status_code=404, detail="会话不存在")
    orch = deps.orch
    if not orch or not orch._memory:
        return {"messages": []}
    if sid:
        sm = getattr(orch._memory, "structured_memory", None) or getattr(orch._memory, "_sm", None)
        if sm and hasattr(sm, "get_connection"):
            try:
                messages = await asyncio.to_thread(
                    _query_history_sync, sm, sid, limit, before, before_id
                )
                return {"messages": messages, "session_id": sid,
                        "next_before_id": messages[0]["id"] if messages else None}
            except Exception as e:
                logger.warning("Failed to query chat history by session_id: %s", e)
    return {"messages": [], "session_id": sid, "next_before_id": None}
def _query_history_sync(sm, session_id: str, limit: int, before: int, before_id: int = 0) -> list[dict]:
    with sm.get_connection() as conn:
        conditions = ["session_id = ?"]
        params: list = [session_id]
        if before_id > 0:
            conditions.append("id < ?")
            params.append(before_id)
        elif before > 0:
            conditions.append("created_at < ?")
            params.append(
                datetime.fromtimestamp(before, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            )
        where_clause = " AND ".join(conditions)
        params.append(str(limit))
        rows = conn.execute(
            f"SELECT id, role, content, emotion_tag, created_at, character_id, turn_id FROM chat_history "
            f"WHERE {where_clause} ORDER BY id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        out: list[dict] = []
        for r in rows:
            item = dict(r)
            item["created_at"] = to_api_utc(item.get("created_at"))
            out.append(item)
        return out[::-1]
@router.post("/api/channels/wechat/connect")
async def manual_connect_wechat(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from wechat_direct.connector_registry import get_registry
    admin_id = _admin[0]
    try:
        result = get_registry().start_login(admin_id, slot=0, user_manager=deps.gf)
        return {**result, "message": "已触发管理员通道扫码（每人独立通道请使用 /api/wechat/channel）"}
    except Exception as e:  # noqa: BLE001
        logger.exception("管理员微信连接失败: %s", e)
        return {"status": "error", "message": str(e)}
@router.post("/api/channels/wechat/disconnect")
async def manual_disconnect_wechat(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from wechat_direct.connector_registry import get_registry
    admin_id = _admin[0]
    get_registry().disconnect(admin_id, 0)
    conn = deps.get_wechat_connector()
    if conn:
        with contextlib.suppress(Exception):
            conn.stop()
    return {"status": "disconnected", "message": "已断开管理员兼容通道"}
@router.get("/api/channels/wechat/connection-status")
async def get_wechat_connection_status(
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    from wechat_direct.wechat_connector import get_wechat_state
    uid = principal.user_id if principal is not None else None
    if uid is not None:
        state = get_wechat_state(user_id=uid)
        return {
            "status": "connected" if state.get("connected") else "idle",
            "connected": bool(state.get("connected")),
            "message": "已连接" if state.get("connected") else "未连接",
            "started_at": state.get("started_at", 0),
            "wxid": state.get("bot_id", ""),
            "owner_user_id": uid,
        }
    raise HTTPException(status_code=401, detail="需要登录后查看你的微信通道状态")
@router.get("/api/channels/wechat/status")
async def get_wechat_status(
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    from wechat_direct.wechat_connector import get_wechat_state
    uid = principal.user_id if principal is not None else None
    if uid is None:
        raise HTTPException(status_code=401, detail="需要登录后查看你的微信通道状态")
    state = get_wechat_state(user_id=uid)
    return {
        "connected": bool(state.get("connected")),
        "uptime_seconds": state.get("uptime_seconds", 0),
        "bot_id": state.get("bot_id", ""),
        "last_activity": state.get("last_activity"),
        "messages_today": state.get("messages_today", 0),
        "reconnect_attempts": state.get("reconnect_attempts", 0),
        "owner_user_id": uid,
        "channels": state.get("channels"),
    }
@router.get("/api/channels/wechat/status-stream")
async def wechat_status_stream(
    _auth: bool = Security(verify_api_key_dep),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
):
    from wechat_direct.wechat_connector import get_wechat_state
    uid = principal.user_id if principal is not None else None
    if uid is None:
        raise HTTPException(status_code=401, detail="需要登录后订阅微信状态")
    async def _event_generator():
        last_signature: tuple = ()
        heartbeat_counter = 0
        while True:
            try:
                state = get_wechat_state(user_id=uid)
                payload = {
                    "connected": bool(state.get("connected")),
                    "uptime_seconds": state.get("uptime_seconds", 0),
                    "bot_id": state.get("bot_id", ""),
                    "last_activity": state.get("last_activity"),
                    "messages_today": state.get("messages_today", 0),
                    "reconnect_attempts": state.get("reconnect_attempts", 0),
                    "owner_user_id": uid,
                }
                current_signature = (
                    payload["connected"],
                    payload["bot_id"],
                    payload["messages_today"],
                    payload["reconnect_attempts"],
                )
                if current_signature != last_signature:
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    last_signature = current_signature
                    heartbeat_counter = 0
                else:
                    heartbeat_counter += 1
                    if heartbeat_counter >= 15:
                        yield ": heartbeat\n\n"
                        heartbeat_counter = 0
            except asyncio.CancelledError:
                logger.debug("WeChat status stream client disconnected")
                break
            except Exception as e:  # noqa: BLE001
                logger.debug("WeChat status stream error: %s", e)
            await asyncio.sleep(2.0)
    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
@router.post("/api/channels/wechat/reconnect")
async def reconnect_wechat(
    _auth: bool = Security(verify_api_key_dep),
    _admin: tuple[int, User] = Depends(require_role("admin")),
):
    from wechat_direct import channel_paths
    from wechat_direct.connector_registry import get_registry
    admin_id = _admin[0]
    path = channel_paths.credentials_path(admin_id, 0)
    if path.exists():
        path.unlink()
    get_registry().disconnect(admin_id, 0)
    return {"status": "disconnected", "message": "已清除管理员通道凭证并断开（不自动重连）"}
