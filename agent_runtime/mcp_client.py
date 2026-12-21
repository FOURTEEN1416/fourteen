"""HTTP MCP 客户端（JSON-RPC 2.0 over HTTP POST）+ 内置 demo handler。

支持 JSON 响应与 SSE（``text/event-stream``）两种回包；``initialize`` /
``tools/list`` / ``tools/call`` 三个方法；超时 8s。

demo handler 既是路由 ``/agent/mcp/demo`` 的纯函数实现，也被任务引擎通过
真实 HTTP 客户端调用；测试可注入 ASGI transport 走同一套客户端代码。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger("agent_runtime.mcp")

DEMO_SERVER_ID = "demo"
DEFAULT_TIMEOUT = 8.0


class McpError(Exception):
    """MCP 调用失败（网络 / 协议 / 远端错误）。"""


def _parse_sse(text: str) -> dict[str, Any]:
    """从 SSE 流文本里取最后一条 ``data:`` JSON。"""
    last: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            last = line[5:].strip()
    if last is None:
        raise McpError("empty sse response")
    return json.loads(last)


class McpClient:
    """一条 MCP 服务器连接；可注入 transport / 复用 client 便于测试。"""

    def __init__(
        self,
        url: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: Any = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.url = url
        self.timeout = timeout
        self._transport = transport
        self._client = client

    async def _http(self) -> httpx.AsyncClient:
        if self._client is not None:
            return self._client
        self._client = httpx.AsyncClient(
            transport=self._transport, timeout=self.timeout
        )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            body["params"] = params
        try:
            client = await self._http()
            resp = await client.post(self.url, json=body)
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            data = (
                _parse_sse(resp.text)
                if "text/event-stream" in ctype
                else resp.json()
            )
        except McpError:
            raise
        except Exception as exc:  # noqa: BLE001 —— 网络/协议错误统一收口
            raise McpError(f"mcp request failed: {exc}") from exc
        if isinstance(data, dict) and data.get("error"):
            raise McpError(f"mcp error: {data['error']}")
        return data.get("result") if isinstance(data, dict) else data

    async def initialize(self) -> None:
        await self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agent-v2-workbench"},
            },
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self.request("tools/list")
        tools = (result or {}).get("tools") or []
        out: list[dict[str, Any]] = []
        for t in tools:
            out.append(
                {
                    "name": t.get("name") or "",
                    "description": t.get("description") or "",
                    "inputSchema": t.get("inputSchema")
                    or {"type": "object", "properties": {}},
                }
            )
        return [t for t in out if t["name"]]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        result = await self.request("tools/call", {"name": name, "arguments": arguments})
        if isinstance(result, dict):
            content = result.get("content")
            if isinstance(content, list):
                parts = []
                for c in content:
                    if isinstance(c, dict):
                        parts.append(str(c.get("text") or json.dumps(c, ensure_ascii=False)))
                    else:
                        parts.append(str(c))
                return "\n".join(parts)
            return json.dumps(result, ensure_ascii=False, default=str)
        return str(result)


# ── 内置 demo handler（纯函数，路由与测试共用）─────────────────────────


_DEMO_APP: Any = None


def demo_asgi_app() -> Any:
    """内置 demo 的内存 ASGI 应用（引擎经真实 HTTP 客户端调用它）。"""
    global _DEMO_APP
    if _DEMO_APP is None:
        from fastapi import FastAPI

        app = FastAPI()

        @app.post("/")
        async def _rpc(payload: dict) -> dict[str, Any]:
            return demo_handle(payload)

        _DEMO_APP = app
    return _DEMO_APP


def demo_asgi_transport() -> httpx.ASGITransport:
    return httpx.ASGITransport(app=demo_asgi_app())


def demo_handle(payload: dict[str, Any]) -> dict[str, Any]:
    """对一条 JSON-RPC 请求做出响应；不做鉴权（鉴权在路由层统一处理）。"""
    method = payload.get("method")
    req_id = payload.get("id")

    if method == "initialize":
        result: Any = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "serverInfo": {"name": "agent-demo"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "mcp_demo_time",
                    "description": "返回服务器当前本地时间（YYYY-MM-DD HH:MM:SS）",
                    "inputSchema": {"type": "object", "properties": {}},
                },
                {
                    "name": "mcp_demo_echo",
                    "description": "回显传入的文本",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"text": {"type": "string", "description": "回显文本"}},
                        "required": ["text"],
                    },
                },
            ]
        }
    elif method == "tools/call":
        params = payload.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        if name == "mcp_demo_time":
            from utils.local_time import now_local

            result = {
                "content": [
                    {"type": "text", "text": now_local().strftime("%Y-%m-%d %H:%M:%S")}
                ]
            }
        elif name == "mcp_demo_echo":
            result = {"content": [{"type": "text", "text": str(args.get("text") or "")}]}
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"unknown tool: {name}"},
            }
    else:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"unknown method: {method}"},
        }
    return {"jsonrpc": "2.0", "id": req_id, "result": result}
