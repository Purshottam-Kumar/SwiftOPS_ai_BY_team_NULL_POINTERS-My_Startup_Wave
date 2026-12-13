import math
from dataclasses import dataclass
from typing import Sequence

from app.optimization.baseline import (
    DispatchRider,
    Position,
    haversine_distance_km,
)
from app.optimization.dispatch_context import DispatchContext


@dataclass(frozen=True)
class AdaptiveDispatchWeights:
    pickup_time: float = 1.0
    delivery_time: float = 0.25
    sla_violation: float = 3.0
    rider_workload: float = 2.0
    travel_distance: float = 0.5

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} weight must be finite and non-negative")


@dataclass(frozen=True)
class AdaptiveDispatchScales:
    pickup_time_minutes: float = 30.0
    delivery_time_minutes: float = 30.0
    workload_minutes: float = 120.0
    travel_distance_km: float = 5.0

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} scale must be finite and greater than zero")


@dataclass(frozen=True)
class CandidateScore:
    rider_id: str
    pickup_distance_km: float
    delivery_distance_km: float
    pickup_time_minutes: float
    delivery_time_minutes: float
    predicted_delivery_minutes: float
    predicted_completion_time_minutes: float
    sla_violation_minutes: float
    rider_workload: float
    travel_distance_km: float
    weighted_components: dict[str, float]
    total_cost: float

    def to_dict(self) -> dict[str, object]:
        return {
            "rider_id": self.rider_id,
            "pickup_distance_km": round(self.pickup_distance_km, 4),
            "delivery_distance_km": round(self.delivery_distance_km, 4),
            "pickup_time_minutes": round(self.pickup_time_minutes, 4),
            "delivery_time_minutes": round(self.delivery_time_minutes, 4),
            "predicted_delivery_minutes": round(self.predicted_delivery_minutes, 4),
            "predicted_completion_time_minutes": round(
                self.predicted_completion_time_minutes,
                4,
            ),
            "sla_violation_minutes": round(self.sla_violation_minutes, 4),
            "rider_workload": self.rider_workload,
            "travel_distance_km": round(self.travel_distance_km, 4),
            "weighted_components": {
                name: round(value, 6)
                for name, value in self.weighted_components.items()
            },
            "total_cost": round(self.total_cost, 6),
        }


@dataclass(frozen=True)
class AdaptiveDispatchDecision:
    order_id: str
    time_minutes: float
    selected_rider_id: str | None
    candidate_scores: tuple[CandidateScore, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "order_id": self.order_id,
            "time_minutes": round(self.time_minutes, 6),
            "selected_rider_id": self.selected_rider_id,
            "candidate_scores": [score.to_dict() for score in self.candidate_scores],
        }


class AdaptiveDispatcher:
    def __init__(
        self,
        weights: AdaptiveDispatchWeights | None = None,
        scales: AdaptiveDispatchScales | None = None,
        sla_minutes: float = 30.0,
    ) -> None:
        if not math.isfinite(sla_minutes) or sla_minutes <= 0:
            raise ValueError("sla_minutes must be finite and greater than zero")
        self.weights = AdaptiveDispatchWeights() if weights is None else weights
        self.scales = AdaptiveDispatchScales() if scales is None else scales
        self.sla_minutes = sla_minutes
        self.decisions: list[AdaptiveDispatchDecision] = []

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        return self.select_rider_with_context(
            order_id=context.ready_order.id,
            pickup_position=context.ready_order.store.position,
            customer_position=context.ready_order.customer_position,
            available_riders=context.available_riders,
            order_created_at=context.ready_order.created_at,
            current_time_minutes=context.current_time_minutes,
            rider_speed_kmph=context.rider_speed_kmph,
        )

    def score_candidate(
        self,
        order_created_at: float,
        current_time_minutes: float,
        pickup_position: Position,
        customer_position: Position,
        rider: DispatchRider,
        rider_speed_kmph: float,
    ) -> CandidateScore:
        if not math.isfinite(rider_speed_kmph) or rider_speed_kmph <= 0:
            raise ValueError("rider_speed_kmph must be finite and greater than zero")

        pickup_distance_km = haversine_distance_km(rider.position, pickup_position)
        delivery_distance_km = haversine_distance_km(pickup_position, customer_position)
        pickup_time_minutes = pickup_distance_km / rider_speed_kmph * 60
        delivery_time_minutes = delivery_distance_km / rider_speed_kmph * 60
        predicted_delivery_minutes = pickup_time_minutes + delivery_time_minutes
        predicted_completion_time_minutes = current_time_minutes + predicted_delivery_minutes
        sla_deadline = order_created_at + self.sla_minutes
        sla_violation_minutes = max(
            0.0,
            predicted_completion_time_minutes - sla_deadline,
        )
        rider_workload = float(getattr(rider, "cumulative_busy_minutes", 0.0))
        travel_distance_km = pickup_distance_km + delivery_distance_km
        weighted_components = {
            "pickup_time": (
                self.weights.pickup_time
                * pickup_time_minutes
                / self.scales.pickup_time_minutes
            ),
            "delivery_time": (
                self.weights.delivery_time
                * predicted_delivery_minutes
                / self.scales.delivery_time_minutes
            ),
            "sla_violation": (
                self.weights.sla_violation
                * sla_violation_minutes
                / self.sla_minutes
            ),
            "rider_workload": (
                self.weights.rider_workload
                * rider_workload
                / self.scales.workload_minutes
            ),
            "travel_distance": (
                self.weights.travel_distance
                * travel_distance_km
                / self.scales.travel_distance_km
            ),
        }
        return CandidateScore(
            rider_id=rider.id,
            pickup_distance_km=pickup_distance_km,
            delivery_distance_km=delivery_distance_km,
            pickup_time_minutes=pickup_time_minutes,
            delivery_time_minutes=delivery_time_minutes,
            predicted_delivery_minutes=predicted_delivery_minutes,
            predicted_completion_time_minutes=predicted_completion_time_minutes,
            sla_violation_minutes=sla_violation_minutes,
            rider_workload=rider_workload,
            travel_distance_km=travel_distance_km,
            weighted_components=weighted_components,
            total_cost=sum(weighted_components.values()),
        )

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        return self.select_rider_with_context(
            order_id=order_id,
            pickup_position=pickup_position,
            customer_position=pickup_position,
            available_riders=available_riders,
            order_created_at=0.0,
            current_time_minutes=0.0,
            rider_speed_kmph=18.0,
        )

    def select_rider_with_context(
        self,
        order_id: str,
        pickup_position: Position,
        customer_position: Position,
        available_riders: Sequence[DispatchRider],
        order_created_at: float,
        current_time_minutes: float,
        rider_speed_kmph: float,
    ) -> DispatchRider | None:
        candidate_scores = tuple(
            self.score_candidate(
                order_created_at=order_created_at,
                current_time_minutes=current_time_minutes,
                pickup_position=pickup_position,
                customer_position=customer_position,
                rider=rider,
                rider_speed_kmph=rider_speed_kmph,
            )
            for rider in available_riders
        )
        selected_score = min(
            candidate_scores,
            key=lambda score: (score.total_cost, score.rider_id),
            default=None,
        )
        selected_rider = next(
            (
                rider
                for rider in available_riders
                if selected_score is not None and rider.id == selected_score.rider_id
            ),
            None,
        )
        self.decisions.append(
            AdaptiveDispatchDecision(
                order_id=order_id,
                time_minutes=current_time_minutes,
                selected_rider_id=(
                    selected_rider.id if selected_rider is not None else None
                ),
                candidate_scores=candidate_scores,
            )
        )
        return selected_rider
