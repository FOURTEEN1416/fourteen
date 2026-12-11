from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

FAST_WINDOW_MS = 60_000
MIN_WINDOW_MS = 120_000
FULL_WINDOW_MS = 300_000
FAST_REPLY_MS = 1_000
NO_TYPING_CAP_MS = 5_000
Rng = Callable[[float, float], float]
def activity_base_ms(
    idle_ms: int | None,
    min_ms: int,
    max_ms: int,
    *,
    rng: Rng = random.uniform,
    fast_reply_ms: int = FAST_REPLY_MS,
) -> int | None:
    if idle_ms is None:
        return None
    lo, hi = (int(min_ms), int(max_ms))
    if lo > hi:
        lo, hi = hi, lo
    fast = min(int(fast_reply_ms), lo)
    idle = max(0, int(idle_ms))
    if idle <= FAST_WINDOW_MS:
        return fast
    if idle >= FULL_WINDOW_MS:
        return int(round(rng(lo, hi)))
    if idle <= MIN_WINDOW_MS:
        ratio = (idle - FAST_WINDOW_MS) / float(MIN_WINDOW_MS - FAST_WINDOW_MS)
        return int(round(fast + ratio * (lo - fast)))
    return lo
def compute_read_delay_ms(
    idle_ms: int | None,
    text: str,
    cfg: Any,
    *,
    typing_available: bool = True,
    rng: Rng = random.uniform,
) -> int:
    if not getattr(cfg, "read_delay_enabled", False):
        return 0
    lo = int(getattr(cfg, "read_delay_min_ms", 1000))
    hi = int(getattr(cfg, "read_delay_max_ms", 6000))
    if lo > hi:
        lo, hi = hi, lo
    base = activity_base_ms(idle_ms, lo, hi, rng=rng)
    if base is None:
        base = int(round(rng(lo, hi)))
    visible = len(str(text or "").strip())
    cps = int(getattr(cfg, "read_delay_chars_per_second", 0))
    reading = int(round(visible / cps * 1000)) if cps > 0 else 0
    total = base + reading
    cap = int(getattr(cfg, "read_delay_max_total_ms", 30000))
    if not typing_available:
        channel_cap = int(getattr(cfg, "read_delay_channel_cap_ms", NO_TYPING_CAP_MS))
        if channel_cap <= 0:
            channel_cap = NO_TYPING_CAP_MS
        cap = min(cap, channel_cap, NO_TYPING_CAP_MS)
    return max(0, min(total, cap))
