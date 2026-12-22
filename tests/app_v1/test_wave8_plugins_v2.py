"""Wave8 插件内核 v2 契约测试（宿主后端）。

覆盖：
- v1 旧 5 条清单原样可读，public DTO 字段不破坏；
- install 一个 app_link 清单后，市场列表可见其标签 / 权限 / 暴露工具；
- disable 后条目能力标记消失，enable 恢复；
- uninstall 删除条目；
- install/enable/disable/uninstall/config 事件可经 /agent/audit 查询；
- inject 依赖未就绪时插件不激活；
- 校验错误路径（非法 kind / install_type）返回 400。

不联网、不连真实 LLM；插件清单目录由 ``AGF_PLUGINS_DIR`` 指到临时路径。
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]

from agent_modules import registry as module_registry  # noqa: E402
from agent_runtime import service_registry  # noqa: E402
from api.app_factory import create_api_app  # noqa: E402
from api.app_v1 import API_PREFIX  # noqa: E402
from api.database import init_db  # noqa: E402

EXPECTED_V1_IDS = {"call", "note", "open_app", "reminder", "share"}


@pytest.fixture
def isolated_plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGF_PLUGINS_DIR", str(tmp_path / "plugins"))
    module_registry.reload_registry()
    yield
    module_registry.reload_registry()


# ── 单元：v1 兼容 ─────────────────────────────────────────


def test_v1_modules_still_loadable_with_public_shape() -> None:
    registry = module_registry.get_registry()
    ids = {m.id for m in registry.modules}
    assert ids >= EXPECTED_V1_IDS

    items = registry.public_items()
    by_id = {item["id"]: item for item in items}
    for module_id in EXPECTED_V1_IDS:
        item = by_id[module_id]
        assert item["name"].strip()
        assert item["description"].strip()
        assert isinstance(item["permissions"], list)
        assert item["kind"] == "tool"  # v1 缺省映射
        assert item["enabled"] is True
        for ins in item["instructions"]:
            import re

            re.compile(ins["pattern"])
            assert ins["description"].strip()


# ── 单元：inject 就绪判定 ─────────────────────────────────


def test_inject_not_ready_keeps_plugin_inactive() -> None:
    svc = service_registry.get_service_registry()
    svc.register("tools", ready=False)
    try:
        assert svc.inject_ready(["tools"]) is False
        assert svc.inject_ready([]) is True

        svc.mark_ready("tools", True)
        assert svc.inject_ready(["tools"]) is True
    finally:
        svc.cleanup("__wave8_probe__")


# ── E2E：安装 / 启停 / 卸载 / 审计 ─────────────────────────


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    email = f"wave8_{tag}@example.com"
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "username": f"wave8_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave8_{tag}",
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


def _install_payload(pid: str) -> dict[str, Any]:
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
        "config": {"base_url": "https://example.test"},
    }


def test_plugin_install_toggle_uninstall_and_audit(isolated_plugin_dir: Any) -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, uid = await _login(client)
            pid = f"demo_app_{uuid.uuid4().hex[:8]}"

            # 安装
            resp = await client.post(
                f"{API_PREFIX}/plugins/install",
                headers=headers,
                json=_install_payload(pid),
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["ok"] is True

            # 列表可见：标签 / 权限 / 暴露工具 / app_link 默认 ask
            resp = await client.get(f"{API_PREFIX}/plugins", headers=headers)
            assert resp.status_code == 200, resp.text
            items = {item["id"]: item for item in resp.json()["items"]}
            assert pid in items
            entry = items[pid]
            assert entry["kind"] == "app_link"
            assert entry["enabled"] is True
            assert entry["permissions"] == ["linking"]
            assert entry["expose"]["tools"] == ["list_demo", "judge_demo"]
            assert entry["policy"] == "ask"
            assert entry["title"]["zh"] == "示例小程序"

            # 禁用 → 标记消失
            resp = await client.post(f"{API_PREFIX}/plugins/{pid}/disable", headers=headers)
            assert resp.status_code == 200, resp.text
            resp = await client.get(f"{API_PREFIX}/plugins", headers=headers)
            entry = next(i for i in resp.json()["items"] if i["id"] == pid)
            assert entry["enabled"] is False

            # 启用 → 恢复
            resp = await client.post(f"{API_PREFIX}/plugins/{pid}/enable", headers=headers)
            assert resp.status_code == 200, resp.text
            resp = await client.get(f"{API_PREFIX}/plugins", headers=headers)
            entry = next(i for i in resp.json()["items"] if i["id"] == pid)
            assert entry["enabled"] is True

            # 配置变更
            resp = await client.put(
                f"{API_PREFIX}/plugins/{pid}/config",
                headers=headers,
                json={"config": {"base_url": "https://updated.test", "mcp_url": "http://x/mcp"}},
            )
            assert resp.status_code == 200, resp.text
            config = resp.json()["config"]
            assert config["base_url"] == "https://updated.test"
            assert config["mcp_url"] == "http://x/mcp"
            h2, _uid2 = await _login(client)
            # 用户级安装隔离：他人看不到该条目，也不能对其启停/改配置/卸载
            items2 = {
                i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]
            }
            assert pid not in items2
            assert (await client.post(f"{API_PREFIX}/plugins/{pid}/disable", headers=h2)).status_code == 404
            assert (
                await client.put(f"{API_PREFIX}/plugins/{pid}/config", headers=h2, json={"config": {"base_url": "https://x"}})
            ).status_code == 404
            assert (await client.delete(f"{API_PREFIX}/plugins/{pid}", headers=h2)).status_code == 404
            # 安装清单不落全局目录，仅落该用户覆盖层
            import os

            plugin_dir = Path(os.environ["AGF_PLUGINS_DIR"])
            assert not (plugin_dir / f"{pid}.json").exists()
            assert (plugin_dir / f".installed.user-{uid}.json").exists()

            # 审计可查
            resp = await client.get(f"{API_PREFIX}/agent/audit?limit=200", headers=headers)
            assert resp.status_code == 200, resp.text
            audit = resp.json()["items"]
            events = {(a["step_id"], a["tool"]) for a in audit}
            assert ("plugin.install", pid) in events
            assert ("plugin.disable", pid) in events
            assert ("plugin.enable", pid) in events
            assert ("plugin.config", pid) in events

            # 卸载 → 条目移除
            resp = await client.delete(f"{API_PREFIX}/plugins/{pid}", headers=headers)
            assert resp.status_code == 200, resp.text
            resp = await client.get(f"{API_PREFIX}/plugins", headers=headers)
            assert pid not in {item["id"] for item in resp.json()["items"]}

            # 卸载后再操作 → 404
            resp = await client.post(f"{API_PREFIX}/plugins/{pid}/enable", headers=headers)
            assert resp.status_code == 404

    asyncio.run(_run())


def test_install_validation_rejects_bad_kind_and_type(isolated_plugin_dir: Any) -> None:
    async def _run() -> None:
        async with await _client() as client:
            headers, _uid = await _login(client)

            bad_kind = _install_payload("demo_bad_kind")
            bad_kind["kind"] = "not_a_kind"
            resp = await client.post(
                f"{API_PREFIX}/plugins/install", headers=headers, json=bad_kind
            )
            assert resp.status_code == 400

            bad_type = _install_payload("demo_bad_type")
            bad_type["install_type"] = "ftp_upload"
            resp = await client.post(
                f"{API_PREFIX}/plugins/install", headers=headers, json=bad_type
            )
            assert resp.status_code == 400

    asyncio.run(_run())


def test_plugin_toggle_isolated_per_user_and_kernel_view_reachable(
    isolated_plugin_dir: Any,
) -> None:
    """启停覆盖层按用户隔离；内核视角清单独占 /plugins/kernel 不被遮蔽。"""

    async def _run() -> None:
        async with await _client() as client:
            h1, _ = await _login(client)
            h2, _ = await _login(client)

            resp = await client.post(f"{API_PREFIX}/plugins/note/disable", headers=h1)
            assert resp.status_code == 200, resp.text
            listed1 = {
                i["id"]: i
                for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]
            }
            listed2 = {
                i["id"]: i
                for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]
            }
            assert listed1["note"]["enabled"] is False
            assert listed2["note"]["enabled"] is True

            resp = await client.post(f"{API_PREFIX}/plugins/note/enable", headers=h1)
            assert resp.status_code == 200, resp.text
            resp = await client.get(f"{API_PREFIX}/plugins/kernel", headers=h1)
            assert resp.status_code == 200, resp.text
            assert {"core_world", "core_memory"} <= {p["id"] for p in resp.json()["items"]}

    asyncio.run(_run())


def test_plugin_uninstall_is_user_scoped(isolated_plugin_dir: Any) -> None:
    """用户卸载只影响自己：自装条目互不影响，内置条目按用户隐藏。"""
    async def _run() -> None:
        async with await _client() as client:
            h1, _ = await _login(client)
            h2, _ = await _login(client)
            pid = f"demo_scope_{uuid.uuid4().hex[:8]}"
            for headers, base in ((h1, "https://a.test"), (h2, "https://b.test")):
                payload = _install_payload(pid)
                payload["config"] = {"base_url": base}
                resp = await client.post(f"{API_PREFIX}/plugins/install", headers=headers, json=payload)
                assert resp.status_code == 200, resp.text

            assert (await client.delete(f"{API_PREFIX}/plugins/{pid}", headers=h1)).status_code == 200
            ids1 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            ids2 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]}
            assert pid not in ids1
            assert pid in ids2

            # 内置条目卸载：仅当前用户隐藏，不删共享文件
            assert (await client.delete(f"{API_PREFIX}/plugins/note", headers=h1)).status_code == 200
            ids1 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            ids2 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h2)).json()["items"]}
            assert "note" not in ids1 and "note" in ids2
            assert (await client.post(f"{API_PREFIX}/plugins/note/enable", headers=h2)).status_code == 200
            # 隐藏后再次显式启用可恢复
            assert (await client.post(f"{API_PREFIX}/plugins/note/enable", headers=h1)).status_code == 200
            ids1 = {i["id"] for i in (await client.get(f"{API_PREFIX}/plugins", headers=h1)).json()["items"]}
            assert "note" in ids1

    asyncio.run(_run())
