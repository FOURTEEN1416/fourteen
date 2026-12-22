"""市场联邦源适配器注册表。

每个适配器模块暴露：
- ``SOURCE_ID: str``：源标识（写入市场条目 ``source`` 与 ``sources[].id``）；
- ``fetch(source_url: str | None) -> list[dict]``：拉取并归一为市场条目；
  远端不可达 / 解析失败时返回 ``[]``，不得抛 500。

归一后的条目形状由 ``services/market.py`` 统一兜底校验。
"""

from __future__ import annotations

from typing import Any

# 源标识 → 模块名（延迟导入，避免循环依赖）。
REGISTRY: dict[str, str] = {
    "official": "services.market_adapters.official",
    "dsh": "services.market_adapters.dsh_index",
    "operit_mira": "services.market_adapters.operit_mira",
    "agentskills": "services.market_adapters.agentskills",
    "mcp": "services.market_adapters.mcp",
}


def get_adapter(source_id: str) -> Any:
    """按源标识取适配器模块；未登记抛 KeyError。"""
    import importlib

    module_name = REGISTRY[source_id]
    return importlib.import_module(module_name)


def known_sources() -> list[str]:
    return list(REGISTRY)
