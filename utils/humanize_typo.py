from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

Rng = Callable[[], float]
def _is_han(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"
def apply_typo_once(text: str, *, rng: Rng = random.random) -> str:
    chars = list(text or "")
    positions = [
        i for i in range(1, len(chars))
        if _is_han(chars[i - 1]) and _is_han(chars[i]) and chars[i - 1] != chars[i]
    ]
    if not positions:
        return text
    idx = positions[int(rng() * len(positions)) % len(positions)]
    chars[idx - 1], chars[idx] = chars[idx], chars[idx - 1]
    return "".join(chars)
def maybe_apply_typo(text: str, cfg: Any, *, rng: Rng = random.random) -> str:
    try:
        rate = int(getattr(cfg, "typo_rate", 0) or 0)
    except (TypeError, ValueError):
        return text
    if rate <= 0:
        return text
    if len(str(text or "")) < 8:
        return text
    if rng() * 100.0 >= rate:
        return text
    return apply_typo_once(text, rng=rng)
