"""DSH 端侧引擎 runtime 通道（指南 §5.2 / §9.5）。

桥协议（上游 dsh-go 本地引擎 loopback）：

- ``POST {endpoint}/aiy/task``
  请求体 ``{session_id, text, attachments?, profile?}``；返回任务受理回执。
- ``GET {endpoint}/aiy/events?session_id=...``
  SSE 事件流：``delta | tool | approval | done | error``。
- ``POST {endpoint}/aiy/approve``
  请求体 ``{session_id, approval_id, decision}``。
- ``POST {endpoint}/aiy/cancel``
  请求体 ``{session_id}``。

诚实约束：
- 端点 / token 可由环境变量覆盖；默认本地回环 ``http://127.0.0.1:3080``。
- 连接失败、非 2xx、超时一律抛 :class:`DshRuntimeError`，错误原样透传，不伪造成功结果。
- 本模块不缓存任务状态；状态以引擎回执 / 事件流为准。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_ENDPOINT = "http://127.0.0.1:3080"
DEFAULT_TIMEOUT_MS = 5000


class DshRuntimeError(RuntimeError):
    """引擎不可用 / 协议错误。

    :param status: 上游 HTTP 状态码；无响应时为 ``None``。
    :param detail: 上游错误体或连接异常信息。
    """

    def __init__(self, message: str, status: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


@dataclass
class DshRuntimeClient:
    """DSH 引擎通道客户端。

    :param base_url: 引擎 loopback 地址；缺省取环境变量 ``DSH_ENGINE_URL`` / ``AGF_DSH_ENGINE_URL``。
    :param token: Bearer token；缺省取环境变量 ``DSH_ENGINE_TOKEN``。
    :param transport: 可注入的 httpx 传输（测试用 MockTransport）。
    :param timeout_ms: 单次请求超时（毫秒）。
    """

    base_url: str = field(
        default_factory=lambda: os.environ.get("DSH_ENGINE_URL", os.environ.get("AGF_DSH_ENGINE_URL", DEFAULT_ENDPOINT))
    )
    token: str | None = field(default_factory=lambda: os.environ.get("DSH_ENGINE_TOKEN") or None)
    transport: httpx.BaseTransport | None = None
    timeout_ms: int = field(
        default_factory=lambda: int(os.environ.get("DSH_ENGINE_TIMEOUT_MS", str(DEFAULT_TIMEOUT_MS)))
    )

    def _client(self) -> httpx.Client:
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=self.timeout_ms / 1000.0,
            transport=self.transport,
        )

    # ---- 任务提交 ----

    def submit_task(
        self,
        session_id: str,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"session_id": session_id, "text": text}
        if attachments:
            body["attachments"] = attachments
        if profile:
            body["profile"] = profile
        return self._post("/aiy/task", body, operation="submit_task")

    # ---- 事件流 ----

    def stream_events(self, session_id: str) -> Iterator[dict[str, Any]]:
        """订阅 SSE 事件流，逐事件 yield ``{"type": <event>, "payload": <json|raw>}``。

        连接建立失败时抛 :class:`DshRuntimeError`；流内单条事件解析失败降级为
        ``{"type": "message", "payload": raw}``，不中断整条流。
        """
        try:
            with self._client().stream("GET", "/aiy/events", params={"session_id": session_id}) as response:
                if response.status_code != 200:
                    raise DshRuntimeError(
                        f"events endpoint returned {response.status_code}",
                        status=response.status_code,
                        detail=response.text,
                    )
                event_name = "message"
                data_lines: list[str] = []
                for line in response.iter_lines():
                    if line == "":
                        if data_lines:
                            yield _parse_sse_event(event_name, data_lines)
                            event_name = "message"
                            data_lines = []
                        continue
                    if line.startswith("event:"):
                        event_name = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line.split(":", 1)[1].strip())
                if data_lines:
                    yield _parse_sse_event(event_name, data_lines)
        except httpx.HTTPError as exc:
            raise DshRuntimeError(f"dsh engine unreachable: {exc}") from exc

    # ---- 审批 / 取消 ----

    def approve(self, session_id: str, approval_id: str, decision: str) -> dict[str, Any]:
        return self._post(
            "/aiy/approve",
            {"session_id": session_id, "approval_id": approval_id, "decision": decision},
            operation="approve",
        )

    def cancel(self, session_id: str) -> dict[str, Any]:
        return self._post("/aiy/cancel", {"session_id": session_id}, operation="cancel")

    def health(self) -> dict[str, Any]:
        """读取引擎自报状态（/aiy/health，无鉴权）。"""
        try:
            with self._client() as client:
                response = client.get("/aiy/health")
        except httpx.HTTPError as exc:
            raise DshRuntimeError(f"dsh engine unreachable: {exc}") from exc
        if response.status_code != 200:
            raise DshRuntimeError(f"health returned {response.status_code}", status=response.status_code, detail=response.text)
        try:
            return response.json()
        except ValueError as exc:
            raise DshRuntimeError("health: response is not JSON", detail=response.text) from exc

    # ---- 内部 ----

    def _post(self, path: str, body: dict[str, Any], operation: str) -> dict[str, Any]:
        try:
            with self._client() as client:
                response = client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise DshRuntimeError(f"dsh engine unreachable: {exc}") from exc
        if response.status_code < 200 or response.status_code >= 300:
            raise DshRuntimeError(
                f"{operation} returned {response.status_code}",
                status=response.status_code,
                detail=response.text,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise DshRuntimeError(f"{operation}: response is not JSON", detail=response.text) from exc


def _parse_sse_event(event_name: str, data_lines: list[str]) -> dict[str, Any]:
    raw = "\n".join(data_lines)
    try:
        return {"type": event_name, "payload": json.loads(raw)}
    except ValueError:
        return {"type": event_name, "payload": raw}


def default_client() -> DshRuntimeClient:
    """按当前环境变量构造客户端；调用方负责生命周期（单次任务用完即弃）。"""
    return DshRuntimeClient()
