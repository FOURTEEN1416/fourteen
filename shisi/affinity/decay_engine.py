from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..config import get_config


class DecayEngine:
    def __init__(
        self,
        decay_rate: float | None = None,
        grace_period_days: int | None = None,
    ):
        self._decay_rate = decay_rate if decay_rate is not None else get_config("affinity", "decay_rate", 0.5)
        self._grace_period = grace_period_days if grace_period_days is not None else get_config("affinity", "grace_period_days", 3)
    @property
    def grace_period_days(self) -> float:
        return float(self._grace_period)
    def grace_start(self, last_interaction: datetime) -> datetime:
        return last_interaction + timedelta(days=float(self._grace_period))
    def decay_for_interval(
        self,
        current_affinity: float,
        start: datetime,
        now: datetime,
    ) -> float:
        days = (now - start).total_seconds() / 86400
        if days <= 0:
            return 0.0
        return min(self._decay_rate * days, max(0.0, current_affinity))
    def calculate_decay(
        self,
        current_affinity: float,
        last_interaction: datetime,
        now: datetime | None = None,
    ) -> float:
        now = now or datetime.now(tz=timezone.utc)
        return self.decay_for_interval(current_affinity, self.grace_start(last_interaction), now)
