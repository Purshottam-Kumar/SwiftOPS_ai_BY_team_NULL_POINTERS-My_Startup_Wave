from dataclasses import dataclass

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import DispatchContext, Position


@dataclass(frozen=True)
class ZoneResponse:
    zone_id: str
    response_time_minutes: float
    rider_id: str


@dataclass(frozen=True)
class NetworkResponsePotential:
    zone_responses: tuple[ZoneResponse, ...]

    @property
    def mean_response_time_minutes(self) -> float:
        return sum(
            response.response_time_minutes for response in self.zone_responses
        ) / len(self.zone_responses)


@dataclass(frozen=True)
class ZoneResponseChange:
    zone_id: str
    before_minutes: float
    after_minutes: float

    @property
    def change_minutes(self) -> float:
        return self.after_minutes - self.before_minutes


@dataclass(frozen=True)
class AssignmentResponseImpact:
    rider_id: str
    before: NetworkResponsePotential
    after: NetworkResponsePotential
    zone_changes: tuple[ZoneResponseChange, ...]

    @property
    def mean_response_change_minutes(self) -> float:
        return sum(change.change_minutes for change in self.zone_changes) / len(
            self.zone_changes
        )


@dataclass(frozen=True)
class _ProjectedRider:
    id: str
    available_at_minutes: float
    ending_position: Position


def zone_for_location(context: DispatchContext, position: Position) -> str:
    if not context.stores:
        raise ValueError("At least one store is required to define service zones")
    return min(
        context.stores,
        key=lambda store: (
            haversine_distance_km(position, store.position),
            store.id,
        ),
    ).id


def calculate_projected_network_response(
    context: DispatchContext,
) -> NetworkResponsePotential:
    projected_riders = tuple(
        _ProjectedRider(
            id=rider.id,
            available_at_minutes=rider.projected_available_at_minutes,
            ending_position=rider.projected_ending_position,
        )
        for rider in context.riders
    )
    return _calculate_response(context, projected_riders)


def calculate_assignment_response_impact(
    context: DispatchContext,
    rider_id: str,
) -> AssignmentResponseImpact:
    candidate = next(
        (rider for rider in context.available_riders if rider.id == rider_id),
        None,
    )
    if candidate is None:
        raise ValueError(f"Rider {rider_id} is not available in this context")

    before = calculate_projected_network_response(context)
    speed = context.rider_speed_kmph
    if speed <= 0:
        raise ValueError("Rider speed must be greater than zero")
    pickup_minutes = (
        haversine_distance_km(
            candidate.position,
            context.ready_order.store.position,
        )
        / speed
        * 60
    )
    delivery_minutes = (
        haversine_distance_km(
            context.ready_order.store.position,
            context.ready_order.customer_position,
        )
        / speed
        * 60
    )
    candidate_projection = _ProjectedRider(
        id=candidate.id,
        available_at_minutes=(
            context.current_time_minutes + pickup_minutes + delivery_minutes
        ),
        ending_position=context.ready_order.customer_position,
    )
    projected_riders = tuple(
        candidate_projection
        if rider.id == rider_id
        else _ProjectedRider(
            id=rider.id,
            available_at_minutes=rider.projected_available_at_minutes,
            ending_position=rider.projected_ending_position,
        )
        for rider in context.riders
    )
    after = _calculate_response(context, projected_riders)
    before_by_zone = {
        response.zone_id: response.response_time_minutes
        for response in before.zone_responses
    }
    after_by_zone = {
        response.zone_id: response.response_time_minutes
        for response in after.zone_responses
    }
    zone_changes = tuple(
        ZoneResponseChange(
            zone_id=store.id,
            before_minutes=before_by_zone[store.id],
            after_minutes=after_by_zone[store.id],
        )
        for store in context.stores
    )
    return AssignmentResponseImpact(
        rider_id=rider_id,
        before=before,
        after=after,
        zone_changes=zone_changes,
    )


def _calculate_response(
    context: DispatchContext,
    projected_riders: tuple[_ProjectedRider, ...],
) -> NetworkResponsePotential:
    if not context.stores:
        raise ValueError("At least one store is required to define service zones")
    if not projected_riders:
        raise ValueError("At least one rider is required to calculate response times")
    if context.rider_speed_kmph <= 0:
        raise ValueError("Rider speed must be greater than zero")

    zone_responses = []
    for store in context.stores:
        response_time, rider_id = min(
            (
                max(
                    0.0,
                    rider.available_at_minutes - context.current_time_minutes,
                )
                + haversine_distance_km(
                    rider.ending_position,
                    store.position,
                )
                / context.rider_speed_kmph
                * 60,
                rider.id,
            )
            for rider in projected_riders
        )
        zone_responses.append(
            ZoneResponse(
                zone_id=store.id,
                response_time_minutes=response_time,
                rider_id=rider_id,
            )
        )
    return NetworkResponsePotential(tuple(zone_responses))
