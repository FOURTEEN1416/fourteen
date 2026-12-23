"""Wave9 插件 / 小程序多用户隔离与全链路一致性验收。

覆盖 F3 残留：
- 用户 1 vs 用户 2：安装 / 启停 / 配置 / 卸载 / 重装恢复五件事互不影响；
- 内置插件 disable / 卸载只影响当前用户；重装清除 hidden 并恢复可用；
- 聊天门控（tool_gate 真实入口）：被停用插件的工具对该用户移除 / 拒绝，另一用户仍可用；
- 全局 ``.state.json`` 与全局清单文件零污染；损坏的用户 json 不拖垮进程。

不联网、不连真实 LLM；插件清单目录由 ``AGF_PLUGINS_DIR`` 指到临时路径，
app_v1 库由 conftest 隔离夹具指到独立 sqlite。
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent_modules import registry as module_registry
from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, store
from api.database import init_db
from orchestrator import tool_gate

EXPECTED_BUILTIN_IDS = {"call", "note", "open_app", "reminder", "share"}


@pytest.fixture
def isolated_plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGF_PLUGINS_DIR", str(tmp_path / "plugins"))
    module_registry.reload_registry()
    yield
    module_registry.reload_registry()


def _plugins_dir() -> Path:
    return Path(os.environ["AGF_PLUGINS_DIR"])


def _global_state_bytes() -> bytes:
    path = _plugins_dir() / ".state.json"
    return path.read_bytes() if path.exists() else b""


def _global_json_files() -> set[str]:
    """全局清单文件（排除每用户覆盖层 .state.user-* / .installed.user-*）。"""
    return {p.name for p in _plugins_dir().glob("*.json") if not p.name.startswith(".")}


def _install_payload(pid: str, *, base_url: str) -> dict[str, Any]:
    return {
        "id": pid,
        "kind": "app_link",
        "install_type": "deep_link",
        "name": "示例小程序",
        "title": {"zh": "示例小程序", "en": "Sample App"},
        "description": "一个用于验证安装链路的示例 app_link",
        "version": "1.0.0",
        "permissions": ["linking"],
        "install": {"scheme": "sample", "host": "open", "package": "app.sample"},
        "expose": {"tools": ["list_demo", "judge_demo"]},
        "inject": ["tools"],
        "config": {"base_url": base_url},
    }


# ── 单元：用户级真源隔离 ──────────────────────────────────


def test_user_install_does_not_pollute_global_state(isolated_plugin_dir: Any) -> None:
    """用户安装 / 启停 / 配置 / 卸载全程，全局 .state.json 与全局清单文件零改动。"""
    pid = f"iso_global_{uuid.uuid4().hex[:8]}"
    before_state = _global_state_bytes()
    global_files_before = _global_json_files()

    module_registry.install_manifest(
        _install_payload(pid, base_url="https://a.test"),
        install_type="deep_link",
        source="market",
        user_id=101,
    )
    module_registry.set_enabled(pid, False, user_id=101)
    module_registry.update_config(pid, {"mcp_url": "http://x/mcp"}, user_id=101)
    module_registry.uninstall(pid, user_id=101)

    assert _global_state_bytes() == before_state
    assert _global_json_files() == global_files_before
    # 用户自装清单在卸载后已清空（文件可留空 dict，不留任何条目）
    installs_file = _plugins_dir() / ".installed.user-101.json"
    if installs_file.exists():
        assert json.loads(installs_file.read_text(encoding="utf-8")) == {}


def test_two_users_install_enable_config_uninstall_independent(isolated_plugin_dir: Any) -> None:
    """u1 / u2 自装条目互不看见；启停、配置、卸载互不影响。"""
    pid = f"iso_pair_{uuid.uuid4().hex[:8]}"
    module_registry.install_manifest(
        _install_payload(pid, base_url="https://a.test"),
        install_type="deep_link",
        source="market",
        user_id=201,
    )
    # u2 安装同名条目，配置不同
    module_registry.install_manifest(
        _install_payload(pid, base_url="https://b.test"),
        install_type="deep_link",
        source="market",
        user_id=202,
    )

    reg = module_registry.get_registry()
    # 各自可见自己的条目
    assert reg.by_id(pid, user_id=201) is not None
    assert reg.by_id(pid, user_id=202) is not None

    items201 = {i["id"]: i for i in reg.public_items(user_id=201)}
    items202 = {i["id"]: i for i in reg.public_items(user_id=202)}
    assert items201[pid]["config"]["base_url"] == "https://a.test"
    assert items202[pid]["config"]["base_url"] == "https://b.test"

    # u1 停用 + 改配置，不影响 u2
    module_registry.set_enabled(pid, False, user_id=201)
    module_registry.update_config(pid, {"base_url": "https://a-2.test"}, user_id=201)
    assert reg.is_enabled(pid, user_id=201) is False
    assert reg.is_enabled(pid, user_id=202) is True
    items202 = {i["id"]: i for i in reg.public_items(user_id=202)}
    assert items202[pid]["config"]["base_url"] == "https://b.test"

    # u1 卸载，u2 仍在
    module_registry.uninstall(pid, user_id=201)
    assert reg.by_id(pid, user_id=201) is None
    assert reg.by_id(pid, user_id=202) is not None


def test_builtin_disable_and_hidden_isolated_per_user(isolated_plugin_dir: Any) -> None:
    """内置条目 disable / 隐藏只作用当前用户；另一用户与全局视图不受影响。"""
    reg = module_registry.get_registry()
    builtin = next(m.id for m in reg.modules if m.id in EXPECTED_BUILTIN_IDS)

    # u1 停用
    module_registry.set_enabled(builtin, False, user_id=301)
    assert reg.is_enabled(builtin, user_id=301) is False
    assert reg.is_enabled(builtin, user_id=302) is True

    # u1 隐藏（卸载内置）
    module_registry.hide_plugin(builtin, 301)
    ids301 = {i["id"] for i in reg.public_items(user_id=301)}
    ids302 = {i["id"] for i in reg.public_items(user_id=302)}
    assert builtin not in ids301
    assert builtin in ids302

    # 全局无用户视角仍完整
    assert builtin in {i["id"] for i in reg.public_items()}


def test_reinstall_clears_hidden_and_enables(isolated_plugin_dir: Any) -> None:
    """隐藏 / 停用后重装：清除 hidden、enabled=True，立即可见可用。"""
    reg = module_registry.get_registry()
    builtin = next(m.id for m in reg.modules if m.id in EXPECTED_BUILTIN_IDS)

    module_registry.hide_plugin(builtin, 401)
    module_registry.set_enabled(builtin, False, user_id=401)
    assert reg.is_hidden(builtin, 401) is True
    assert reg.is_enabled(builtin, user_id=401) is False

    payload = _install_payload(builtin, base_url="https://reinstall.test")
    payload["permissions"] = []
    module_registry.install_manifest(
        payload,
        install_type="deep_link",
        source="market",
        user_id=401,
    )

    assert reg.is_hidden(builtin, 401) is False
    assert reg.is_enabled(builtin, user_id=401) is True
    assert builtin in {i["id"] for i in reg.public_items(user_id=401)}


def test_user_install_default_enabled_not_polluted_by_global_disabled(isolated_plugin_dir: Any) -> None:
    """用户自装条目默认开启；同名全局 .state.json 的 disabled 不污染它。"""
    pid = f"iso_default_{uuid.uuid4().hex[:8]}"
    # 先在全局落一条 disabled 记录（模拟同名全局条目被关闭）
    module_registry._persist_state(  # noqa: SLF001 —— 夹具内构造全局污染参照
        pid, {"enabled": False, "source": "plugin", "install_type": "builtin", "installed_at": None}
    )
    module_registry.reload_registry()

    module_registry.install_manifest(
        _install_payload(pid, base_url="https://d.test"),
        install_type="deep_link",
        source="market",
        user_id=501,
    )
    reg = module_registry.get_registry()
    assert reg.is_enabled(pid, user_id=501) is True


def test_corrupt_user_state_does_not_crash(isolated_plugin_dir: Any) -> None:
    """半写 / 损坏的用户 json：读取回落到缺省，不抛异常、不崩进程。"""
    plugins = _plugins_dir()
    plugins.mkdir(parents=True, exist_ok=True)
    (plugins / ".state.user-601.json").write_text("{not-json", encoding="utf-8")
    (plugins / ".installed.user-601.json").write_text("[broken", encoding="utf-8")

    reg = module_registry.get_registry()
    # 以下均不得抛异常
    assert reg.is_enabled("note", user_id=601) is True
    assert reg.is_hidden("note", 601) is False
    assert reg.by_id("note", user_id=601) is not None
    items = reg.public_items(user_id=601)
    assert isinstance(items, list)


# ── HTTP / 门控真实入口 ────────────────────────────────────


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"wave9_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave9_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave9_{tag}",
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


def test_gate_blocks_disabled_tool_per_user(isolated_plugin_dir: Any) -> None:
    """tool_gate 真实入口：停用插件的工具对该用户移除 / 拒绝，另一用户仍可用。"""
    async def _run() -> None:
        async with await _client() as client:
            h1, uid1 = await _login(client)
            h2, uid2 = await _login(client)

            # 经门控真源（store）停用 u1 的天气工具；u2 不动
            store.set_plugin(uid1, "weather", enabled=False)

            blocked1 = tool_gate.disabled_tool_names(f"{uid1}:app")
            blocked2 = tool_gate.disabled_tool_names(f"{uid2}:app")
            assert "weather" in blocked1
            assert "weather" not in blocked2

            schemas = [
                {"function": {"name": "weather"}},
                {"function": {"name": "search"}},
            ]
            kept1 = [t["function"]["name"] for t in tool_gate.filter_tool_defs(f"{uid1}:app", schemas)]
            kept2 = [t["function"]["name"] for t in tool_gate.filter_tool_defs(f"{uid2}:app", schemas)]
            assert kept1 == ["search"]
            assert kept2 == ["weather", "search"]

            assert tool_gate.is_tool_allowed(f"{uid1}:app", "weather") is False
            assert tool_gate.is_tool_allowed(f"{uid2}:app", "weather") is True

            # 刷成启用后，u1 也恢复
            store.set_plugin(uid1, "weather", enabled=True)
            assert tool_gate.is_tool_allowed(f"{uid1}:app", "weather") is True

    asyncio.run(_run())


def test_plugins_disable_mirrors_gate_store_per_user(isolated_plugin_dir: Any) -> None:
    """/plugins 停用内置模块 → 门控真源 module_<id> 同步关闭；仅影响当前用户。"""
    async def _run() -> None:
        async with await _client() as client:
            h1, uid1 = await _login(client)
            h2, uid2 = await _login(client)

            resp = await client.post(f"{API_PREFIX}/plugins/note/disable", headers=h1)
            assert resp.status_code == 200, resp.text

            # 门控真源按用户隔离
            assert store.is_plugin_enabled(uid1, "module_note") is False
            assert store.is_plugin_enabled(uid2, "module_note") is True

            # /plugins 列表：u1 显示停用，u2 仍启用
            items1 = {i["id"]: i for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            items2 = {i["id"]: i for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]}
            assert items1["note"]["enabled"] is False
            assert items2["note"]["enabled"] is True

            # u1 重新启用，门控恢复
            resp = await client.post(f"{API_PREFIX}/plugins/note/enable", headers=h1)
            assert resp.status_code == 200, resp.text
            assert store.is_plugin_enabled(uid1, "module_note") is True

    asyncio.run(_run())


def test_uninstall_builtin_hides_only_current_user_and_reinstall_restores(
    isolated_plugin_dir: Any,
) -> None:
    """卸载内置条目：仅当前用户隐藏；重装后立即可见，门控恢复。"""
    async def _run() -> None:
        async with await _client() as client:
            h1, uid1 = await _login(client)
            h2, _uid2 = await _login(client)

            assert (await client.delete(f"{API_PREFIX}/plugins/note", headers=h1)).status_code == 200
            ids1 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            ids2 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]}
            assert "note" not in ids1
            assert "note" in ids2
            # 卸载后门控同步关闭
            assert store.is_plugin_enabled(uid1, "module_note") is False

            # 重装：清 hidden、可见可用
            payload = _install_payload("note", base_url="https://reinstall.test")
            resp = await client.post(f"{API_PREFIX}/plugins/install", headers=h1, json=payload)
            assert resp.status_code == 200, resp.text
            ids1 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            assert "note" in ids1
            assert store.is_plugin_enabled(uid1, "module_note") is True

    asyncio.run(_run())


def test_installed_flag_additive_on_plugin_entries(isolated_plugin_dir: Any) -> None:
    """DTO 附加 ``installed`` 布尔字段；既有字段名 / 类型不变。"""
    async def _run() -> None:
        async with await _client() as client:
            h1, _uid = await _login(client)
            resp = await client.get(f"{API_PREFIX}/plugins", headers=h1)
            assert resp.status_code == 200, resp.text
            for entry in resp.json()["items"]:
                assert isinstance(entry["installed"], bool)
                # 既有字段仍在
                assert "enabled" in entry
                assert "id" in entry

    asyncio.run(_run())
