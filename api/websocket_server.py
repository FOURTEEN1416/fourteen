from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from typing import Any

from fastapi import HTTPException

try:
    import websockets
    from websockets.asyncio.server import serve
    HAS_WEBSOCKETS = True
except ImportError:
    HAS_WEBSOCKETS = False
logger = logging.getLogger("websocket_server")
MAX_CLIENTS = 1000
def _lease_touch(session_key: str) -> None:
    try:
        from proactive import runtime_plane
        runtime_plane.session_touch(session_key)
    except Exception:  # noqa: BLE001
        pass
def _lease_release(session_key: str) -> None:
    try:
        from proactive import runtime_plane
        runtime_plane.session_release(session_key)
    except Exception:  # noqa: BLE001
        pass
class WebSocketServer:
    def __init__(self, orchestrator=None, host: str = "127.0.0.1", port: int = 8765):
        self._orch = orchestrator
        self.host = host
        self.port = port
        self._clients: set = set()
        self._client_lock = asyncio.Lock()
        self._running = False
        self._server_done: asyncio.Future | None = None
        self._client_tasks: dict[Any, asyncio.Task] = {}
        self._client_identity: dict[Any, dict[str, Any]] = {}
        self._client_sessions: dict[Any, str] = {}
        from api.runtime_config import resolve_api_key_enabled
        self._auth_required = resolve_api_key_enabled()
        self._api_key = os.environ.get("API_KEY", "")
    async def start(self):
        if not HAS_WEBSOCKETS:
            logger.warning("websockets not installed, WebSocket server disabled")
            return
        self._running = True
        self._server_done = asyncio.get_running_loop().create_future()
        try:
            async with serve(self._handler, self.host, self.port, ping_interval=30, ping_timeout=10):
                logger.info("WebSocket server started on %s:%d", self.host, self.port)
                try:
                    await self._server_done
                except asyncio.CancelledError:
                    logger.info("WebSocket server shutting down")
                    raise
        finally:
            self._running = False
            self._server_done = None
    async def stop(self):
        self._running = False
        if self._server_done is not None and not self._server_done.done():
            self._server_done.set_result(None)
        tasks: list[asyncio.Task] = []
        async with self._client_lock:
            for task in list(self._client_tasks.values()):
                if not task.done():
                    task.cancel()
                    tasks.append(task)
            self._client_tasks.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        close_tasks: list[asyncio.Task] = []
        async with self._client_lock:
            for ws in list(self._clients):
                close_tasks.append(asyncio.ensure_future(ws.close()))
            self._clients.clear()
        if close_tasks:
            await asyncio.gather(*close_tasks, return_exceptions=True)
    def _authenticate(self, api_token: str, jwt_token: str) -> dict[str, Any] | None:
        if jwt_token:
            try:
                from api.auth_jwt import verify_token
                payload = verify_token(jwt_token, expected_type="access")
            except Exception:  # noqa: BLE001  verify_token 抛 HTTPException
                return None
            sub = payload.get("sub")
            try:
                user_id = int(sub) if sub is not None else None
            except (TypeError, ValueError):
                user_id = None
            if user_id is None:
                return None
            return {"user_id": user_id, "method": "jwt"}
        if not self._auth_required:
            return {"user_id": None, "method": "open"}
        import hmac
        if api_token and self._api_key and hmac.compare_digest(api_token, self._api_key):
            return {"user_id": None, "method": "apikey"}
        return None
    async def _verify_jwt_subject(
        self, identity: dict[str, Any], jwt_token: str
    ) -> dict[str, Any] | None:
        if not jwt_token:
            return identity
        from api.auth_jwt import authenticate_access_token
        from api.database import _async_session
        try:
            async with _async_session() as db:
                principal = await authenticate_access_token(db, jwt_token)
        except Exception:  # noqa: BLE001  HTTPException(401/404) 与读库失败一律拒
            return None
        return {
            "user_id": principal.user_id,
            "method": "jwt",
            "role": principal.role,
            "principal": principal,
        }
    async def _handler(self, websocket):
        api_token = ""
        jwt_token = ""
        try:
            path = websocket.request.path if hasattr(websocket.request, 'path') else str(websocket.request)
            if '?' in path:
                query = path.split('?', 1)[1]
                params = dict(p.split('=', 1) for p in query.split('&') if '=' in p)
                api_token = params.get('token', '') or ''
                jwt_token = params.get('jwt', '') or params.get('access_token', '') or ''
        except Exception as e:
            logger.debug("token parse failed, falling back: %s", e)
        identity = self._authenticate(api_token, jwt_token)
        if identity is not None and identity.get("method") == "jwt":
            identity = await self._verify_jwt_subject(identity, jwt_token)
        if identity is None and self._auth_required and not jwt_token and not api_token:
            try:
                auth_message = await asyncio.wait_for(websocket.recv(), timeout=10.0)
                auth_data = json.loads(auth_message)
            except asyncio.TimeoutError:
                logger.warning("WebSocket 认证超时")
                await websocket.close(code=1008, reason="Authentication timeout")
                return
            except json.JSONDecodeError:
                logger.warning("WebSocket 认证消息格式错误")
                await websocket.close(code=1008, reason="Invalid authentication format")
                return
            api_token = str(auth_data.get("token", "") or "")
            jwt_token = str(auth_data.get("jwt", "") or auth_data.get("access_token", "") or "")
            identity = self._authenticate(api_token, jwt_token)
            if identity is not None and identity.get("method") == "jwt":
                identity = await self._verify_jwt_subject(identity, jwt_token)
        if identity is None:
            logger.warning("WebSocket 认证失败：缺少有效 JWT/API Key")
            await websocket.close(code=1008, reason="Authentication required")
            return
        authed_user_id = identity["user_id"]
        from uuid import uuid4

        from api.session_manager import resolve_owned_session
        anonymous_prefix = f"anonymous:web:{uuid4().hex}:"
        default_session = ""
        async with self._client_lock:
            if len(self._clients) >= MAX_CLIENTS:
                await websocket.close(code=1013, reason="连接已满")
                return
            self._clients.add(websocket)
            current_task = asyncio.current_task()
            if current_task is not None:
                self._client_tasks[websocket] = current_task
            self._client_identity[websocket] = identity
        try:
            async for message in websocket:
                try:
                    data = json.loads(message)
                    msg_type = data.get("type", "chat")
                    if msg_type == "chat":
                        if authed_user_id is not None:
                            from api.routers.chat_routes import _chat_rate_guard
                            try:
                                _chat_rate_guard(authed_user_id)
                            except HTTPException as exc:
                                await websocket.send(json.dumps({
                                    "type": "error", "error": "RATE_LIMITED",
                                    "message": str(exc.detail),
                                }, ensure_ascii=False))
                                await websocket.close(code=1013, reason="Rate limit exceeded")
                                break
                        user_msg = data.get("message", "")
                        raw_session = str(data.get("session_id") or "").strip()
                        if authed_user_id is not None:
                            session_id = resolve_owned_session(raw_session or default_session, authed_user_id)
                        else:
                            session_id = raw_session if raw_session.startswith(anonymous_prefix) else anonymous_prefix + (raw_session or "default")
                        default_session = session_id
                        from api.byok import ensure_user_has_key, load_user_llm_config
                        from api.routers.chat_routes import _resolve_character_id
                        character_id = await _resolve_character_id(
                            str(data.get("character_id") or "default"),
                            identity.get("principal"),
                        )
                        user_llm_config = None
                        if authed_user_id is not None:
                            from api.database import _async_session
                            async with _async_session() as db:
                                from api.consent import consumption_allowed
                                if not await consumption_allowed(db, authed_user_id):
                                    try:
                                        await websocket.send(json.dumps({
                                            "type": "error",
                                            "error": "CONSENT_REQUIRED",
                                            "needs_consent": True,
                                        }, ensure_ascii=False))
                                    except Exception as send_err:  # noqa: BLE001
                                        logger.debug("consent frame send failed: %s", send_err)
                                    continue
                                user_llm_config = await load_user_llm_config(authed_user_id, self._orch, db)
                        else:
                            config_owner = (getattr(self._orch, "components", None) or {}).get("config")
                            ensure_user_has_key(None, getattr(getattr(config_owner, "config", None), "llm", None))
                        if session_id:
                            async with self._client_lock:
                                self._client_sessions[websocket] = str(session_id)
                            await asyncio.to_thread(_lease_touch, str(session_id))
                        use_stream = data.get("stream", False)
                        message_type = data.get("message_type", "text")
                        file_url = data.get("file_url", "")
                        if use_stream and self._orch and hasattr(self._orch, 'process_message_stream'):
                            await websocket.send(json.dumps({
                                "type": "stream_start",
                                "session_id": session_id,
                                "message_type": message_type,
                            }))
                            stream_gen = self._orch.process_message_stream(
                                user_msg, session_id, message_type, character_id=character_id,
                                user_llm_config=user_llm_config, user_id=authed_user_id,
                            )
                            ended = False
                            try:
                                async for event in stream_gen:
                                    if isinstance(event, str):
                                        event = {"type": "token", "content": event}
                                    if event.get("type") == "token":
                                        await websocket.send(json.dumps({
                                            "type": "stream_token",
                                            "content": event.get("content", ""),
                                            "message_type": message_type,
                                        }, ensure_ascii=False))
                                        ack = event.get("_ack")
                                        if callable(ack):
                                            ack()
                                    elif event.get("type") == "done":
                                        ended = True
                                        await websocket.send(json.dumps({
                                            "type": "stream_end",
                                            "session_id": session_id,
                                            "message_type": message_type,
                                            "reply": event.get("reply", ""),
                                            "emotion": event.get("emotion"),
                                        }, ensure_ascii=False))
                                    elif event.get("type") == "error":
                                        ended = True
                                        await websocket.send(json.dumps({
                                            "type": "error", "session_id": session_id,
                                            "message": event.get("error", "stream_failed"),
                                            "reply": event.get("reply", ""),
                                        }, ensure_ascii=False))
                            finally:
                                with contextlib.suppress(Exception):
                                    await stream_gen.aclose()
                            if not ended:
                                await websocket.send(json.dumps({
                                    "type": "stream_end",
                                    "session_id": session_id,
                                    "message_type": message_type,
                                }))
                        elif self._orch:
                            send_failure = None
                            async def publish(result, session_id=session_id, message_type=message_type, file_url=file_url):
                                nonlocal send_failure
                                try:
                                    await websocket.send(json.dumps({
                                        "type": "reply", "session_id": session_id,
                                        "content": result.get("reply", ""),
                                        "emotion": result.get("emotion"),
                                        "trace_id": result.get("trace_id", ""),
                                        "message_type": message_type, "file_url": file_url,
                                    }, ensure_ascii=False))
                                    return str(result.get("reply") or "")
                                except Exception as exc:
                                    send_failure = exc
                                    return ""
                            await self._orch.process_message(
                                user_msg, session_id, message_type, character_id=character_id,
                                user_llm_config=user_llm_config, user_id=authed_user_id,
                                reply_sender=publish,
                            )
                            if send_failure is not None:
                                raise send_failure
                    elif msg_type == "ping":
                        await websocket.send(json.dumps({"type": "pong"}))
                except json.JSONDecodeError:
                    await websocket.send(json.dumps({"type": "error", "message": "Invalid JSON"}))
                except (PermissionError, ValueError, HTTPException) as exc:
                    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                    await websocket.send(json.dumps({"type": "error", "message": detail}, ensure_ascii=False))
                except websockets.exceptions.ConnectionClosed:
                    break
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("WebSocket handler error")
                    try:
                        await websocket.send(json.dumps({"type": "error", "message": "internal_error"}))
                    except websockets.exceptions.ConnectionClosed:
                        break
        except websockets.exceptions.ConnectionClosed:
            pass
        except asyncio.CancelledError:
            logger.debug("WebSocket handler cancelled for %s", getattr(websocket, "id", ""))
            raise
        finally:
            released_key = ""
            async with self._client_lock:
                released_key = str(self._client_sessions.get(websocket) or "")
                self._clients.discard(websocket)
                self._client_tasks.pop(websocket, None)
                self._client_identity.pop(websocket, None)
                self._client_sessions.pop(websocket, None)
                if released_key and released_key in self._client_sessions.values():
                    released_key = ""
            if released_key:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(_lease_release, released_key)
            with contextlib.suppress(Exception):
                await websocket.close()
    async def send_proactive_to_session(self, session_key: str, content: str) -> int:
        msg = json.dumps({"type": "proactive", "content": content}, ensure_ascii=False)
        target = str(session_key or "")
        if not target:
            return 0
        async with self._client_lock:
            clients = [
                ws for ws, sid in self._client_sessions.items()
                if sid == target and ws in self._clients
            ]
        if not clients:
            return 0
        disconnected: set = set()
        delivered = 0
        async def _send(ws) -> bool:
            try:
                await ws.send(msg)
                return True
            except Exception:  # noqa: BLE001
                disconnected.add(ws)
                return False
        results = await asyncio.gather(*[_send(ws) for ws in clients])
        delivered = sum(1 for ok in results if ok)
        if disconnected:
            async with self._client_lock:
                self._clients -= disconnected
                for ws in disconnected:
                    self._client_sessions.pop(ws, None)
        return delivered
    async def broadcast_proactive(self, content: str):
        msg = json.dumps({"type": "proactive", "content": content}, ensure_ascii=False)
        delivered = await self._broadcast_count_delivered(msg)
        if delivered == 0:
            raise RuntimeError(
                f"websocket 主动消息未送达任何客户端（client_count={self.client_count}）"
            )
    async def _broadcast_count_delivered(self, message: str) -> int:
        disconnected: set = set()
        async def send_to_client(ws) -> bool:
            try:
                await ws.send(message)
                return True
            except websockets.exceptions.ConnectionClosed:
                disconnected.add(ws)
            except Exception:  # noqa: BLE001
                disconnected.add(ws)
            return False
        async with self._client_lock:
            clients = list(self._clients)
        if not clients:
            return 0
        results = await asyncio.gather(
            *[send_to_client(ws) for ws in clients], return_exceptions=True
        )
        delivered = sum(1 for r in results if r is True)
        if disconnected:
            async with self._client_lock:
                self._clients -= disconnected
        return delivered
    @property
    def client_count(self) -> int:
        return len(self._clients)
    def active_session_keys(self) -> set[str]:
        return {
            str(sid)
            for ws, sid in self._client_sessions.items()
            if sid and ws in self._clients
        }
