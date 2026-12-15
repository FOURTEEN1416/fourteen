"""用户级「酒馆 / 成人向」开关：真生效的回归测试。

口径：不是「有字段 / 有入口 / 有占位」就算通，必须证明——
  1. GET /me/settings 默认带 roleplay_mode="on"；
  2. PUT off 后回读 off；PUT 非法值被 4xx 拦下，不静默吞掉；
  3. 编排器 `_tavern_mode_enabled(user_id)` 按用户开关走，未设用户保持 on；
  4. 群聊 compose.build_prompt 在 off 时不带 TAVERN_RULE，on 时带；
  5. 静态守卫：注入仍被开关 gate 住，带参调用与导入都还在。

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


# ── 1. 默认值 ──────────────────────────────────────────────


def test_settings_default_roleplay_on() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _auth_header(c, f"rp_{tag}")
            res = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["roleplay_mode"] == "on"

    asyncio.run(_run())


# ── 2. 切换 off + 非法值拦截 ───────────────────────────────


def test_settings_toggle_off_and_reject_invalid() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _auth_header(c, f"rp_{tag}")

            off = await c.put(
                f"{API_PREFIX}/me/settings",
                headers=h,
                json={"roleplay_mode": "off"},
            )
            assert off.status_code == 200, off.text
            assert off.json()["roleplay_mode"] == "off"

            back = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert back.status_code == 200, back.text
            assert back.json()["roleplay_mode"] == "off"

            bad = await c.put(
                f"{API_PREFIX}/me/settings",
                headers=h,
                json={"roleplay_mode": "maybe"},
            )
            assert 400 <= bad.status_code < 500, bad.text
            assert bad.json()["error_code"] == "APP_INVALID_INPUT"

            # 非法值没有被静默写进库里
            again = await c.get(f"{API_PREFIX}/me/settings", headers=h)
            assert again.json()["roleplay_mode"] == "off"

    asyncio.run(_run())


# ── 3. 编排器按用户开关走 ──────────────────────────────────


def _orch(global_enabled: bool | None) -> Any:
    from orchestrator.optimized_orchestrator import OptimizedOrchestrator

    orch = object.__new__(OptimizedOrchestrator)
    roleplay = None if global_enabled is None else SimpleNamespace(tavern_mode=global_enabled)
    cfg = None if global_enabled is None else SimpleNamespace(roleplay=roleplay)
    orch.components = {"config": SimpleNamespace(config=cfg)}
    return orch


def test_orchestrator_respects_user_switch() -> None:
    off_uid = 100
    on_uid = 101
    store.put_settings(off_uid, {"roleplay_mode": "off"})

    orch_on = _orch(True)
    assert orch_on._tavern_mode_enabled(off_uid) is False
    assert orch_on._tavern_mode_enabled(on_uid) is True

    # 全局关掉时，任何用户都不再注入
    orch_off = _orch(False)
    assert orch_off._tavern_mode_enabled(off_uid) is False
    assert orch_off._tavern_mode_enabled(on_uid) is False

    # 无参调用保留旧行为（全局口径）
    assert orch_on._tavern_mode_enabled() is True
    assert orch_off._tavern_mode_enabled() is False


# ── 4. 群聊 prompt：off 不带规则，on 带规则 ─────────────────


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


def test_compose_excludes_tavern_when_off() -> None:
    off_uid = 200
    store.put_settings(off_uid, {"roleplay_mode": "off"})
    system_prompt = _build_prompt(off_uid)
    assert "成人向" not in system_prompt
    assert "酒馆模式" not in system_prompt


def test_compose_includes_tavern_when_on() -> None:
    on_uid = 201
    system_prompt = _build_prompt(on_uid)
    assert "成人向" in system_prompt
    assert "酒馆模式" in system_prompt


# ── 5. 静态守卫：注入必须被开关 gate 住 ────────────────────


def test_orchestrator_source_static_guard() -> None:
    src = (ROOT / "orchestrator" / "optimized_orchestrator.py").read_text(encoding="utf-8")
    assert "from utils.tavern_mode import TAVERN_RULE" in src
    assert "self._tavern_mode_enabled(user_id)" in src
    # 规则注入仍处在开关分支内，而不是无条件拼接
    assert src.index("self._tavern_mode_enabled(user_id)") < src.index("TAVERN_RULE")
