from __future__ import annotations

import os

__all__ = ["is_production", "is_explicit_dev"]
_PROD_MARKERS = frozenset({"prod", "production"})
_DEV_MARKERS = frozenset({"dev", "development"})
_ENV_VARS = ("AI_GF_ENV", "APP_ENV", "ENV")
def is_production() -> bool:
    for var in _ENV_VARS:
        val = os.environ.get(var, "").strip().lower()
        if val in _PROD_MARKERS:
            return True
    return False
def is_explicit_dev() -> bool:
    if is_production():
        return False
    for var in _ENV_VARS:
        val = os.environ.get(var, "").strip().lower()
        if val in _DEV_MARKERS:
            return True
    return False
