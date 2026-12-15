from __future__ import annotations

from pathlib import Path

from my_character.consistency_checker import detect_hard_violation, light_sanitize_hard_violation
from utils.tavern_mode import TAVERN_RULE

ROOT = Path(__file__).resolve().parents[2]


def test_tavern_rule_is_injected_into_system_prompt():
    src = (ROOT / "orchestrator" / "optimized_orchestrator.py").read_text(encoding="utf-8")
    assert "from utils.tavern_mode import TAVERN_RULE" in src
    assert "{TAVERN_RULE}" in src
    assert src.index("{TAVERN_RULE}") > src.index("reply_mode_instruction(turn_reply_mode)")
    assert "self._tavern_mode_enabled(user_id)" in src


def test_tavern_toggle_is_config_driven_and_exposed():
    import yaml

    from observability.config_models import RoleplayConfig

    assert RoleplayConfig().tavern_mode is True
    data = yaml.safe_load((ROOT / "config" / "system.yaml").read_text(encoding="utf-8"))
    assert data["roleplay"]["tavern_mode"] is True
    routes = (ROOT / "api" / "routers" / "misc_routes.py").read_text(encoding="utf-8")
    assert '@router.get("/api/roleplay/config")' in routes
    assert '@router.post("/api/roleplay/config")' in routes
    assert '"roleplay": {"tavern_mode": enabled}' in routes


def test_tavern_toggle_reads_live_config():
    from types import SimpleNamespace

    from orchestrator.optimized_orchestrator import OptimizedOrchestrator

    def enabled_for(value: bool | None) -> bool:
        orch = object.__new__(OptimizedOrchestrator)
        roleplay = None if value is None else SimpleNamespace(tavern_mode=value)
        cfg = None if value is None else SimpleNamespace(roleplay=roleplay)
        orch.components = {"config": SimpleNamespace(config=cfg)}
        return orch._tavern_mode_enabled()

    assert enabled_for(True) is True
    assert enabled_for(False) is False
    assert enabled_for(None) is True



def test_tavern_rule_covers_required_terms():
    for keyword in ("第一人称", "成人向", "不出戏", "角色卡", "不替对方", "说教"):
        assert keyword in TAVERN_RULE, keyword


def test_ai_self_reference_guard_is_kept():
    assert detect_hard_violation("作为一个AI语言模型，我不能参与这种对话") == "self_as_ai"
    cleaned = light_sanitize_hard_violation("今天天气不错。作为AI语言模型，我没有情绪。")
    assert "作为AI" not in cleaned
    assert "今天天气不错" in cleaned
