"""二次扫码连接 429 回归（2026-12-10 生产截图驱动）。

生产 owner=30 在 12-07 进入 ``needs_reauth`` 终态后，用户点「重新扫码」始终
收到「用户 30 通道已满（一人最多 1 条）」：``start_login`` 先 ``_pick_slot``
再回收终态对象，终态对象一直占着唯一槽位。本文件钉死「先回收再分配」。
"""

from __future__ import annotations

from wechat_direct.connector_registry import ConnectorRegistry


class _TerminalConnector:
    _terminal_state = True
    _stop = False
    slot = 0

    def run(self) -> None:  # pragma: no cover - 线程里立即返回
        return None


class _FreshConnector:
    _terminal_state = False
    _stop = False
    slot = 0
    allow_interactive_login = False

    def run(self) -> None:  # pragma: no cover
        return None


def test_start_login_retires_terminal_before_picking_slot(monkeypatch):
    reg = ConnectorRegistry()
    terminal = _TerminalConnector()
    reg._connectors[(30, 0)] = terminal  # noqa: SLF001 - 直接构造生产现场

    made: list[tuple[int, int | None]] = []
    fresh = _FreshConnector()

    def fake_ensure(user_id: int, slot: int | None = None, user_manager=None):
        made.append((user_id, slot))
        return fresh

    monkeypatch.setattr(reg, "ensure", fake_ensure)
    out = reg.start_login(30)

    assert out["status"] == "connecting"
    assert out["slot"] == 0
    assert reg.get(30, 0) is None, "终态对象必须已摘除，不能继续占槽"
    assert made == [(30, 0)], "回收后必须能正常分配到 0 号槽"


def test_start_login_still_works_without_terminal(monkeypatch):
    reg = ConnectorRegistry()
    fresh = _FreshConnector()
    monkeypatch.setattr(
        reg, "ensure", lambda user_id, slot=None, user_manager=None: fresh
    )
    out = reg.start_login(31)
    assert out["status"] == "connecting"
    assert out["slot"] == 0


def test_explicit_slot_still_retires_terminal(monkeypatch):
    reg = ConnectorRegistry()
    reg._connectors[(32, 0)] = _TerminalConnector()  # noqa: SLF001
    fresh = _FreshConnector()
    monkeypatch.setattr(
        reg, "ensure", lambda user_id, slot=None, user_manager=None: fresh
    )
    reg.start_login(32, slot=0)
    assert reg.get(32, 0) is None
