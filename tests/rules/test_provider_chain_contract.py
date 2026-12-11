"""供应商链必须跳过欠费/低成功率的 nex。"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_provider_chain_excludes_nex():
    data = json.loads((ROOT / "config" / "llm_providers.json").read_text(encoding="utf-8"))

    assert "nex" not in data["fallback_chain"]
    assert data["providers"]["nex"]["enabled"] is False

    system = yaml.safe_load((ROOT / "config" / "system.yaml").read_text(encoding="utf-8"))
    assert "nex" not in system["llm"]["fallback_chain"]
