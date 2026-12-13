import math
from dataclasses import dataclass
from typing import Sequence

from app.optimization.baseline import (
    DispatchRider,
    Position,
    haversine_distance_km,
)
from app.optimization.demand_by_zone import (
    ObservedOrder,
    estimate_demand_by_zone,
)
from app.optimization.demand_weighted_impact import (
    calculate_demand_weighted_network_impact,
)
from app.optimization.dispatch_context import (
    DEFAULT_SLA_MINUTES,
    DispatchContext,
)


@dataclass(frozen=True)
class NetworkResponseCandidateScore:
    rider_id: str
    pickup_distance_km: float
    network_response_cost_minutes: float
    weighted_zone_costs: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class NetworkResponseDispatchDecision:
    order_id: str
    time_minutes: float
    selected_rider_id: str | None
    demand_weights: tuple[tuple[str, float], ...]
    recent_order_counts: tuple[tuple[str, int], ...]
    candidate_scores: tuple[NetworkResponseCandidateScore, ...]


class NetworkResponseDispatcher:
    def __init__(
        self,
        *,
        window_minutes: float = 60.0,
        smoothing: float = 1.0,
        sla_minutes: float = DEFAULT_SLA_MINUTES,
    ) -> None:
        if not math.isfinite(window_minutes) or window_minutes <= 0:
            raise ValueError("window_minutes must be finite and greater than zero")
        if not math.isfinite(smoothing) or smoothing <= 0:
            raise ValueError("smoothing must be finite and greater than zero")
        if not math.isfinite(sla_minutes) or sla_minutes <= 0:
            raise ValueError("sla_minutes must be finite and greater than zero")

        self.window_minutes = window_minutes
        self.smoothing = smoothing
        self.sla_minutes = sla_minutes
        self.decisions: list[NetworkResponseDispatchDecision] = []

    def select_rider_from_context(self, context: DispatchContext) -> DispatchRider | None:
        return self.select_rider_from_context_with_history(context, ())

    def select_rider_from_context_with_history(
        self,
        context: DispatchContext,
        observed_orders: Sequence[ObservedOrder],
    ) -> DispatchRider | None:
        impacts = tuple(
            calculate_demand_weighted_network_impact(
                context,
                observed_orders,
                rider.id,
                window_minutes=self.window_minutes,
                smoothing=self.smoothing,
            )
            for rider in context.available_riders
        )
        if impacts:
            demand_estimate = impacts[0].demand_estimate
        else:
            demand_estimate = estimate_demand_by_zone(
                context,
                observed_orders,
                window_minutes=self.window_minutes,
                smoothing=self.smoothing,
            )

        riders_by_id = {rider.id: rider for rider in context.available_riders}
        candidate_scores = tuple(
            NetworkResponseCandidateScore(
                rider_id=impact.rider_id,
                pickup_distance_km=haversine_distance_km(
                    riders_by_id[impact.rider_id].position,
                    context.ready_order.store.position,
                ),
                network_response_cost_minutes=impact.after.total_cost_minutes,
                weighted_zone_costs=tuple(
                    (zone.zone_id, zone.weighted_cost_minutes)
                    for zone in impact.after.zone_costs
                ),
            )
            for impact in impacts
        )
        selected_score = min(
            candidate_scores,
            key=lambda score: (
                score.network_response_cost_minutes,
                score.pickup_distance_km,
                score.rider_id,
            ),
            default=None,
        )
        selected_rider = (
            riders_by_id[selected_score.rider_id]
            if selected_score is not None
            else None
        )
        self.decisions.append(
            NetworkResponseDispatchDecision(
                order_id=context.ready_order.id,
                time_minutes=context.current_time_minutes,
                selected_rider_id=(
                    selected_rider.id if selected_rider is not None else None
                ),
                demand_weights=tuple(demand_estimate.weights.items()),
                recent_order_counts=tuple(
                    (zone.zone_id, zone.recent_order_count)
                    for zone in demand_estimate.zones
                ),
                candidate_scores=candidate_scores,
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
            "NetworkResponseDispatcher requires a dispatch context and order history"
        )
