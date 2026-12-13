import math
from dataclasses import dataclass
from typing import Protocol, Sequence

from app.optimization.dispatch_context import DispatchContext, Position
from app.optimization.network_response import zone_for_location


class ObservedOrder(Protocol):
    created_at: float
    customer_position: Position


@dataclass(frozen=True)
class ZoneDemandWeight:
    zone_id: str
    recent_order_count: int
    weight: float


@dataclass(frozen=True)
class DemandByZoneEstimate:
    current_time_minutes: float
    window_minutes: float
    smoothing: float
    zones: tuple[ZoneDemandWeight, ...]

    @property
    def weights(self) -> dict[str, float]:
        return {zone.zone_id: zone.weight for zone in self.zones}


def estimate_demand_by_zone(
    context: DispatchContext,
    observed_orders: Sequence[ObservedOrder],
    *,
    window_minutes: float = 60.0,
    smoothing: float = 1.0,
) -> DemandByZoneEstimate:
    if not math.isfinite(window_minutes) or window_minutes <= 0:
        raise ValueError("window_minutes must be finite and greater than zero")
    if not math.isfinite(smoothing) or smoothing <= 0:
        raise ValueError("smoothing must be finite and greater than zero")
    if not context.stores:
        raise ValueError("At least one store is required to define service zones")

    window_start = context.current_time_minutes - window_minutes
    order_counts = {store.id: 0 for store in context.stores}
    for order in observed_orders:
        if order.created_at > context.current_time_minutes:
            continue
        if order.created_at < window_start:
            continue
        zone_id = zone_for_location(context, order.customer_position)
        order_counts[zone_id] += 1

    total_smoothed_count = sum(order_counts.values()) + smoothing * len(order_counts)
    zones = tuple(
        ZoneDemandWeight(
            zone_id=store.id,
            recent_order_count=order_counts[store.id],
            weight=(order_counts[store.id] + smoothing) / total_smoothed_count,
        )
        for store in context.stores
    )
    return DemandByZoneEstimate(
        current_time_minutes=context.current_time_minutes,
        window_minutes=window_minutes,
        smoothing=smoothing,
        zones=zones,
    )
