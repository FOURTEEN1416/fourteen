"""MOSS-VL-Realtime-1.0 WebSocket 客户端（持续图片帧 + 提问 → 增量文本）。

官方文档：https://platform.moss.cn/docs/reference/vl-realtime
端点：wss://api.mosi.cn/v1/realtime?model=moss-vl-realtime-1.0
鉴权：握手请求头 Authorization: Bearer <MOSS_API_KEY>（只能在服务端建连）。

协议顺序：
  连接 → session.created → 发 session.configure → session.configured → session.ready
  → 每帧：input.frame → input.frame.ready(seq) → 二进制图片 → input.frame.accepted(seq)
  → input.prompt(final=true) → response.text.delta* → response.done → session.done
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from multimodal.moss_client import MossConfig, MossError

WsConnectFactory = Callable[[str, dict[str, str]], Any]


@dataclass
class VLRealtimeResult:
    text: str
    frames: int = 0
    done_reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    deltas: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "frames": self.frames,
            "done_reason": self.done_reason,
            "usage": self.usage,
        }


class MossVLRealtimeClient:
    """一次连接处理一段连续帧 + 一个（或多个）提问。"""

    def __init__(
        self,
        config: MossConfig | None = None,
        *,
        ws_factory: WsConnectFactory | None = None,
        event_timeout: float = 90.0,
    ) -> None:
        self.config = config or MossConfig.from_env()
        self._ws_factory = ws_factory
        self.event_timeout = event_timeout

    def _open(self, url: str, headers: dict[str, str]) -> Any:
        if self._ws_factory is not None:
            return self._ws_factory(url, headers)
        try:
            from websockets.asyncio.client import connect
        except ImportError as exc:  # pragma: no cover - 依赖缺失时的显式报错
            raise MossError("缺少 websockets 依赖，无法连接 MOSS 实时接口", code="missing_dependency") from exc
        return connect(url, additional_headers=headers, open_timeout=15, max_size=16 * 1024 * 1024)

    async def _recv_event(self, ws: Any) -> dict[str, Any]:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=self.event_timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise MossError("等待 MOSS 实时事件超时", code="timeout") from exc
        except Exception as exc:  # noqa: BLE001
            raise MossError(f"MOSS 实时连接中断: {exc}", code="connection_closed") from exc
        if isinstance(raw, bytes):
            raise MossError("MOSS 实时理解返回了意外的二进制消息", code="protocol_error")
        try:
            event = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            raise MossError("MOSS 实时事件不是合法 JSON", code="protocol_error") from exc
        if not isinstance(event, dict):
            raise MossError("MOSS 实时事件结构异常", code="protocol_error")
        etype = str(event.get("type") or "")
        if etype == "error":
            code = str(event.get("code") or "")
            message = str(event.get("message") or code or "MOSS realtime error")
            raise MossError(message, code=code)
        if etype == "input.frame.rejected":
            reason = str(event.get("reason") or "input.frame.rejected")
            raise MossError(reason, code="input_frame_rejected")
        return event

    async def _wait_event(
        self,
        ws: Any,
        event_type: str,
        *,
        seq_no: int | None = None,
        skip_types: set[str] | None = None,
    ) -> dict[str, Any]:
        while True:
            event = await self._recv_event(ws)
            etype = str(event.get("type") or "")
            if etype == event_type and (seq_no is None or event.get("seq_no") == seq_no):
                return event
            if etype == "session.done":
                raise MossError(
                    f"会话提前结束（等待 {event_type}）: {event.get('reason') or ''}".strip(),
                    code="session_done_early",
                )
            if skip_types and etype in skip_types:
                continue

    async def _send_json(self, ws: Any, payload: dict[str, Any]) -> None:
        await ws.send(json.dumps(payload, ensure_ascii=False))

    async def describe_frames(
        self,
        frames: Sequence[bytes],
        prompt: str,
        *,
        system_prompt: str | None = None,
        mime_type: str = "image/jpeg",
        frame_interval_s: float = 1.0,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
    ) -> VLRealtimeResult:
        """依次送入图片帧后提问，返回增量拼接后的完整回答。"""
        if not frames:
            raise ValueError("至少需要 1 帧图片")
        if not prompt.strip():
            raise ValueError("prompt 不能为空")
        headers = self.config.auth_headers()
        url = self.config.ws_model_url(self.config.vl_realtime_model)
        async with self._open(url, headers) as ws:
            await self._wait_event(ws, "session.created")
            configure: dict[str, Any] = {
                "type": "session.configure",
                "prompt": "",
                "include_usage": True,
            }
            if system_prompt:
                configure["system_prompt"] = system_prompt
            if max_new_tokens is not None:
                configure["max_new_tokens"] = int(max_new_tokens)
            if temperature is not None:
                configure["temperature"] = float(temperature)
            await self._send_json(ws, configure)
            configured = await self._wait_event(ws, "session.configured")
            await self._wait_event(ws, "session.ready")
            max_frame_bytes = int(configured.get("max_frame_bytes") or 0)

            seq_no = 0
            for idx, frame in enumerate(frames):
                if not frame:
                    raise ValueError("图片帧不能为空")
                if max_frame_bytes and len(frame) > max_frame_bytes:
                    raise MossError(
                        f"单帧超过 max_frame_bytes={max_frame_bytes}",
                        code="frame_too_large",
                    )
                meta = {
                    "type": "input.frame",
                    "seq_no": seq_no,
                    "timestamp": float(idx * frame_interval_s),
                    "mime_type": mime_type,
                }
                await self._send_json(ws, meta)
                await self._wait_event(ws, "input.frame.ready", seq_no=seq_no)
                await ws.send(frame)
                await self._wait_event(ws, "input.frame.accepted", seq_no=seq_no)
                seq_no += 1

            await self._send_json(
                ws,
                {
                    "type": "input.prompt",
                    "seq_no": seq_no,
                    "prompt": prompt,
                    "final": True,
                },
            )
            deltas: list[str] = []
            response_done = False
            done_reason = ""
            usage: dict[str, Any] = {}
            while True:
                try:
                    event = await self._recv_event(ws)
                except MossError as exc:
                    if response_done and exc.code == "connection_closed":
                        break
                    raise
                etype = str(event.get("type") or "")
                if etype == "response.text.delta":
                    piece = str(event.get("delta") or "")
                    if piece:
                        deltas.append(piece)
                elif etype == "response.done":
                    response_done = True
                    if isinstance(event.get("usage"), dict):
                        usage = event["usage"]
                elif etype == "session.done":
                    done_reason = str(event.get("reason") or "")
                    if isinstance(event.get("usage"), dict):
                        usage = event["usage"]
                    break
            return VLRealtimeResult(
                text="".join(deltas).strip(),
                frames=len(frames),
                done_reason=done_reason,
                usage=usage,
                deltas=deltas,
            )


# 供测试 / 未来视频通话帧队列复用：保存最近 N 帧的环形缓冲
class FrameRing:
    def __init__(self, maxlen: int = 8) -> None:
        self._frames: deque[bytes] = deque(maxlen=max(1, maxlen))

    def append(self, frame: bytes) -> None:
        if frame:
            self._frames.append(frame)

    def snapshot(self) -> list[bytes]:
        return list(self._frames)

    def __len__(self) -> int:
        return len(self._frames)


__all__ = ["FrameRing", "MossVLRealtimeClient", "VLRealtimeResult", "WsConnectFactory"]
