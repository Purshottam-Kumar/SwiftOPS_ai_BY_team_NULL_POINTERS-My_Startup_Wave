from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from app.optimization.baseline import (
    DispatchRider,
    Position,
    haversine_distance_km,
)
from app.optimization.dispatch_context import DispatchContext, RiderSnapshot

PICKUP_ETA_TOLERANCE_MINUTES = 1.0


@dataclass(frozen=True)
class FairnessAwareCandidateETA:
    rider_id: str
    pickup_distance_km: float
    pickup_eta_minutes: float
    busy_minutes_to_date: float
    fairness_eligible: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "rider_id": self.rider_id,
            "pickup_distance_km": round(self.pickup_distance_km, 4),
            "pickup_eta_minutes": round(self.pickup_eta_minutes, 6),
            "busy_minutes_to_date": round(self.busy_minutes_to_date, 6),
            "fairness_eligible": self.fairness_eligible,
        }


@dataclass(frozen=True)
class FairnessAwareDispatchDecision:
    order_id: str
    time_minutes: float
    minimum_pickup_eta_minutes: float | None
    eligible_rider_ids: tuple[str, ...]
    selected_rider_id: str | None
    candidate_etas: tuple[FairnessAwareCandidateETA, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "order_id": self.order_id,
            "time_minutes": round(self.time_minutes, 6),
            "minimum_pickup_eta_minutes": (
                round(self.minimum_pickup_eta_minutes, 6)
                if self.minimum_pickup_eta_minutes is not None
                else None
            ),
            "eligible_rider_ids": list(self.eligible_rider_ids),
            "selected_rider_id": self.selected_rider_id,
            "candidate_etas": [
                candidate.to_dict() for candidate in self.candidate_etas
            ],
        }


class FairnessAwareDispatcher:
    def __init__(
        self,
        pickup_eta_eligibility_bound_minutes: float = (
            PICKUP_ETA_TOLERANCE_MINUTES
        ),
    ) -> None:
        if (
            isinstance(pickup_eta_eligibility_bound_minutes, bool)
            or not math.isfinite(pickup_eta_eligibility_bound_minutes)
            or pickup_eta_eligibility_bound_minutes < 0
        ):
            raise ValueError(
                "pickup_eta_eligibility_bound_minutes must be finite "
                "and non-negative"
            )
        self.pickup_eta_eligibility_bound_minutes = (
            pickup_eta_eligibility_bound_minutes
        )
        self.decisions: list[FairnessAwareDispatchDecision] = []

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> RiderSnapshot | None:
        speed = context.rider_speed_kmph
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("rider_speed_kmph must be finite and greater than zero")

        measured_candidates = []
        for rider in context.available_riders:
            busy_minutes = rider.busy_minutes_to_date
            if not math.isfinite(busy_minutes) or busy_minutes < 0:
                raise ValueError("Rider busy time must be finite and non-negative")
            pickup_distance_km = haversine_distance_km(
                rider.position,
                context.ready_order.store.position,
            )
            pickup_eta_minutes = pickup_distance_km / speed * 60
            measured_candidates.append(
                (rider, pickup_distance_km, pickup_eta_minutes, busy_minutes)
            )

        minimum_pickup_eta = (
            min(item[2] for item in measured_candidates)
            if measured_candidates
            else None
        )
        eligibility_limit = (
            minimum_pickup_eta + self.pickup_eta_eligibility_bound_minutes
            if minimum_pickup_eta is not None
            else None
        )
        eligible_candidates = [
            item
            for item in measured_candidates
            if eligibility_limit is not None and item[2] <= eligibility_limit
        ]
        selection_key = (
            (lambda item: (item[1], item[0].id))
            if self.pickup_eta_eligibility_bound_minutes == 0
            else (lambda item: (item[3], item[2], item[0].id))
        )
        selected_candidate = min(
            eligible_candidates,
            key=selection_key,
            default=None,
        )
        eligible_rider_ids = tuple(
            item[0].id
            for item in sorted(
                eligible_candidates,
                key=lambda item: (item[3], item[2], item[0].id),
            )
        )
        candidate_etas = tuple(
            FairnessAwareCandidateETA(
                rider_id=rider.id,
                pickup_distance_km=pickup_distance_km,
                pickup_eta_minutes=pickup_eta_minutes,
                busy_minutes_to_date=busy_minutes,
                fairness_eligible=(
                    eligibility_limit is not None
                    and pickup_eta_minutes <= eligibility_limit
                ),
            )
            for rider, pickup_distance_km, pickup_eta_minutes, busy_minutes
            in sorted(measured_candidates, key=lambda item: (item[2], item[0].id))
        )
        selected_rider = (
            selected_candidate[0] if selected_candidate is not None else None
        )
        self.decisions.append(
            FairnessAwareDispatchDecision(
                order_id=context.ready_order.id,
                time_minutes=context.current_time_minutes,
                minimum_pickup_eta_minutes=minimum_pickup_eta,
                eligible_rider_ids=eligible_rider_ids,
                selected_rider_id=(
                    selected_rider.id if selected_rider is not None else None
                ),
                candidate_etas=candidate_etas,
            )
        )
        return selected_rider

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        del order_id, pickup_position, available_riders
        raise RuntimeError(
            "FairnessAwareDispatcher requires a dispatch context"
        )
