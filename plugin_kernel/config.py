"""Profile → Bundle → Patch 三层配置深合并，叶子节点记录来源。

优先级：``patch`` > ``bundle`` > ``profile``。字典递归合并；标量后者覆盖前者。
返回第二份「叶子来源表」，与合并配置同构，每个叶子标注来自哪一层。
"""

from __future__ import annotations

from typing import Any

Layer = str  # "profile" | "bundle" | "patch"


def _is_dict(value: Any) -> bool:
    return isinstance(value, dict)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if _is_dict(value) and _is_dict(out.get(key)):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _leaf_sources(config: dict[str, Any], layer: Layer) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in config.items():
        if _is_dict(value):
            out[key] = _leaf_sources(value, layer)
        else:
            out[key] = layer
    return out


def _merge_sources(base_src: dict[str, Any], ov_src: dict[str, Any], layer: Layer) -> dict[str, Any]:
    out = dict(base_src)
    for key, value in ov_src.items():
        if _is_dict(value) and _is_dict(out.get(key)):
            out[key] = _merge_sources(out[key], value, layer)
        else:
            out[key] = layer
    return out


def merge_layers(
    profile: dict[str, Any] | None = None,
    bundle: dict[str, Any] | None = None,
    patch: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 ``(合并后配置, 叶子来源表)``。任一传入层可为空。"""
    profile = dict(profile or {})
    bundle = dict(bundle or {})
    patch = dict(patch or {})
    config = deep_merge(profile, deep_merge(bundle, patch))
    base_sources = _merge_sources(
        _leaf_sources(profile, "profile"),
        _leaf_sources(bundle, "bundle"),
        "bundle",
    )
    sources = _merge_sources(base_sources, _leaf_sources(patch, "patch"), "patch")
    return config, sources
