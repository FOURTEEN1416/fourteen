"""W7/W8/W9 配置校验：学术 sidecar 插件、技能包、角色包与默认配置。

离线纯配置测试，不起服务、不触网。覆盖：
- 插件清单 schema / kind / 权限闭集；
- 学术 sidecar 8 工具暴露；
- 技能包 frontmatter 与 manifest 计数；
- persona_pack 引用的角色卡与插件存在；
- 默认三角色（学术导师 / 学习提醒 / 通用搭子）系统卡在位；
- system.yaml：roleplay 仍 unguarded、守护开关默认关，integration / runtime 默认值。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from agent_modules.manifest import KNOWN_PERMISSIONS
from utils.project_paths import project_path

PLUGIN_DIR = project_path("config", "plugins")
SKILL_DIR = project_path("config", "skills", "academic")
PERSONA_DIR = project_path("config", "personas")
CHARACTER_DIR = project_path("config", "characters")

VALID_KINDS = {"app_link", "tool", "mcp", "skill", "persona_pack", "runtime"}
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,31}$")

# 图程相关暂缓：新配置不得预置这些能力 / 角色名。
FORBIDDEN_TERMS = ["dscript", "dscript_os", "制图导师", "工程制图", "绘图导师"]

KNOWN_PLUGIN_IDS = {
    "call", "note", "open_app", "reminder", "share",
    "academic_mcp", "xuexitong_mcp", "bohrium_mcp", "arxiv_skill",
}

# 本任务负责的插件清单；dsh_engine 等其他窗口产物不在本测试校验范围。
MY_PLUGIN_IDS = {"academic_mcp", "xuexitong_mcp", "bohrium_mcp", "arxiv_skill"}


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _plugin_files() -> list[Path]:
    return sorted(
        p for p in PLUGIN_DIR.glob("*.json")
        if not p.name.startswith(".") and _load_json(p).get("id") in MY_PLUGIN_IDS
    )


# ── 插件清单 schema / kind / 权限 ──────────────────────────


def test_plugin_files_present() -> None:
    ids = {_load_json(p)["id"] for p in _plugin_files()}
    assert ids == {
        "academic_mcp", "xuexitong_mcp", "bohrium_mcp", "arxiv_skill",
    }


def test_plugin_schema_kind_and_permissions() -> None:
    for path in _plugin_files():
        cfg = _load_json(path)
        assert cfg["schema"] == "aiy.plugin/2", path
        assert ID_PATTERN.match(cfg["id"]), cfg["id"]
        assert cfg["kind"] in VALID_KINDS, cfg["kind"]
        unknown = [p for p in cfg.get("permissions", []) if p not in KNOWN_PERMISSIONS]
        assert not unknown, (path, unknown)


def test_academic_mcp_exposes_eight_tools() -> None:
    cfg = _load_json(PLUGIN_DIR / "academic_mcp.json")
    tools = cfg["expose"]["tools"]
    assert tools == [
        "academic_boot", "academic_probe", "academic_start", "academic_next",
        "academic_session_run", "academic_skill_read", "academic_audit", "academic_status",
    ]
    policy = cfg["config"]["tools_policy"]
    assert policy["default"] == "ask"
    assert set(policy["auto"]) == {
        "academic_status", "academic_probe", "academic_boot", "academic_skill_read",
    }


def test_mcp_credentials_not_in_tracked_config() -> None:
    for path in (PLUGIN_DIR / "xuexitong_mcp.json", PLUGIN_DIR / "bohrium_mcp.json"):
        cfg = _load_json(path)
        blob = json.dumps(cfg, ensure_ascii=False)
        assert "password" not in blob.lower() or "env" in blob
        cred = cfg["config"]["credentials"]
        assert cred["local_file"].endswith(".local.json")
        assert not any(cred.get("value") or [])


# ── 图程暂缓：禁止词扫描 ───────────────────────────────────


def test_no_forbidden_terms_in_new_configs() -> None:
    roots = [PLUGIN_DIR, SKILL_DIR, PERSONA_DIR, CHARACTER_DIR]
    scanned: list[Path] = []
    for root in roots:
        scanned.extend(root.rglob("*.json"))
        scanned.extend(root.rglob("*.md"))
    for path in scanned:
        text = path.read_text(encoding="utf-8").lower()
        for term in FORBIDDEN_TERMS:
            assert term.lower() not in text, (path, term)


# ── 技能包 ────────────────────────────────────────────────


def _parse_frontmatter(md: str) -> dict[str, str]:
    if not md.startswith("---"):
        return {}
    end = md.find("\n---", 3)
    if end == -1:
        return {}
    return yaml.safe_load(md[3:end]) or {}


def test_skill_pack_frontmatter() -> None:
    md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm = _parse_frontmatter(md)
    assert fm["name"] == "academic-workflow"
    assert str(fm["description"]).strip()


def test_skill_manifest_readable() -> None:
    manifest = _load_json(SKILL_DIR / "manifest.json")
    assert manifest["counts"]["skill_md_total"] == 284
    assert manifest["entry"] == "SKILL.md"
    assert len(manifest["tools"]) == 8


# ── 角色包与默认系统卡 ────────────────────────────────────


def _character_ids() -> set[str]:
    return {p.stem for p in CHARACTER_DIR.glob("*.json")}


def test_personas_reference_existing_cards_and_plugins() -> None:
    card_ids = _character_ids()
    for path in sorted(PERSONA_DIR.glob("*.json")):
        cfg = _load_json(path)
        assert cfg["schema"] == "aiy.plugin/2"
        assert cfg["kind"] == "persona_pack"
        cid = cfg["card"]["character_id"]
        assert cid in card_ids, (path, cid)
        for plugin in cfg["default_plugins"]:
            assert plugin in KNOWN_PLUGIN_IDS, (path, plugin)


def test_default_system_cards_present() -> None:
    expected = {
        "academic_mentor": "学术导师",
        "study_reminder": "学习提醒",
        "companion": "通用搭子",
    }
    for cid, label in expected.items():
        card = _load_json(CHARACTER_DIR / f"{cid}.json")
        assert card["user_id"] == "system"
        assert card["id"] == cid
        assert card["name"]
        assert card["relationship"]
        assert str(card["description"]).strip()
        assert label  # 占位引用，避免未使用告警


def test_persona_ids_match_system_cards() -> None:
    persona_ids = {_load_json(p)["id"] for p in PERSONA_DIR.glob("*.json")}
    assert persona_ids == {"academic_mentor", "study_reminder", "companion"}


# ── system.yaml 默认值 ────────────────────────────────────


def _system_config() -> dict:
    return yaml.safe_load(project_path("config", "system.yaml").read_text(encoding="utf-8"))


def test_roleplay_default_unchanged_unguarded() -> None:
    cfg = _system_config()
    roleplay = cfg["roleplay"]
    assert roleplay["mode"] == "unguarded"
    assert roleplay["tavern_mode"] is True


def test_integration_runtime_defaults() -> None:
    cfg = _system_config()
    integration = cfg["integration"]
    assert integration["ticket"]["ttl_seconds"] == 600
    assert integration["deep_link"]["scheme"] == "aiy_test"
    assert integration["webview_fallback"] is False

    runtime = cfg["runtime"]
    assert runtime["dsh"]["embedded"] is False
    assert runtime["dsh"]["cloud_fallback"]["enabled"] is False
    assert runtime["academic"]["sidecar_url"] == "http://127.0.0.1:8790/mcp"
    assert runtime["route"]["default"] == "native"


def test_guardian_default_off() -> None:
    """守护开关默认关：roleplay 不得默认 guard，也不得新增默认开启的守护段。"""
    cfg = _system_config()
    assert cfg["roleplay"]["mode"] != "guard"
    # 不预置图程 / DSH 云端备援默认开启。
    assert cfg["runtime"]["dsh"]["cloud_fallback"]["enabled"] is False
