from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

Position = tuple[float, float]
DEFAULT_SLA_MINUTES = 30.0

if TYPE_CHECKING:
    from app.simulation.picker_workload import PickerWorkloadSnapshot


@dataclass(frozen=True)
class StoreLocation:
    id: str
    name: str
    position: Position


@dataclass(frozen=True)
class OrderLineSnapshot:
    product_id: str
    quantity: int


@dataclass(frozen=True)
class ObservedOrderSnapshot:
    id: str
    created_at: float
    customer_position: Position


@dataclass(frozen=True)
class ReadyOrderSnapshot:
    id: str
    created_at: float
    store: StoreLocation
    customer_position: Position
    lines: tuple[OrderLineSnapshot, ...]
    status: str


@dataclass(frozen=True)
class StoreSelectionOrderSnapshot:
    id: str
    created_at: float
    customer_position: Position
    lines: tuple[OrderLineSnapshot, ...]
    status: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "customer_position", tuple(self.customer_position))
        object.__setattr__(self, "lines", tuple(self.lines))


@dataclass(frozen=True)
class CandidateStoreSnapshot:
    id: str
    name: str
    position: Position
    inventory: tuple[tuple[str, int], ...]
    picker_capacity: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "position", tuple(self.position))
        object.__setattr__(
            self,
            "inventory",
            tuple(sorted(tuple(item) for item in self.inventory)),
        )


@dataclass(frozen=True)
class RiderSnapshot:
    id: str
    position: Position
    status: str
    active_order_id: str | None
    cumulative_busy_minutes: float
    active_busy_minutes: float
    projected_available_at_minutes: float
    projected_ending_position: Position

    @property
    def busy_minutes_to_date(self) -> float:
        return self.cumulative_busy_minutes + self.active_busy_minutes


@dataclass(frozen=True)
class StoreSelectionContext:
    current_time_minutes: float
    order: StoreSelectionOrderSnapshot
    candidate_stores: tuple[CandidateStoreSnapshot, ...]
    picker_workloads: tuple[PickerWorkloadSnapshot, ...]
    available_riders: tuple[RiderSnapshot, ...]
    riders: tuple[RiderSnapshot, ...]
    rider_speed_kmph: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidate_stores", tuple(self.candidate_stores))
        object.__setattr__(self, "picker_workloads", tuple(self.picker_workloads))
        object.__setattr__(self, "available_riders", tuple(self.available_riders))
        object.__setattr__(self, "riders", tuple(self.riders))


@dataclass(frozen=True)
class DispatchContext:
    current_time_minutes: float
    ready_order: ReadyOrderSnapshot
    available_riders: tuple[RiderSnapshot, ...]
    riders: tuple[RiderSnapshot, ...]
    stores: tuple[StoreLocation, ...]
    rider_speed_kmph: float
    sla_minutes: float
