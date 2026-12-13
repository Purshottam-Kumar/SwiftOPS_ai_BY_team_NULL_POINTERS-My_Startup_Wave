from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from app.simulation.engine import DigitalTwin, RiderState


@dataclass(frozen=True)
class RiderDisruptionConfig:
    affected_fraction: float
    start_minutes: float
    duration_minutes: float

    def __post_init__(self) -> None:
        if (
            isinstance(self.affected_fraction, bool)
            or not math.isfinite(self.affected_fraction)
            or not 0 < self.affected_fraction <= 1
        ):
            raise ValueError("affected_fraction must be finite and in (0, 1]")
        if (
            isinstance(self.start_minutes, bool)
            or not math.isfinite(self.start_minutes)
            or self.start_minutes < 0
        ):
            raise ValueError("start_minutes must be finite and non-negative")
        if (
            isinstance(self.duration_minutes, bool)
            or not math.isfinite(self.duration_minutes)
            or self.duration_minutes <= 0
        ):
            raise ValueError("duration_minutes must be finite and greater than zero")


@dataclass(frozen=True)
class RiderDisruption:
    rider_id: str
    requested_start_minutes: float
    duration_minutes: float
    affected_fraction: float

    def __post_init__(self) -> None:
        if not self.rider_id:
            raise ValueError("rider_id must not be empty")
        RiderDisruptionConfig(
            affected_fraction=self.affected_fraction,
            start_minutes=self.requested_start_minutes,
            duration_minutes=self.duration_minutes,
        )

    @property
    def scheduled_end_minutes(self) -> float:
        return self.requested_start_minutes + self.duration_minutes

    def to_dict(self) -> dict[str, float | str]:
        return {
            "rider_id": self.rider_id,
            "requested_start_minutes": self.requested_start_minutes,
            "duration_minutes": self.duration_minutes,
            "scheduled_end_minutes": self.scheduled_end_minutes,
            "affected_fraction": self.affected_fraction,
        }


def select_disrupted_rider_ids(
    rider_ids: Sequence[str],
    seed: int,
    affected_fraction: float,
    *,
    preferred_rider_ids: Sequence[str] | None = None,
) -> tuple[str, ...]:
    affected_count = int(round(len(rider_ids) * affected_fraction))
    if preferred_rider_ids:
        preferred_set = set(preferred_rider_ids)
        primary_pool = [rid for rid in rider_ids if rid in preferred_set]
        fallback_pool = [rid for rid in rider_ids if rid not in preferred_set]
        ranked_primary = sorted(
            primary_pool,
            key=lambda rider_id: hashlib.sha256(
                f"{seed}:{rider_id}".encode("utf-8")
            ).digest(),
        )
        ranked_fallback = sorted(
            fallback_pool,
            key=lambda rider_id: hashlib.sha256(
                f"{seed}:{rider_id}".encode("utf-8")
            ).digest(),
        )
        selected_ids = set((ranked_primary + ranked_fallback)[:affected_count])
    else:
        ranked_ids = sorted(
            rider_ids,
            key=lambda rider_id: hashlib.sha256(
                f"{seed}:{rider_id}".encode("utf-8")
            ).digest(),
        )
        selected_ids = set(ranked_ids[:affected_count])
    return tuple(rider_id for rider_id in rider_ids if rider_id in selected_ids)


def create_rider_disruptions(
    riders: Sequence[RiderState],
    seed: int,
    config: RiderDisruptionConfig,
    *,
    target_store_id: str | None = None,
) -> tuple[RiderDisruption, ...]:
    rider_ids = tuple(rider.id for rider in riders)
    if len(set(rider_ids)) != len(rider_ids):
        raise ValueError("Rider IDs must be unique")
    preferred_ids = (
        tuple(rider.id for rider in riders if rider.home_store_id == target_store_id)
        if target_store_id is not None
        else None
    )
    selected_ids = select_disrupted_rider_ids(
        rider_ids,
        seed,
        config.affected_fraction,
        preferred_rider_ids=preferred_ids,
    )
    if not selected_ids:
        raise ValueError("Disruption configuration must affect at least one rider")
    return tuple(
        RiderDisruption(
            rider_id=rider_id,
            requested_start_minutes=config.start_minutes,
            duration_minutes=config.duration_minutes,
            affected_fraction=config.affected_fraction,
        )
        for rider_id in selected_ids
    )


class ManagedRiderPool(list["RiderState"]):
    def __init__(
        self,
        twin: DigitalTwin,
        riders: Sequence[RiderState],
        disruptions: Sequence[RiderDisruption],
    ) -> None:
        super().__init__(riders)
        self.twin = twin
        self.disruptions = {item.rider_id: item for item in disruptions}
        if len(self.disruptions) != len(disruptions):
            raise ValueError("Only one outage per rider is supported")
        riders_by_id = {rider.id: rider for rider in riders}
        if any(rider_id not in riders_by_id for rider_id in self.disruptions):
            raise ValueError("Every disruption must reference a simulation rider")
        self.unavailable_rider_ids: set[str] = set()
        self.return_pending_rider_ids: set[str] = set()
        self.transitions: list[dict[str, object]] = [
            {
                "time_minutes": 0.0,
                "event": "simulation_start",
                "available_rider_count": len(self),
            }
        ]
        for disruption in disruptions:
            if disruption.scheduled_end_minutes >= twin.config.duration_minutes:
                raise ValueError(
                    "Every disruption must end before the simulation cutoff"
                )
        for disruption in disruptions:
            rider = riders_by_id[disruption.rider_id]
            twin.env.process(self._apply_start(rider, disruption))
            twin.env.process(self._apply_end(rider, disruption))

    def result_metadata(self) -> dict[str, object]:
        disruptions = tuple(self.disruptions.values())
        affected_fraction = disruptions[0].affected_fraction if disruptions else 0
        return {
            "enabled": bool(disruptions),
            "affected_fleet_percentage": affected_fraction * 100,
            "resolved_rider_ids": [item.rider_id for item in disruptions],
            "schedule": [item.to_dict() for item in disruptions],
            "transitions": [dict(item) for item in self.transitions],
        }

    def append(self, rider: RiderState) -> None:
        if rider.id in self.unavailable_rider_ids:
            self._record_transition(
                rider,
                "delivery_completed_during_disruption",
                active_order_id=rider.active_order_id,
            )
            return
        if super().__contains__(rider):
            raise ValueError(f"Rider {rider.id} is already in the available pool")
        super().append(rider)
        if rider.id in self.return_pending_rider_ids:
            self.return_pending_rider_ids.remove(rider.id)
            self._record_transition(
                rider,
                "returned_after_active_delivery",
                active_order_id=rider.active_order_id,
            )

    def _apply_start(self, rider: RiderState, disruption: RiderDisruption):
        yield self.twin.env.timeout(disruption.requested_start_minutes)
        self.unavailable_rider_ids.add(rider.id)
        was_idle = super().__contains__(rider)
        if was_idle:
            super().remove(rider)
        self._record_transition(
            rider,
            (
                "became_unavailable"
                if was_idle
                else "disruption_started_while_busy"
            ),
            requested_start_minutes=disruption.requested_start_minutes,
            scheduled_end_minutes=disruption.scheduled_end_minutes,
            active_order_id=rider.active_order_id,
        )

    def _apply_end(self, rider: RiderState, disruption: RiderDisruption):
        yield self.twin.env.timeout(disruption.scheduled_end_minutes)
        if rider.id not in self.unavailable_rider_ids:
            raise RuntimeError(
                f"Disruption for {rider.id} ended before it started"
            )
        self.unavailable_rider_ids.remove(rider.id)
        is_busy = (
            rider.active_order_id is not None
            or rider.status.value != "available"
        )
        if is_busy:
            self.return_pending_rider_ids.add(rider.id)
            self._record_transition(
                rider,
                "disruption_window_ended_while_busy",
                scheduled_end_minutes=disruption.scheduled_end_minutes,
                active_order_id=rider.active_order_id,
            )
            return
        if not super().__contains__(rider):
            super().append(rider)
            self._wake_waiters()
        self._record_transition(
            rider,
            "returned_to_available_fleet",
            scheduled_end_minutes=disruption.scheduled_end_minutes,
        )

    def _wake_waiters(self) -> None:
        waiters = self.twin._rider_waiters
        self.twin._rider_waiters = []
        for waiter in waiters:
            if not waiter.triggered:
                waiter.succeed()

    def _record_transition(
        self,
        rider: RiderState,
        event: str,
        **details: object,
    ) -> None:
        transition: dict[str, object] = {
            "time_minutes": float(self.twin.env.now),
            "rider_id": rider.id,
            "event": event,
            "available_rider_count": len(self),
            **details,
        }
        self.transitions.append(transition)
        self.twin._record(
            "rider_availability",
            rider.id,
            event,
            json.dumps(details, sort_keys=True),
        )
