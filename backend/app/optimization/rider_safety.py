from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass(frozen=True)
class RiderSafetyConfig:
    """Hard operational safety & fairness limits for riders."""

    enabled: bool = True
    max_shift_busy_ratio: float = 0.88
    continuous_work_limit_minutes: float = 55.0
    mandatory_break_minutes: float = 3.5
    urban_speed_cap_clear_kmph: float = 26.0
    urban_speed_cap_rain_kmph: float = 20.0
    fairness_max_lead_minutes: float = 40.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_shift_busy_ratio) or not 0 < self.max_shift_busy_ratio <= 1:
            raise ValueError("max_shift_busy_ratio must be in (0, 1]")
        if not math.isfinite(self.continuous_work_limit_minutes) or self.continuous_work_limit_minutes <= 0:
            raise ValueError("continuous_work_limit_minutes must be > 0")
        if not math.isfinite(self.mandatory_break_minutes) or self.mandatory_break_minutes < 0:
            raise ValueError("mandatory_break_minutes must be >= 0")


@dataclass
class RiderSafetyTracker:
    busy_since_break_minutes: float = 0.0
    breaks_taken: int = 0
    total_break_minutes: float = 0.0
    on_break: bool = False
    break_end_minutes: float | None = None


class RiderSafetyGuard:
    """Enforces workload caps, mandatory breaks, fair rotation, and urban speed caps."""

    def __init__(
        self,
        config: RiderSafetyConfig | None = None,
        *,
        shift_duration_minutes: float = 240.0,
    ) -> None:
        self.config = config or RiderSafetyConfig()
        self.shift_duration_minutes = max(1.0, float(shift_duration_minutes))
        self.max_shift_busy_minutes = (
            self.shift_duration_minutes * self.config.max_shift_busy_ratio
        )
        self._trackers: dict[str, RiderSafetyTracker] = {}

    def tracker_for(self, rider_id: str) -> RiderSafetyTracker:
        tracker = self._trackers.get(rider_id)
        if tracker is None:
            tracker = RiderSafetyTracker()
            self._trackers[rider_id] = tracker
        return tracker

    def effective_speed_kmph(
        self,
        configured_speed_kmph: float,
        weather_condition: str = "clear",
    ) -> float:
        cap = (
            self.config.urban_speed_cap_rain_kmph
            if weather_condition.lower() == "rain"
            else self.config.urban_speed_cap_clear_kmph
        )
        return min(float(configured_speed_kmph), cap)

    def filter_eligible_riders(
        self,
        riders: Sequence[Any],
        *,
        current_time_minutes: float,
    ) -> tuple[Any, ...]:
        if not self.config.enabled or not riders:
            return tuple(riders)

        non_break = [
            r
            for r in riders
            if not self.tracker_for(r.id).on_break
            and float(getattr(r, "cumulative_busy_minutes", 0.0)) < self.max_shift_busy_minutes
        ]
        if not non_break:
            # Fallback to any non-break rider so orders do not starve near end of shift
            non_break = [r for r in riders if not self.tracker_for(r.id).on_break]
        if not non_break:
            return ()

        min_busy = min(float(getattr(r, "cumulative_busy_minutes", 0.0)) for r in non_break)
        fair_pool = [
            r
            for r in non_break
            if float(getattr(r, "cumulative_busy_minutes", 0.0)) - min_busy
            <= self.config.fairness_max_lead_minutes
        ]
        return tuple(fair_pool) if fair_pool else tuple(non_break)

    def record_completed_trip(
        self,
        rider_id: str,
        trip_busy_minutes: float,
        current_time_minutes: float,
    ) -> float:
        """Record completed delivery work and return mandatory break minutes if due."""
        if not self.config.enabled:
            return 0.0
        tracker = self.tracker_for(rider_id)
        tracker.busy_since_break_minutes += max(0.0, float(trip_busy_minutes))
        if (
            self.config.mandatory_break_minutes > 0
            and tracker.busy_since_break_minutes >= self.config.continuous_work_limit_minutes
        ):
            tracker.busy_since_break_minutes = 0.0
            tracker.breaks_taken += 1
            tracker.total_break_minutes += self.config.mandatory_break_minutes
            tracker.on_break = True
            tracker.break_end_minutes = current_time_minutes + self.config.mandatory_break_minutes
            return self.config.mandatory_break_minutes
        return 0.0

    def finish_break(self, rider_id: str) -> None:
        tracker = self.tracker_for(rider_id)
        tracker.on_break = False
        tracker.break_end_minutes = None

    def summary(self) -> dict[str, Any]:
        breaks_taken = sum(t.breaks_taken for t in self._trackers.values())
        total_break_minutes = sum(t.total_break_minutes for t in self._trackers.values())
        return {
            "enabled": self.config.enabled,
            "breaks_taken": breaks_taken,
            "total_break_minutes": round(total_break_minutes, 2),
            "max_shift_busy_minutes": round(self.max_shift_busy_minutes, 2),
            "continuous_work_limit_minutes": self.config.continuous_work_limit_minutes,
        }
