from __future__ import annotations

from pathlib import Path

from my_character.consistency_checker import detect_hard_violation, light_sanitize_hard_violation
from utils.tavern_mode import GUARD_RULE, UNGUARDED_RULE, normalize_mode, roleplay_rule

ROOT = Path(__file__).resolve().parents[2]


def test_rule_branches_present_and_default_is_unguarded() -> None:
    assert normalize_mode(None) == "unguarded"
    assert normalize_mode("guard") == "guard"
    assert normalize_mode("unguarded") == "unguarded"
    # 旧字段迁移：on→unguarded，off→guard。
    assert normalize_mode("on") == "unguarded"
    assert normalize_mode("off") == "guard"
    assert roleplay_rule("guard") == GUARD_RULE
    assert roleplay_rule("unguarded") == UNGUARDED_RULE


def test_injection_uses_roleplay_rule_branch() -> None:
    src = (ROOT / "orchestrator" / "optimized_orchestrator.py").read_text(encoding="utf-8")
    assert "from utils.tavern_mode import roleplay_rule" in src
    assert "roleplay_rule(self._roleplay_mode(user_id))" in src
    assert "_roleplay_mode" in src


def test_toggle_is_config_driven_and_exposed() -> None:
    import yaml

    from observability.config_models import RoleplayConfig

    assert RoleplayConfig().mode == "unguarded"
    data = yaml.safe_load((ROOT / "config" / "system.yaml").read_text(encoding="utf-8"))
    assert data["roleplay"]["mode"] == "unguarded"
    routes = (ROOT / "api" / "routers" / "misc_routes.py").read_text(encoding="utf-8")
    assert '@router.get("/api/roleplay/config")' in routes
    assert '@router.post("/api/roleplay/config")' in routes
    assert '"mode": mode' in routes


def test_toggle_reads_live_config() -> None:
    from types import SimpleNamespace

    from orchestrator.optimized_orchestrator import OptimizedOrchestrator

    def mode_for(roleplay: object | None) -> str:
        orch = object.__new__(OptimizedOrchestrator)
        cfg = None if roleplay is None else SimpleNamespace(roleplay=roleplay)
        orch.components = {"config": SimpleNamespace(config=cfg)}
        return orch._roleplay_mode()

    # 旧 bool 字段兼容：tavern_mode True → unguarded，False → guard。
    assert mode_for(SimpleNamespace(mode=None, tavern_mode=True)) == "unguarded"
    assert mode_for(SimpleNamespace(mode=None, tavern_mode=False)) == "guard"
    assert mode_for(SimpleNamespace(mode="guard", tavern_mode=True)) == "guard"
    assert mode_for(SimpleNamespace(mode="unguarded", tavern_mode=False)) == "unguarded"
    assert mode_for(None) == "unguarded"


def test_rules_cover_required_terms() -> None:
    for keyword in ("第一人称", "角色卡", "不替对方"):
        assert keyword in UNGUARDED_RULE, keyword
    for keyword in ("第一人称", "守住边界", "温和拉回"):
        assert keyword in GUARD_RULE, keyword


def test_ai_self_reference_guard_is_kept() -> None:
    assert detect_hard_violation("作为一个AI语言模型，我不能参与这种对话") == "self_as_ai"
    cleaned = light_sanitize_hard_violation("今天天气不错。作为AI语言模型，我没有情绪。")
    assert "作为AI" not in cleaned
    assert "今天天气不错" in cleaned
