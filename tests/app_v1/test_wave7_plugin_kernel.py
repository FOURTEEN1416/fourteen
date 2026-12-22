"""Wave7 插件内核契约测试（Cordis 风格万物皆插件）。

覆盖：
- Context 注入 / 缺失依赖禁用；effect 逆序自动回滚；
- 五种事件派发（emit / waterfall / parallel / serial / bail）；
- Profile/Bundle/Patch 深合并与叶子来源；manifest 校验；
- 热插拔 / 失败回滚；按 user + character 启停持久化与隔离；
- 内置核心插件真实加载并调用真实能力；卸载后不可用、reload 恢复；
- DSH 适配器不可用时如实降级；Skills/MCP 扩展点注册 / 列举 / 启停；
- API 端到端（/plugins、启停、审计、capability、扩展点）。

不连真实 LLM；本地 sqlite 由 conftest.isolated_stores 落到独立文件。
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pytest  # noqa: E402

from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX  # noqa: E402
from api.database import init_db  # noqa: E402
from plugin_kernel import Context, EventBus, Kernel, persistence  # noqa: E402
from plugin_kernel.config import merge_layers  # noqa: E402
from plugin_kernel.descriptor import PluginDescriptor, PluginInstance  # noqa: E402
from plugin_kernel.manifest import ManifestError, PluginManifest  # noqa: E402

# ── 夹具 ──────────────────────────────────────────────────


def _fresh_kernel() -> Kernel:
    kernel = Kernel()
    from plugin_kernel import builtins

    builtins.register_all(kernel)
    kernel.load_all()
    return kernel


def _run(coro):
    return asyncio.run(coro)


class _StatefulStub(PluginInstance):
    """可控桩插件：可配置 setup 失败，记录 dispose 与提供的服务。"""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.disposed = False

    def setup(self, ctx: Context) -> None:
        if self.fail:
            raise RuntimeError("boom")
        ctx.provide("stub", "ok")

    def dispose(self, ctx: Context) -> None:
        self.disposed = True
        ctx.retract("stub")

    def capability(self, ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "data": "stub"}


def _stub_descriptor(fail: bool = False) -> PluginDescriptor:
    return PluginDescriptor(
        manifest=PluginManifest(id="stub_plugin", name="桩插件", version="1.0.0", depends=[]),
        factory=lambda: _StatefulStub(fail=fail),
        source="test",
    )


# ── Context：注入 / 缺失依赖 ───────────────────────────────


def test_context_provide_resolves_and_child_fallbacks() -> None:
    ctx = Context()
    ctx.provide("tools", {"x": 1})
    assert ctx.has("tools")
    assert ctx.get("tools") == {"x": 1}
    child = ctx.scope("child")
    assert child.has("tools")  # 向父上下文回溯
    assert child.get("missing", None) is None
    child.provide("local", 2)
    assert child.has("local")
    assert not ctx.has("local")


def test_missing_dependency_disables_plugin_with_reason() -> None:
    kernel = Kernel()
    kernel.register(
        PluginDescriptor(
            manifest=PluginManifest(
                id="dep_plugin", name="依赖插件", version="1.0.0", depends=["no_such_service"]
            ),
            factory=lambda: _StatefulStub(),
            source="test",
        )
    )
    status = kernel.load("dep_plugin")
    assert "缺少依赖服务" in status
    assert not kernel.is_active(1, "default", "dep_plugin")
    audit = persistence.list_audit(0)
    assert any(a["plugin_id"] == "dep_plugin" and a["action"] == "disabled" for a in audit)


# ── effect：逆序自动回滚 ────────────────────────────────────


def test_effect_rollback_runs_reverse_order() -> None:
    ctx = Context()
    order: list[str] = []
    ctx.effect(lambda: order.append("a"))
    ctx.effect(lambda: order.append("b"))
    results = ctx.rollback()
    assert order == ["b", "a"]
    assert all(r["ok"] for r in results)


def test_unload_retracts_services_and_rolls_back_effects() -> None:
    kernel = Kernel()
    kernel.register(_stub_descriptor())
    assert kernel.load("stub_plugin") == "loaded"
    assert kernel.root.has("stub")
    assert kernel.unload("stub_plugin") == "unloaded"
    assert not kernel.root.has("stub")
    assert not kernel.is_active(1, "default", "stub_plugin")


# ── 五种事件派发 ───────────────────────────────────────────


def test_event_bus_emit_runs_all_handlers() -> None:
    bus = EventBus()
    seen: list[Any] = []
    bus.on("e", lambda ev, p: seen.append(p))
    bus.on("e", lambda ev, p: seen.append(str(p)))
    _run(bus.emit("e", 1))
    assert seen == [1, "1"]


def test_event_bus_waterfall_changes_payload() -> None:
    bus = EventBus()
    bus.on("w", lambda ev, p: p + 1)
    bus.on("w", lambda ev, p: p * 2)
    assert _run(bus.waterfall("w", 1)) == 4


def test_event_bus_parallel_gathers_results() -> None:
    bus = EventBus()
    bus.on("p", lambda ev, p: "a")
    bus.on("p", lambda ev, p: "b")
    assert sorted(_run(bus.parallel("p", None))) == ["a", "b"]


def test_event_bus_serial_keeps_order() -> None:
    bus = EventBus()
    bus.on("s", lambda ev, p: 1)
    bus.on("s", lambda ev, p: 2)
    assert _run(bus.serial("s", None)) == [1, 2]


def test_event_bus_bail_stops_at_first_truthy() -> None:
    bus = EventBus()
    calls: list[int] = []
    bus.on("b", lambda ev, p: (calls.append(1), "hit")[1])
    bus.on("b", lambda ev, p: calls.append(2))
    assert _run(bus.bail("b", None)) == "hit"
    assert calls == [1]


# ── 配置：Profile/Bundle/Patch 深合并 + 来源 ───────────────


def test_config_merge_layers_and_sources() -> None:
    profile = {"a": 1, "nested": {"x": 1}}
    bundle = {"b": 2, "nested": {"y": 2}}
    patch = {"a": 9, "nested": {"z": 3}}
    config, sources = merge_layers(profile, bundle, patch)
    assert config == {"a": 9, "b": 2, "nested": {"x": 1, "y": 2, "z": 3}}
    assert sources["a"] == "patch"
    assert sources["b"] == "bundle"
    assert sources["nested"]["x"] == "profile"
    assert sources["nested"]["y"] == "bundle"
    assert sources["nested"]["z"] == "patch"


# ── manifest 校验 ──────────────────────────────────────────


def test_manifest_validation_collects_reasons() -> None:
    bad = PluginManifest(id="Bad ID!", name="", version="")
    reasons = bad.validate()
    assert any("id" in r for r in reasons)
    assert any("name" in r for r in reasons)
    assert any("version" in r for r in reasons)
    with pytest.raises(ManifestError):
        bad.ensure_valid()
    good = PluginManifest(id="ok_plugin", name="OK", version="1.0.0")
    assert good.validate() == []


# ── 热插拔 / 失败回滚 ─────────────────────────────────────


def test_hot_plug_failed_setup_then_reload_recovers() -> None:
    kernel = Kernel()
    kernel.register(_stub_descriptor(fail=True))
    status = kernel.load("stub_plugin")
    assert "setup 失败" in status
    assert not kernel.is_active(1, "default", "stub_plugin")

    kernel.register(_stub_descriptor(fail=False))
    assert kernel.load("stub_plugin") == "loaded"
    assert kernel.is_active(1, "default", "stub_plugin")
    res = kernel.capability(1, "default", "stub_plugin", "ping", {})
    assert res["ok"] is True


def test_reload_rolls_back_to_previous_instance_on_failure() -> None:
    kernel = Kernel()
    descriptor = _stub_descriptor(fail=False)
    kernel.register(descriptor)
    assert kernel.load("stub_plugin") == "loaded"

    # 下一次加载失败 → 内核回滚恢复旧实例
    descriptor.factory = lambda: _StatefulStub(fail=True)
    status = kernel.reload("stub_plugin")
    assert status == "rolled_back"
    assert kernel.is_active(1, "default", "stub_plugin")
    res = kernel.capability(1, "default", "stub_plugin", "ping", {})
    assert res["ok"] is True


# ── 按 user + character 持久化与隔离 ────────────────────────


def test_persistence_user_character_isolation() -> None:
    kernel = _fresh_kernel()
    pid = "core_world"

    # 未覆盖 → 默认启用
    assert kernel.is_active(1, "default", pid)

    # user 1 对角色 default 禁用
    kernel.set_enabled(1, "default", pid, False)
    assert not kernel.is_active(1, "default", pid)
    # user 2 不受影响
    assert kernel.is_active(2, "default", pid)
    # user 1 其他角色不受影响
    assert kernel.is_active(1, "other", pid)

    state = persistence.get_state(1, "default", pid)
    assert state is not None and state["enabled"] is False
    states = persistence.list_states(1)
    assert any(s["plugin_id"] == pid for s in states)

    # 重新启用恢复
    kernel.set_enabled(1, "default", pid, True)
    assert kernel.is_active(1, "default", pid)


# ── 内置核心插件：真实加载 + 真实能力 ──────────────────────


def test_core_plugins_load_and_expose_real_capabilities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AI_GF_KNOWLEDGE_INDEX_DIR", str(tmp_path / "knowledge"))
    kernel = _fresh_kernel()
    items = kernel.list_plugins(1, "default")
    assert len(items) >= 10
    by_id = {p["id"]: p for p in items}

    # 工具注册表：真实列出 client/server/mcp 工具
    tools = kernel.capability(1, "default", "core_tools", "list", {})
    assert tools["ok"] is True
    assert isinstance(tools["data"]["tools"], list)
    assert any(t["kind"] == "client" for t in tools["data"]["tools"])

    # 插件中心：真实读取 agent_modules 注册表
    modules = kernel.capability(1, "default", "core_modules", "list", {})
    assert modules["ok"] is True
    assert {"call", "note", "open_app", "reminder", "share"} <= {m["id"] for m in modules["data"]["items"]}

    # LLM：测试编排器未装配 → 如实降级（available=false + 原因）
    llm = kernel.capability(1, "default", "core_llm", "status", {})
    assert llm["ok"] is True
    assert llm["data"]["available"] is False
    assert llm["data"]["reason"]

    # 记忆：投影表通路返回真实结构（空库为 facts=[]）
    memory = kernel.capability(1, "default", "core_memory", "facts", {"keyword": "测试"})
    assert memory["ok"] is True
    assert "facts" in memory["data"]
    assert memory["data"]["source"] in {"structured", "projection"}

    # 知识检索：真实走 knowledge service 检索（空库 chunks=[]）
    knowledge = kernel.capability(1, "default", "core_knowledge", "search", {"query": "爱好"})
    assert knowledge["ok"] is True
    assert "chunks" in knowledge["data"]

    # 世界账本：真实读 world service 视图
    world = kernel.capability(1, "default", "core_world", "now", {})
    assert world["ok"] is True
    assert world["data"]["available"] is True
    assert "view" in world["data"]

    # 设备上下文：真实读 store_device（未上报则 context=None）
    device = kernel.capability(1, "default", "core_device", "latest", {})
    assert device["ok"] is True
    assert device["data"]["available"] is True

    # 设备桥：真实列出客户端工具与 MCP 服务器
    bridge = kernel.capability(1, "default", "core_device_bridge", "client_tools", {})
    assert bridge["ok"] is True
    assert isinstance(bridge["data"]["tools"], list)

    # 编排观测：事件记录缓冲可用
    observer = kernel.capability(1, "default", "core_observer", "events", {})
    assert observer["ok"] is True
    assert isinstance(observer["data"]["events"], list)

    # UI 契约：产出两张卡契约
    ui = kernel.capability(1, "default", "core_ui_contract", "contracts", {})
    assert ui["ok"] is True
    assert len(ui["data"]["contracts"]) == 2

    # 内核登记表里每个插件都有 manifest 与服务清单
    for _pid, desc in by_id.items():
        assert desc["name"].strip()
        assert desc["version"]
        assert isinstance(desc["provided_services"], list)


def test_unload_makes_capability_unavailable_and_reload_restores() -> None:
    kernel = _fresh_kernel()
    pid = "core_world"

    before = kernel.capability(1, "default", pid, "now", {})
    assert before["ok"] is True

    assert kernel.unload(pid) == "unloaded"
    after = kernel.capability(1, "default", pid, "now", {})
    assert after["ok"] is False
    assert after["error"] == "plugin_disabled_or_unloaded"

    assert kernel.reload(pid) in {"loaded", "already_loaded", "rolled_back"}
    restored = kernel.capability(1, "default", pid, "now", {})
    assert restored["ok"] is True
    assert restored["data"]["available"] is True


# ── DSH 适配器：不可用如实降级 ────────────────────────────


def test_dsh_adapter_honest_degradation() -> None:
    kernel = _fresh_kernel()
    res = kernel.capability(1, "default", "ext_dsh", "status", {})
    assert res["ok"] is False
    assert res["error"] == "dsh_not_available"
    assert res["data"]["available"] is False
    assert res["data"]["reason"]
    assert res["data"]["mode"] == "none"


# ── Skills / MCP 扩展点：注册 / 列举 / 启停 ─────────────────


def test_extension_points_register_list_toggle() -> None:
    kernel = _fresh_kernel()
    kernel.extensions.register(
        "skill", "demo_skill", name="演示技能", description="演示", handler=lambda p: {"ok": True}
    )
    items = kernel.extensions.list("skill")
    demo = next(i for i in items if i["id"] == "demo_skill")
    assert demo["enabled"] is True

    assert kernel.extensions.set_enabled("skill", "demo_skill", False)
    assert next(i for i in kernel.extensions.list("skill") if i["id"] == "demo_skill")["enabled"] is False
    call = kernel.extensions.call("skill", "demo_skill", {})
    assert call["ok"] is False
    assert call["error"] == "extension_disabled"

    # 未注册条目
    assert kernel.extensions.get("skill", "missing") is None
    assert kernel.extensions.call("mcp", "missing", {})["error"] == "extension_not_found"


# ── API 端到端 ─────────────────────────────────────────────


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"wave7_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave7_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave7_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    login = await client.post(
        "/api/auth/login",
        json={"login": email, "password": "Passw0rd!123"},
    )
    assert login.status_code == 200, login.text
    body = login.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, int(body["user"]["id"])


def test_api_plugin_list_enable_disable_capability_audit() -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)

            # 清单：核心插件全部返回
            resp = await client.get(f"{API_PREFIX}/plugins", headers=headers)
            assert resp.status_code == 200, resp.text
            items = resp.json()["items"]
            assert len(items) >= 10
            ids = {p["id"] for p in items}
            assert {"core_tools", "core_world", "core_memory", "ext_dsh"} <= ids

            # 世界能力真实可调
            resp = await client.post(
                f"{API_PREFIX}/plugins/core_world/capability",
                headers=headers,
                json={"action": "now", "params": {"character_id": "default"}},
            )
            assert resp.status_code == 200, resp.text
            world = resp.json()
            assert world["ok"] is True
            assert world["data"]["available"] is True

            # 禁用覆盖层 → 能力不可用；审计记录可查
            resp = await client.post(
                f"{API_PREFIX}/plugins/core_world/disable", headers=headers
            )
            assert resp.status_code == 200, resp.text
            resp = await client.post(
                f"{API_PREFIX}/plugins/core_world/capability",
                headers=headers,
                json={"action": "now", "params": {"character_id": "default"}},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["error"] == "plugin_disabled_or_unloaded"

            resp = await client.get(f"{API_PREFIX}/plugins/audit", headers=headers)
            assert resp.status_code == 200, resp.text
            audit = resp.json()["items"]
            assert any(a["plugin_id"] == "core_world" and a["action"] == "disabled" for a in audit)

            # 重新启用恢复
            resp = await client.post(
                f"{API_PREFIX}/plugins/core_world/enable", headers=headers
            )
            assert resp.status_code == 200, resp.text
            resp = await client.post(
                f"{API_PREFIX}/plugins/core_world/capability",
                headers=headers,
                json={"action": "now", "params": {"character_id": "default"}},
            )
            assert resp.json()["ok"] is True

            # 扩展点列举
            resp = await client.get(f"{API_PREFIX}/extensions?kind=skill", headers=headers)
            assert resp.status_code == 200, resp.text
            assert isinstance(resp.json()["items"], list)

            # 未知插件 404
            resp = await client.get(f"{API_PREFIX}/plugins/no_such", headers=headers)
            assert resp.status_code == 404

    asyncio.run(_run())
