import math
from dataclasses import dataclass, field
from typing import Protocol, Sequence

from app.optimization.dispatch_context import DispatchContext

Position = tuple[float, float]


class DispatchRider(Protocol):
    id: str
    position: Position


class DispatchPolicy(Protocol):
    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None: ...


@dataclass(frozen=True)
class AssignmentDecision:
    order_id: str
    rider_id: str
    time_minutes: float
    pickup_distance_km: float
    explanation: dict[str, object] | None = None


@dataclass
class DispatchMetrics:
    allow_batching: bool = False
    assignments: list[AssignmentDecision] = field(default_factory=list)
    delivery_times_minutes: list[float] = field(default_factory=list)
    total_distance_km: float = 0.0
    _busy_minutes_by_rider: dict[str, float] = field(default_factory=dict)
    _active_assignments: dict[str, tuple[str, float]] = field(default_factory=dict)
    _active_orders_by_rider: dict[str, str] = field(default_factory=dict)
    _active_batch_orders_by_rider: dict[str, list[str]] = field(default_factory=dict)
    _active_rider_busy_window_start: dict[str, float] = field(default_factory=dict)

    def active_assignment_start_time(self, rider_id: str) -> float | None:
        if rider_id in self._active_rider_busy_window_start:
            return self._active_rider_busy_window_start[rider_id]
        order_id = self._active_orders_by_rider.get(rider_id)
        if order_id is None:
            return None
        return self._active_assignments[order_id][1]

    def record_assignment(
        self,
        order_id: str,
        rider_id: str,
        time_minutes: float,
        pickup_distance_km: float,
        explanation: dict[str, object] | None = None,
    ) -> None:
        if order_id in self._active_assignments:
            raise ValueError(f"Order {order_id} already has an active rider assignment")
        if not self.allow_batching and rider_id in self._active_orders_by_rider:
            raise ValueError(f"Rider {rider_id} already has an active order")

        self.assignments.append(
            AssignmentDecision(
                order_id=order_id,
                rider_id=rider_id,
                time_minutes=time_minutes,
                pickup_distance_km=pickup_distance_km,
                explanation=explanation,
            )
        )
        self._active_assignments[order_id] = (rider_id, time_minutes)
        self._active_orders_by_rider[rider_id] = order_id
        batch = self._active_batch_orders_by_rider.setdefault(rider_id, [])
        batch.append(order_id)
        if rider_id not in self._active_rider_busy_window_start:
            self._active_rider_busy_window_start[rider_id] = time_minutes

    def record_delivery(
        self,
        order_id: str,
        rider_id: str,
        created_at: float,
        delivered_at: float,
    ) -> None:
        assignment = self._active_assignments.get(order_id)
        if assignment is None or assignment[0] != rider_id:
            raise ValueError(f"No active assignment for order {order_id} and rider {rider_id}")
        if delivered_at < created_at or delivered_at < assignment[1]:
            raise ValueError("Delivery time cannot precede order creation or rider assignment")

        self.delivery_times_minutes.append(delivered_at - created_at)
        del self._active_assignments[order_id]
        batch = self._active_batch_orders_by_rider.get(rider_id, [])
        if order_id in batch:
            batch.remove(order_id)
        if not batch:
            window_start = self._active_rider_busy_window_start.pop(rider_id, assignment[1])
            self._busy_minutes_by_rider[rider_id] = (
                self._busy_minutes_by_rider.get(rider_id, 0.0) + delivered_at - window_start
            )
            self._active_batch_orders_by_rider.pop(rider_id, None)
            self._active_orders_by_rider.pop(rider_id, None)
        else:
            self._active_orders_by_rider[rider_id] = batch[0]

    def record_distance(self, distance_km: float) -> None:
        self.total_distance_km += distance_km

    def summary(self, duration_minutes: float, rider_ids: Sequence[str]) -> dict[str, object]:
        busy_minutes = dict(self._busy_minutes_by_rider)
        for rider_id, start_time in self._active_rider_busy_window_start.items():
            busy_minutes[rider_id] = busy_minutes.get(rider_id, 0.0) + max(
                0.0,
                duration_minutes - start_time,
            )

        rider_utilization = {
            rider_id: round(busy_minutes.get(rider_id, 0.0) / duration_minutes, 6)
            for rider_id in rider_ids
        }
        total_busy_minutes = sum(busy_minutes.values())
        total_delivery_time = sum(self.delivery_times_minutes)
        return {
            "assignment_decisions": [
                {
                    "order_id": assignment.order_id,
                    "rider_id": assignment.rider_id,
                    "time_minutes": round(assignment.time_minutes, 6),
                    "pickup_distance_km": round(assignment.pickup_distance_km, 4),
                }
                for assignment in self.assignments
            ],
            "completed_orders": len(self.delivery_times_minutes),
            "delivery_times_minutes": [
                round(delivery_time, 4) for delivery_time in self.delivery_times_minutes
            ],
            "total_delivery_time_minutes": round(total_delivery_time, 4),
            "average_delivery_time_minutes": (
                round(total_delivery_time / len(self.delivery_times_minutes), 4)
                if self.delivery_times_minutes
                else None
            ),
            "total_distance_km": round(self.total_distance_km, 4),
            "rider_utilization": rider_utilization,
            "fleet_utilization": round(
                total_busy_minutes / (duration_minutes * len(rider_ids)),
                6,
            ),
        }


class BaselineDispatcher:
    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        return self.select_rider(
            context.ready_order.id,
            context.ready_order.store.position,
            context.available_riders,
        )

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        del order_id
        if not available_riders:
            return None
        return min(
            available_riders,
            key=lambda rider: (
                haversine_distance_km(rider.position, pickup_position),
                rider.id,
            ),
        )


class FirstFreeBaselineDispatcher:
    """Conventional reactive baseline: assigns the first free rider with no batching."""

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        return self.select_rider(
            context.ready_order.id,
            context.ready_order.store.position,
            context.available_riders,
        )

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        del order_id, pickup_position
        if not available_riders:
            return None
        return available_riders[0]


def haversine_distance_km(start: Position, end: Position) -> float:
    earth_radius_km = 6371.0
    start_lat, start_lon = map(math.radians, start)
    end_lat, end_lon = map(math.radians, end)
    latitude_delta = end_lat - start_lat
    longitude_delta = end_lon - start_lon
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(start_lat) * math.cos(end_lat) * math.sin(longitude_delta / 2) ** 2
    )
    return earth_radius_km * 2 * math.asin(math.sqrt(haversine))
