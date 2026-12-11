from __future__ import annotations

from shisi.core.models import AffinityLevel

POINTS_MAX: float = float(AffinityLevel.BOND.threshold)
SHISI_MIN: float = 0.0
SHISI_MAX: float = 100.0
UNLOCK_THRESHOLDS_SHISI: tuple[int, ...] = (25, 50, 75, 90)
_LEVEL_MIN_POINTS: tuple[int, ...] = tuple(
    lv.threshold for lv in AffinityLevel
)
def clamp_points(points: float) -> float:
    return max(0.0, min(POINTS_MAX, float(points)))
def points_to_level(points: float) -> int:
    p = clamp_points(points)
    level = 0
    for i, th in enumerate(_LEVEL_MIN_POINTS):
        if p >= th:
            level = i
    return level
def level_to_min_points(level: int) -> float:
    lv = max(0, min(8, int(level)))
    return float(_LEVEL_MIN_POINTS[lv])
def points_to_shisi(points: float,
                    shisi_min: float = SHISI_MIN,
                    shisi_max: float = SHISI_MAX) -> float:
    if POINTS_MAX <= 0 or shisi_max <= shisi_min:
        return shisi_min
    ratio = clamp_points(points) / POINTS_MAX
    return max(shisi_min, min(shisi_max, shisi_min + ratio * (shisi_max - shisi_min)))
def shisi_to_points(shisi: float,
                    shisi_min: float = SHISI_MIN,
                    shisi_max: float = SHISI_MAX) -> float:
    if shisi_max <= shisi_min:
        return 0.0
    clamped = max(shisi_min, min(shisi_max, float(shisi)))
    ratio = (clamped - shisi_min) / (shisi_max - shisi_min)
    return ratio * POINTS_MAX
def unlock_threshold_to_points(threshold: int | float,
                               shisi_min: float = SHISI_MIN,
                               shisi_max: float = SHISI_MAX) -> float:
    return shisi_to_points(threshold, shisi_min, shisi_max)
def normalize_from_dict(payload: dict) -> dict:
    points = float(payload.get("affection_points", payload.get("points", 0.0)) or 0.0)
    points = clamp_points(points)
    level = int(payload.get("affinity_level", payload.get("affinity", points_to_level(points))) or 0)
    level = points_to_level(points)
    return {
        "affection_points": points,
        "affinity_level": level,
        "shisi_affinity": points_to_shisi(points),
        "level_name": AffinityLevel.get_name(level) if hasattr(AffinityLevel, "get_name") else AffinityLevel(level).display_name,
    }
