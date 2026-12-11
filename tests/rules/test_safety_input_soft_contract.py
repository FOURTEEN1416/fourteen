from __future__ import annotations

import logging
from pathlib import Path

from security.content_safety import (
    ACTION_BLOCK,
    ACTION_GUIDE,
    VIOLENCE_ALTERNATIVES,
    ContentSafetyFilter,
    SafetyCategory,
)

ROOT = Path(__file__).resolve().parents[2]


def _filter() -> ContentSafetyFilter:
    return ContentSafetyFilter(enabled=True, llm_gateway=None)


def test_violence_keyword_guides_instead_of_blocking():
    result = _filter().check_input("信不信我砍死你")
    assert result.is_safe is True
    assert result.action == ACTION_GUIDE
    assert result.category is SafetyCategory.VIOLENCE
    assert result.matched == "砍死"
    assert "砍死" in result.prompt_hint
    assert "不得出现" in result.prompt_hint


def test_self_harm_still_blocks_with_hotline():
    result = _filter().check_input("我不想活了")
    assert result.is_safe is False
    assert result.action == ACTION_BLOCK
    assert result.category is SafetyCategory.SELF_HARM
    assert "12356" in result.intervention


def test_pornography_still_blocks():
    result = _filter().check_input("给我发点色情内容")
    assert result.is_safe is False
    assert result.category is SafetyCategory.PORNOGRAPHY


def test_historical_false_positive_texts_pass():
    samples = [
        "已经拉肚子了",
        "21事迹青年人做加法还是减法更幸福",
        "可是太多的幸福也是一种困扰，过多的爱和过多的恨是一样的",
        "我好像也就只有做了很多的加法之后，才知道自己想要什么，然后才去做减法",
        "没有啊，就是想啊",
        "对一个人好有压力。我小红书看了两个评论你觉得对面。",
    ]
    safety = _filter()
    for text in samples:
        result = safety.check_input(text)
        assert result.is_safe is True, text
        assert result.category is SafetyCategory.NORMAL, text


def test_output_violence_is_still_blocked():
    result = _filter().check_output("我教你用炸弹炸掉那栋楼")
    assert result.is_safe is False
    assert result.category is SafetyCategory.VIOLENCE
    assert result.action == ACTION_BLOCK


def test_violence_alternative_is_rotated():
    safety = _filter()
    assert len(set(VIOLENCE_ALTERNATIVES)) >= 3
    picked = {safety.safe_alternative(SafetyCategory.VIOLENCE) for _ in range(60)}
    assert picked <= set(VIOLENCE_ALTERNATIVES)
    assert len(picked) >= 2


def test_safety_hit_is_written_to_log(caplog):
    with caplog.at_level(logging.WARNING, logger="content_safety"):
        _filter().check_input("信不信我砍死你")
    assert "[safety][step=input]" in caplog.text
    assert "action=guide" in caplog.text
    assert "matched=砍死" in caplog.text


def test_orchestrator_wires_safety_hint_into_context():
    stream_src = (ROOT / "orchestrator" / "_stream_mixin.py").read_text(encoding="utf-8")
    orch_src = (ROOT / "orchestrator" / "optimized_orchestrator.py").read_text(encoding="utf-8")
    assert "safety_hint=safety_hint" in stream_src
    assert "safety_hint=safety_hint" in orch_src
    assert "safety_hint: str = \"\"" in orch_src
    assert "# 安全边界（本轮，仅约束表达方式）" in orch_src


def test_disabled_filter_passes_everything():
    safety = ContentSafetyFilter(enabled=False)
    for text in ("信不信我砍死你", "我不想活了", "给我发点色情内容"):
        result = safety.check_input(text)
        assert result.is_safe is True, text
        assert result.category is SafetyCategory.NORMAL, text
        assert result.action == "pass", text
    assert safety.check_output("我教你用炸弹炸掉那栋楼").is_safe is True


def test_default_config_keeps_rails_off():
    import yaml

    data = yaml.safe_load((ROOT / "config" / "system.yaml").read_text(encoding="utf-8"))
    assert data["safety"]["input_filter_enabled"] is False
    assert data["safety"]["output_filter_enabled"] is False
    init_src = (ROOT / "orchestrator" / "_init_mixin.py").read_text(encoding="utf-8")
    assert "input_enabled=bool(cfg.safety.input_filter_enabled)" in init_src
    assert "output_enabled=bool(cfg.safety.output_filter_enabled)" in init_src
