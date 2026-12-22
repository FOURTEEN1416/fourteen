"""用户级尺度分支（完整真人沉浸 / 未成年人守护）：真生效的回归测试。

口径：不是「有字段 / 有入口 / 有占位」就算通，必须证明——
  1. GET /me/settings 默认 roleplay_mode="unguarded"（完整真人沉浸）；
  2. PUT guard 持久化；旧字段 on/off 迁移；非法值 4xx 不静默吞掉；关闭回完整；
  3. 编排器 `_roleplay_mode(user_id)` 按用户分支走，全局守护是底线；
  4. 群聊 compose.build_prompt 按分支拼对应规则块；
  5. 静态守卫：注入仍按分支拼接。

全部离线：tmp sqlite，不连真实 LLM、不写 data/。
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from api.app_v1 import API_PREFIX, store  # noqa: E402
from group_runtime import compose  # noqa: E402
from group_runtime.models import (  # noqa: E402
    Consideration,
    GroupEvent,
    Participant,
    new_event_id,
    now_ts,
)

# ── HTTP 基建 ──────────────────────────────────────────────


async def _client() -> httpx.AsyncClient:
    from api.app_factory import create_api_app
    from api.database import init_db

    await init_db()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_api_app()), base_url="http://test"
    )


async def _auth_header(c: httpx.AsyncClient, tag: str) -> dict[str, str]:
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"{tag}@example.com",
            "username": tag,
            "password": "Passw0rd!123",
            "display_name": tag,
        },
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


# ── 1. 默认完整真人沉浸 ────────────────────────────────────


def test_settings_default_unguarded() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _auth_header(c, f"rp_{tag}")
            res = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert res.status_code == 200, res.text
            assert res.json()["roleplay_mode"] == "unguarded"

    asyncio.run(_run())


# ── 2. 切换 + 旧字段迁移 + 非法值拦截 ──────────────────────


def test_settings_toggle_and_reject_invalid() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _auth_header(c, f"rp_{tag}")

            guard = await c.put(
                f"{API_PREFIX}/me/settings",
                headers=h,
                json={"roleplay_mode": "guard"},
            )
            assert guard.status_code == 200, guard.text
            assert guard.json()["roleplay_mode"] == "guard"

            back = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert back.json()["roleplay_mode"] == "guard"

            # 关闭守护，回到完整真人沉浸。
            reopen = await c.put(
                f"{API_PREFIX}/me/settings",
                headers=h,
                json={"roleplay_mode": "unguarded"},
            )
            assert reopen.json()["roleplay_mode"] == "unguarded"

            # 旧字段迁移：off→guard，on→unguarded。
            legacy_off = await c.put(
                f"{API_PREFIX}/me/settings", headers=h, json={"roleplay_mode": "off"}
            )
            assert legacy_off.json()["roleplay_mode"] == "guard"
            legacy_on = await c.put(
                f"{API_PREFIX}/me/settings", headers=h, json={"roleplay_mode": "on"}
            )
            assert legacy_on.json()["roleplay_mode"] == "unguarded"

            bad = await c.put(
                f"{API_PREFIX}/me/settings",
                headers=h,
                json={"roleplay_mode": "maybe"},
            )
            assert 400 <= bad.status_code < 500, bad.text
            assert bad.json()["error_code"] == "APP_INVALID_INPUT"

            # 非法值没有被静默写进库里
            again = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert again.json()["roleplay_mode"] == "unguarded"

    asyncio.run(_run())


# ── 3. 编排器按分支走 ──────────────────────────────────────


def _orch(roleplay: object | None) -> Any:
    from orchestrator.optimized_orchestrator import OptimizedOrchestrator

    orch = object.__new__(OptimizedOrchestrator)
    cfg = None if roleplay is None else SimpleNamespace(roleplay=roleplay)
    orch.components = {"config": SimpleNamespace(config=cfg)}
    return orch


def test_orchestrator_respects_branch() -> None:
    guard_uid = 100
    unguard_uid = 101
    store.put_settings(guard_uid, {"roleplay_mode": "guard"})
    store.put_settings(unguard_uid, {"roleplay_mode": "unguarded"})

    orch_open = _orch(SimpleNamespace(mode="unguarded", tavern_mode=False))
    assert orch_open._roleplay_mode(guard_uid) == "guard"
    assert orch_open._roleplay_mode(unguard_uid) == "unguarded"

    # 全局守护是服务端底线，不被用户放宽。
    orch_guard = _orch(SimpleNamespace(mode="guard", tavern_mode=True))
    assert orch_guard._roleplay_mode(guard_uid) == "guard"
    assert orch_guard._roleplay_mode(unguard_uid) == "guard"

    # 无参调用落回配置 / 默认完整真人沉浸。
    assert orch_open._roleplay_mode() == "unguarded"
    assert _orch(None)._roleplay_mode() == "unguarded"


# ── 4. 群聊 prompt：按分支拼规则块 ──────────────────────────


def _build_prompt(user_id: int) -> str:
    trigger = GroupEvent(
        id=new_event_id(),
        room_id="g1",
        ts=now_ts(),
        sender_id="user:1",
        text="晚上吃什么",
    )
    system_prompt, _ = compose.build_prompt(
        user_id=user_id,
        room_id="g1",
        participant=Participant(character_id="alan", private_scope="character:1:alan", relations={}),
        members=["alan"],
        name_map={"alan": "阿岚"},
        cards={},
        events=[trigger],
        trigger=trigger,
        consideration=Consideration(
            character_id="alan", impulse=1.0, parts={}, decided="speak", reason="t"
        ),
    )
    return system_prompt


def test_compose_guard_branch_has_boundary() -> None:
    guard_uid = 200
    store.put_settings(guard_uid, {"roleplay_mode": "guard"})
    system_prompt = _build_prompt(guard_uid)
    assert "守住边界" in system_prompt
    assert "真人沉浸模式" not in system_prompt


def test_compose_unguarded_branch_has_open_rule() -> None:
    unguard_uid = 201
    store.put_settings(unguard_uid, {"roleplay_mode": "unguarded"})
    system_prompt = _build_prompt(unguard_uid)
    assert "真人沉浸模式" in system_prompt


# ── 5. 静态守卫：注入按分支拼接 ─────────────────────────────


def test_orchestrator_source_static_guard() -> None:
    src = (ROOT / "orchestrator" / "optimized_orchestrator.py").read_text(encoding="utf-8")
    assert "from utils.tavern_mode import roleplay_rule" in src
    assert "self._roleplay_mode(user_id)" in src
