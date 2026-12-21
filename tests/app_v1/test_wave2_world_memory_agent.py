"""工作流 C 第二波落地回归（W1/W2/W3/M1/A1/P0-7/S1-S2）。

纪律：tmp SQLite / 替身工具，不联网、不连真实 LLM、不写生产 data/。
覆盖：
- W1 单聊世界账本状态段 helper（异常/缺角色降级空串）；
- W2 用户消息落世界账本（apply_user_message 写事件，turn_id 透传）；
- W3 后台批量结算 settle_all_active（逐对幂等、单对失败不拖垮整批）；
- M1 事实按 character_id 隔离检索，legacy 空角色行兼容可见；
- A1 模块引擎 runtime 标注（native=server，quickjs/hybrid/html=client）；
- P0-7 成就接口：未传角色且激活不可见 → 空态；显式非法角色仍抛 ERR_CHARACTER；
- S1/S2 search 工具：闸门默认不拦、调度器执行成功、call_id 保留。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

NOW = 1797150360


# ── W1 单聊世界状态段 ──────────────────────────────────────────────


def test_world_state_block_reads_ledger() -> None:
    from orchestrator import world_context
    from world import service

    uid, cid = 201, "shisi"
    service.apply_user_message(uid, cid, "我今天改稿到很晚", turn_id="w1-1")
    block = world_context.world_state_block(uid, cid)
    assert block
    # 与 `# 世界与时间`（日期季节）区分：状态段应来自账本投影。
    assert "改稿" in block or "状态" in block


def test_world_state_block_degrades_empty() -> None:
    from orchestrator import world_context

    assert world_context.world_state_block(None, "shisi") == ""
    assert world_context.world_state_block(202, "") == ""
    # 角色不存在时投影给默认状态段（不抛错），不强制为空。


# ── W2 用户消息落账本 ──────────────────────────────────────────────


def test_apply_user_message_writes_event_with_character() -> None:
    from world import ledger, service

    uid, cid = 204, "shisi"
    event = service.apply_user_message(uid, cid, "今晚早点睡", turn_id="w2-1")
    assert event.user_id == uid
    assert event.character_id == cid
    assert "早点睡" in event.effect

    rows = ledger.recent_events(uid, cid)
    assert any(r.id == event.id for r in rows)


def test_apply_user_message_turn_id_passthrough() -> None:
    """同 turn_id 二次调用命中 replay：返回既有事件，不重复落账（幂等）。"""
    from world import service

    uid, cid = 205, "shisi"
    first = service.apply_user_message(uid, cid, "再来一句", turn_id="w2-dup")
    second = service.apply_user_message(uid, cid, "再来一句", turn_id="w2-dup")
    assert first.id == second.id
    assert second.character_id == cid


# ── W3 后台批量结算 ──────────────────────────────────────────────


def test_settle_all_active_is_idempotent() -> None:
    from world import service

    service.apply_user_message(206, "shisi", "离线前留言", ts=NOW - 86400)
    service.apply_user_message(207, "alan", "另一角色留言", ts=NOW - 86400)

    first = service.settle_all_active(now=NOW)
    assert first["pairs"] == 2
    assert first["generated"] >= 1
    assert first["errors"] == []

    second = service.settle_all_active(now=NOW)
    assert second["pairs"] == 2
    assert second["generated"] == 0  # 幂等：重复结算不产生新事件


def test_settle_all_active_isolates_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from world import service

    service.apply_user_message(208, "shisi", "留言", ts=NOW - 86400)

    def _boom(uid: int, cid: str, now: int | None = None) -> list:
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "settle", _boom)
    report = service.settle_all_active(now=NOW)
    assert report["pairs"] == 1
    assert len(report["errors"]) == 1


# ── M1 事实按角色隔离 ──────────────────────────────────────────────


def test_facts_isolated_by_character(tmp_path: Path) -> None:
    from shisi.memory.legacy.structured_memory import StructuredMemory

    sm = StructuredMemory(str(tmp_path / "facts.sqlite3"))
    uk = "session-m1"
    sm.add_fact("她喜欢猫", user_key=uk, character_id="A", source="test")
    sm.add_fact("她喜欢狗", user_key=uk, character_id="B", source="test")

    a_facts = [f["fact"] for f in sm.get_facts(user_key=uk, character_id="A")]
    b_facts = [f["fact"] for f in sm.get_facts(user_key=uk, character_id="B")]
    assert any("猫" in f for f in a_facts)
    assert not any("狗" in f for f in a_facts)
    assert any("狗" in f for f in b_facts)
    assert not any("猫" in f for f in b_facts)

    # 检索命中也按角色过滤。
    a_search = sm.search_facts("猫", user_key=uk, character_id="A")
    assert a_search and any("猫" in f["fact"] for f in a_search)
    b_search = sm.search_facts("猫", user_key=uk, character_id="B")
    assert b_search == []


def test_facts_legacy_empty_character_still_visible(tmp_path: Path) -> None:
    """存量兼容：character_id 为空的旧事实不被新过滤误伤。"""
    from shisi.memory.legacy.structured_memory import StructuredMemory

    sm = StructuredMemory(str(tmp_path / "facts_legacy.sqlite3"))
    uk = "session-legacy"
    receipt = sm.add_fact_receipt("旧事实", user_key=uk, character_id="")
    assert receipt["fact_id"] > 0

    facts = sm.get_facts(user_key=uk, character_id="A")
    assert any("旧事实" in f["fact"] for f in facts)


# ── A1 模块引擎 runtime 标注 ──────────────────────────────────────


@pytest.mark.parametrize(
    "engine,expected_runtime,server_exec",
    [("native", "server", True), ("quickjs", "client", False),
     ("hybrid", "client", False), ("html", "client", False)],
)
def test_module_runtime_label(engine: str, expected_runtime: str, server_exec: bool) -> None:
    from agent_modules.manifest import ModuleManifest

    mod = ModuleManifest(
        id="demo_mod", name="Demo", description="d", engine=engine,
        type="TOOL", execute="client",
    )
    d = mod.public_dict()
    assert d["runtime"] == expected_runtime
    assert d["server_executable"] is server_exec
    assert d["engine"] == engine
    # 旧字段保持向后兼容。
    assert d["execute"] == "client"


# ── P0-7 成就接口空态回退 ──────────────────────────────────────────


async def test_achievements_empty_when_active_invisible(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.app_v1 import deps
    from api.app_v1.routes_insight_v18 import achievements

    monkeypatch.setattr(deps, "active_character_id", lambda: "default")
    monkeypatch.setattr(deps, "visible_character_ids", lambda user: ["shisi"])

    user = SimpleNamespace(id=999)
    payload = await achievements(cid="", user=user, db=None)
    assert payload["items"] == []
    assert payload["character_id"] == ""


async def test_achievements_explicit_illegal_still_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from api.app_v1 import deps
    from api.app_v1.contracts import ERR_CHARACTER, AppError
    from api.app_v1.routes_insight_v18 import achievements

    monkeypatch.setattr(deps, "active_character_id", lambda: "shisi")
    monkeypatch.setattr(deps, "visible_character_ids", lambda user: ["shisi"])

    user = SimpleNamespace(id=999)
    with pytest.raises(AppError) as exc:
        await achievements(cid="ghost_card", user=user, db=None)
    assert exc.value.code == ERR_CHARACTER


# ── S1/S2 search 工具闸门与调度 ────────────────────────────────────


def test_search_tool_gate_allows_by_default() -> None:
    from orchestrator import tool_gate

    # 会话归属无法识别 / 插件未关闭 → 不拦。
    assert tool_gate.is_tool_allowed("", "search") is True
    assert tool_gate.is_tool_allowed("12345:app:abc123", "search") is True


def test_search_tool_dispatch_success(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.base_tool import ToolDispatcher, ToolRegistry, ToolResult
    from tools.builtin.search_tool import SearchTool

    registry = ToolRegistry()
    tool = SearchTool()
    registry.register(tool)

    def _fake_execute(query: str = "", **kwargs: Any) -> ToolResult:
        return ToolResult(True, data={"query": query, "results": [{"title": "x", "url": "https://example.com"}]})

    monkeypatch.setattr(tool, "execute", _fake_execute)
    dispatcher = ToolDispatcher(registry)
    result = dispatcher.dispatch("search", {"query": "今天天气"}, caller_id="test")
    rd = result.to_dict()
    assert rd["success"] is True
    assert rd["data"]["query"] == "今天天气"
