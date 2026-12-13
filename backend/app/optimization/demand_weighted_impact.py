from dataclasses import dataclass
from typing import Sequence

from app.optimization.demand_by_zone import (
    DemandByZoneEstimate,
    ObservedOrder,
    estimate_demand_by_zone,
)
from app.optimization.dispatch_context import DispatchContext
from app.optimization.network_response import (
    AssignmentResponseImpact,
    NetworkResponsePotential,
    calculate_assignment_response_impact,
)


@dataclass(frozen=True)
class ZoneWeightedCost:
    zone_id: str
    demand_weight: float
    response_time_minutes: float
    weighted_cost_minutes: float


@dataclass(frozen=True)
class DemandWeightedNetworkCost:
    zone_costs: tuple[ZoneWeightedCost, ...]
    total_cost_minutes: float


@dataclass(frozen=True)
class ZoneNetworkImpact:
    zone_id: str
    demand_weight: float
    before: ZoneWeightedCost
    after: ZoneWeightedCost

    @property
    def cost_change_minutes(self) -> float:
        return self.after.weighted_cost_minutes - self.before.weighted_cost_minutes


@dataclass(frozen=True)
class DemandWeightedNetworkImpact:
    rider_id: str
    demand_estimate: DemandByZoneEstimate
    before: DemandWeightedNetworkCost
    after: DemandWeightedNetworkCost
    zone_impacts: tuple[ZoneNetworkImpact, ...]

    @property
    def total_cost_change_minutes(self) -> float:
        return self.after.total_cost_minutes - self.before.total_cost_minutes


@dataclass(frozen=True)
class ZoneAssignmentComparison:
    zone_id: str
    demand_weight: float
    candidate_cost_minutes: float
    alternative_cost_minutes: float

    @property
    def cost_difference_minutes(self) -> float:
        return self.candidate_cost_minutes - self.alternative_cost_minutes


@dataclass(frozen=True)
class DemandWeightedAssignmentComparison:
    candidate: DemandWeightedNetworkImpact
    alternative: DemandWeightedNetworkImpact
    zone_comparisons: tuple[ZoneAssignmentComparison, ...]

    @property
    def total_cost_difference_minutes(self) -> float:
        return (
            self.candidate.after.total_cost_minutes
            - self.alternative.after.total_cost_minutes
        )


def calculate_demand_weighted_network_impact(
    context: DispatchContext,
    observed_orders: Sequence[ObservedOrder],
    rider_id: str,
    *,
    window_minutes: float = 60.0,
    smoothing: float = 1.0,
) -> DemandWeightedNetworkImpact:
    demand = estimate_demand_by_zone(
        context,
        observed_orders,
        window_minutes=window_minutes,
        smoothing=smoothing,
    )
    response_impact = calculate_assignment_response_impact(context, rider_id)
    return _build_impact(rider_id, demand, response_impact)


def compare_demand_weighted_assignments(
    context: DispatchContext,
    observed_orders: Sequence[ObservedOrder],
    candidate_rider_id: str,
    alternative_rider_id: str,
    *,
    window_minutes: float = 60.0,
    smoothing: float = 1.0,
) -> DemandWeightedAssignmentComparison:
    demand = estimate_demand_by_zone(
        context,
        observed_orders,
        window_minutes=window_minutes,
        smoothing=smoothing,
    )
    candidate_response = calculate_assignment_response_impact(
        context,
        candidate_rider_id,
    )
    alternative_response = calculate_assignment_response_impact(
        context,
        alternative_rider_id,
    )
    candidate = _build_impact(candidate_rider_id, demand, candidate_response)
    alternative = _build_impact(alternative_rider_id, demand, alternative_response)
    alternative_costs = {
        zone.zone_id: zone.weighted_cost_minutes
        for zone in alternative.after.zone_costs
    }
    zone_comparisons = tuple(
        ZoneAssignmentComparison(
            zone_id=zone.zone_id,
            demand_weight=zone.demand_weight,
            candidate_cost_minutes=zone.weighted_cost_minutes,
            alternative_cost_minutes=alternative_costs[zone.zone_id],
        )
        for zone in candidate.after.zone_costs
    )
    return DemandWeightedAssignmentComparison(
        candidate=candidate,
        alternative=alternative,
        zone_comparisons=zone_comparisons,
    )


def _build_impact(
    rider_id: str,
    demand: DemandByZoneEstimate,
    response_impact: AssignmentResponseImpact,
) -> DemandWeightedNetworkImpact:
    weights = demand.weights
    before = _weighted_cost(response_impact.before, weights)
    after = _weighted_cost(response_impact.after, weights)
    after_by_zone = {zone.zone_id: zone for zone in after.zone_costs}
    zone_impacts = tuple(
        ZoneNetworkImpact(
            zone_id=zone.zone_id,
            demand_weight=zone.demand_weight,
            before=zone,
            after=after_by_zone[zone.zone_id],
        )
        for zone in before.zone_costs
    )
    return DemandWeightedNetworkImpact(
        rider_id=rider_id,
        demand_estimate=demand,
        before=before,
        after=after,
        zone_impacts=zone_impacts,
    )


def _weighted_cost(
    potential: NetworkResponsePotential,
    demand_weights: dict[str, float],
) -> DemandWeightedNetworkCost:
    zone_costs = tuple(
        ZoneWeightedCost(
            zone_id=response.zone_id,
            demand_weight=demand_weights[response.zone_id],
            response_time_minutes=response.response_time_minutes,
            weighted_cost_minutes=(
                response.response_time_minutes * demand_weights[response.zone_id]
            ),
        )
        for response in potential.zone_responses
    )
    return DemandWeightedNetworkCost(
        zone_costs=zone_costs,
        total_cost_minutes=sum(zone.weighted_cost_minutes for zone in zone_costs),
    )
