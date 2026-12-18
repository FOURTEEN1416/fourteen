from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
def test_runtime_provider_chain_has_no_legacy_nex_provider():
    data = json.loads((ROOT / "config" / "llm_providers.json").read_text(encoding="utf-8"))
    assert "nex" not in data["fallback_chain"]
    assert "nex" not in data["providers"]
    system = yaml.safe_load((ROOT / "config" / "system.yaml").read_text(encoding="utf-8"))
    assert "nex" not in system["llm"]["fallback_chain"]
