"""W5/W6：DSH 端侧引擎 runtime 通道、路由与插件清单测试。

纪律：
- 不依赖 cargo / Gradle / 真机构建；HTTP 层用 httpx.MockTransport 替身；
- 清单做 JSON / schema 级校验（v2 registry 读取器属 W2 范围，未就绪）；
- 错误原样透传：非 2xx / 连接失败 / 超时都抛 DshRuntimeError，不伪造成功。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from orchestrator.runtime_router import route_task, route_task_detail
from services.runtime_dsh import DshRuntimeClient, DshRuntimeError

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "config" / "plugins" / "dsh_engine.json"


# ---- 插件清单 ----


def test_manifest_schema_fields() -> None:
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert data["schema"] == "aiy.plugin/2"
    assert re.fullmatch(r"^[a-z][a-z0-9_]{2,31}$", data["id"])
    assert data["id"] == "dsh_engine"
    assert data["kind"] == "runtime"
    assert data["embedded"] is True
    assert data["target"] == "dsh"
    assert data["endpoint"].startswith("http://127.0.0.1:")
    assert isinstance(data["permissions"], list) and data["permissions"]
    assert data["config"]["endpoint_env"] == "DSH_ENGINE_URL"


# ---- runtime_dsh：成功快照 ----


def test_submit_task_ok() -> None:
    captured: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["auth"] = req.headers.get("authorization")
        captured["body"] = json.loads(req.content)
        return httpx.Response(200, json={"task_id": "t-1", "session_id": "s-1"})

    client = DshRuntimeClient(base_url="http://127.0.0.1:3080", token="tok", transport=httpx.MockTransport(handler))
    out = client.submit_task("s-1", "列出下载目录", attachments=[{"kind": "image"}], profile={"name": "x"})
    assert out == {"task_id": "t-1", "session_id": "s-1"}
    assert captured["auth"] == "Bearer tok"
    assert captured["body"] == {
        "session_id": "s-1",
        "text": "列出下载目录",
        "attachments": [{"kind": "image"}],
        "profile": {"name": "x"},
    }


def test_approve_and_cancel_snapshot() -> None:
    body: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        body[req.url.path] = json.loads(req.content)
        return httpx.Response(200, json={"ok": True})

    client = DshRuntimeClient(base_url="http://x", transport=httpx.MockTransport(handler))
    assert client.approve("s", "a-1", "approve")["ok"] is True
    assert client.cancel("s")["ok"] is True
    assert body["/aiy/approve"] == {
        "session_id": "s",
        "approval_id": "a-1",
        "decision": "approve",
    }
    assert body["/aiy/cancel"] == {"session_id": "s"}


def test_stream_events_sse_parse() -> None:
    sse = (
        'event: delta\ndata: {"text": "你好"}\n\n'
        'event: approval\ndata: {"approval_id": "a-1"}\n\n'
        "event: message\ndata: not-json\n"
    )
    client = DshRuntimeClient(
        base_url="http://x", transport=httpx.MockTransport(lambda _: httpx.Response(200, content=sse))
    )
    events = list(client.stream_events("s"))
    assert events[0] == {"type": "delta", "payload": {"text": "你好"}}
    assert events[1] == {"type": "approval", "payload": {"approval_id": "a-1"}}
    assert events[2] == {"type": "message", "payload": "not-json"}


# ---- runtime_dsh：错误透传 ----


def test_submit_task_http_error() -> None:
    client = DshRuntimeClient(
        base_url="http://x",
        transport=httpx.MockTransport(lambda _: httpx.Response(502, text="bad gateway")),
    )
    with pytest.raises(DshRuntimeError) as exc:
        client.submit_task("s", "t")
    assert exc.value.status == 502
    assert "bad gateway" in exc.value.detail


def test_submit_task_unreachable() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = DshRuntimeClient(base_url="http://x", transport=httpx.MockTransport(handler))
    with pytest.raises(DshRuntimeError):
        client.submit_task("s", "t")


def test_stream_events_unreachable() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = DshRuntimeClient(base_url="http://x", transport=httpx.MockTransport(handler))
    with pytest.raises(DshRuntimeError):
        list(client.stream_events("s"))


# ---- 路由 ----


def test_router_explicit_provider_wins() -> None:
    assert route_task({"text": "随便", "provider": "academic_mcp"}) == "academic_mcp"


def test_router_routing_hint_maps() -> None:
    assert route_task({"text": "x", "routing": {"hint": "dsh"}}) == "dsh_engine"
    assert route_task({"routing": {"hint": "academic"}}) == "academic_mcp"
    assert route_task({"routing": {"hint": "native"}}) == "native"


def test_router_keyword_classification() -> None:
    assert route_task({"text": "列出下载目录最大的 5 个文件"}) == "dsh_engine"
    assert route_task({"text": "帮我打开某个应用"}) == "dsh_engine"
    assert route_task({"text": "帮我写一篇论文综述"}) == "academic_mcp"
    assert route_task({"text": "今天天气怎么样"}) == "native"


def test_router_dscript_branch_disabled() -> None:
    detail = route_task_detail({"text": "工程制图判分"})
    assert detail["provider"] == "native"
    assert "disabled" in detail["reason"]
