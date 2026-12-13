import json
import math
import random
import threading
from collections import deque
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, Sequence

import simpy

from app.optimization.baseline import (
    BaselineDispatcher,
    DispatchMetrics,
    DispatchPolicy,
    haversine_distance_km,
)
from app.optimization.demand_forecasting import (
    HexZoneForecast,
    LightGBMDemandForecaster,
)
from app.optimization.disruption_recovery import (
    DecisionLogEntry,
    DisruptionInjectionSpec,
    DisruptionRecoveryEngine,
)
from app.optimization.eta_model import CustomerMLETAEngine, ETAFeatures
from app.optimization.explainability import build_assignment_explanation
from app.optimization.rider_safety import RiderSafetyGuard
from app.optimization.vrptw_dispatcher import (
    RollingHorizonVRPTWDispatcher,
    VRPTWOrderCandidate,
)
from app.optimization.dispatch_context import (
    CandidateStoreSnapshot,
    DEFAULT_SLA_MINUTES,
    DispatchContext,
    ObservedOrderSnapshot,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
    StoreSelectionContext,
    StoreSelectionOrderSnapshot,
)
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryRejection,
    StoreSelectionDecision,
    StoreSelectionPolicy,
    reserve_inventory,
)
from app.simulation.picker_workload import (
    PickerWorkItemSnapshot,
    PickerWorkloadSnapshot,
    calculate_pick_duration,
    estimate_picker_wait,
)
from app.simulation.repositioning import (
    RepositioningConfig,
    score_predictive_h3_repositioning_needs,
    score_store_repositioning_needs,
)
from app.simulation.rider_availability import (
    ManagedRiderPool,
    RiderDisruptionConfig,
    create_rider_disruptions,
)
from app.simulation.travel import BengaluruTravelModel, TrafficWindow

Position = tuple[float, float]
SnapshotObserver = Callable[[str], None]


class OrderStatus(str, Enum):
    CREATED = "created"
    QUEUED = "queued"
    PICKING = "picking"
    READY = "ready"
    ASSIGNED = "assigned"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    OUT_OF_STOCK = "out_of_stock"


class RiderStatus(str, Enum):
    AVAILABLE = "available"
    TO_PICKUP = "to_pickup"
    DELIVERING = "delivering"
    REPOSITIONING = "repositioning"


ORDER_TRANSITIONS = {
    OrderStatus.CREATED: {OrderStatus.QUEUED},
    OrderStatus.QUEUED: {OrderStatus.PICKING, OrderStatus.OUT_OF_STOCK},
    OrderStatus.PICKING: {OrderStatus.READY, OrderStatus.OUT_OF_STOCK},
    OrderStatus.READY: {OrderStatus.ASSIGNED},
    OrderStatus.ASSIGNED: {OrderStatus.IN_TRANSIT},
    OrderStatus.IN_TRANSIT: {OrderStatus.DELIVERED},
}
RIDER_TRANSITIONS = {
    RiderStatus.AVAILABLE: {RiderStatus.TO_PICKUP, RiderStatus.REPOSITIONING},
    RiderStatus.TO_PICKUP: {RiderStatus.DELIVERING},
    RiderStatus.DELIVERING: {RiderStatus.AVAILABLE},
    RiderStatus.REPOSITIONING: {RiderStatus.AVAILABLE},
}

PRODUCT_CATALOG = (
    "SKU-001",
    "SKU-002",
    "SKU-003",
    "SKU-004",
    "SKU-005",
    "SKU-006",
)
STORE_DEFINITIONS: tuple[tuple[str, str, Position], ...] = (
    ("DS-01", "Indiranagar", (12.978, 77.640)),
    ("DS-02", "Koramangala", (12.935, 77.620)),
    ("DS-03", "CBD", (12.972, 77.594)),
)
RIDER_COUNT = 30


@dataclass(frozen=True)
class DemandSurgeConfig:
    enabled: bool = False
    target_store_id: str = "DS-01"
    start_minutes: float = 60.0
    end_minutes: float = 120.0
    target_store_probability: float = 0.60

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a boolean")
        if not self.target_store_id:
            raise ValueError("target_store_id must not be empty")
        if (
            isinstance(self.start_minutes, bool)
            or not math.isfinite(self.start_minutes)
            or self.start_minutes < 0
        ):
            raise ValueError("start_minutes must be finite and non-negative")
        if (
            isinstance(self.end_minutes, bool)
            or not math.isfinite(self.end_minutes)
            or self.end_minutes <= self.start_minutes
        ):
            raise ValueError("end_minutes must be finite and greater than start_minutes")
        if (
            isinstance(self.target_store_probability, bool)
            or not math.isfinite(self.target_store_probability)
            or not 0 <= self.target_store_probability <= 1
        ):
            raise ValueError("target_store_probability must be finite and in [0, 1]")


@dataclass(frozen=True)
class SimulationConfig:
    duration_minutes: float = 240.0
    seed: int = 42
    arrival_rate_per_hour: float = 24.0
    pickers_per_store: int = 2
    rider_speed_kmph: float = 18.0
    rider_count: int = RIDER_COUNT
    road_factor: float = 1.0
    weather_condition: str = "clear"

    def __post_init__(self) -> None:
        if not math.isfinite(self.duration_minutes) or self.duration_minutes <= 0:
            raise ValueError("duration_minutes must be a finite number greater than zero")
        if not math.isfinite(self.arrival_rate_per_hour) or self.arrival_rate_per_hour < 0:
            raise ValueError("arrival_rate_per_hour must be a finite non-negative number")
        if (
            not isinstance(self.pickers_per_store, int)
            or isinstance(self.pickers_per_store, bool)
            or self.pickers_per_store < 1
        ):
            raise ValueError("pickers_per_store must be a positive integer")
        if not math.isfinite(self.rider_speed_kmph) or self.rider_speed_kmph <= 0:
            raise ValueError("rider_speed_kmph must be a finite number greater than zero")
        if (
            not isinstance(self.rider_count, int)
            or isinstance(self.rider_count, bool)
            or self.rider_count < 1
        ):
            raise ValueError("rider_count must be a positive integer")
        if not math.isfinite(self.road_factor) or self.road_factor <= 0:
            raise ValueError("road_factor must be a finite number greater than zero")


@dataclass(frozen=True)
class OrderLine:
    product_id: str
    quantity: int


@dataclass
class StoreState:
    id: str
    name: str
    position: Position
    inventory: dict[str, int]
    picker_capacity: int
    peak_picker_utilization: int = 0


@dataclass
class RiderState:
    id: str
    home_store_id: str
    position: Position
    status: RiderStatus = RiderStatus.AVAILABLE
    active_order_id: str | None = None
    deliveries_completed: int = 0
    cumulative_busy_minutes: float = 0.0
    distance_travelled_km: float = 0.0
    travel_leg_origin: Position | None = None
    travel_leg_destination: Position | None = None
    travel_leg_started_at_minutes: float | None = None
    travel_leg_duration_minutes: float | None = None
    repositioning_target_store_id: str | None = None
    repositioning_started_at_minutes: float | None = None
    repositioning_expected_arrival_minutes: float | None = None
    repositioning_distance_km: float = 0.0
    repositioning_count: int = 0
    last_repositioned_at_minutes: float | None = None


@dataclass
class OrderState:
    id: str
    store_id: str | None
    customer_position: Position
    lines: tuple[OrderLine, ...]
    created_at: float
    status: OrderStatus = OrderStatus.CREATED
    assigned_rider_id: str | None = None
    delivered_at: float | None = None
    promised_eta_minutes: float | None = None
    checkout_promised_eta_minutes: float | None = None
    inventory_reserved: bool = False
    picker_request_submitted: bool = False
    picking_started_at_minutes: float | None = None


@dataclass(frozen=True)
class SimulationEvent:
    time_minutes: float
    entity_type: str
    entity_id: str
    event_type: str
    details: str


@dataclass
class SimulationResult:
    config: SimulationConfig
    stores: list[StoreState]
    riders: list[RiderState]
    orders: list[OrderState]
    events: list[SimulationEvent]
    dispatch_metrics: DispatchMetrics
    store_selection_decisions: list[StoreSelectionDecision]
    repositioning_enabled: bool = False
    h3_zones: tuple[dict[str, object], ...] = ()
    vrptw_latencies_ms: tuple[float, ...] = ()
    batch_sizes: tuple[int, ...] = ()
    rider_safety_summary: dict[str, object] | None = None
    eta_updates_count: int = 0
    decision_log: tuple[dict[str, object], ...] = ()

    def summary(self) -> dict[str, object]:
        order_counts = {status.value: 0 for status in OrderStatus}
        rider_statuses = (
            tuple(RiderStatus)
            if self.repositioning_enabled
            else (
                RiderStatus.AVAILABLE,
                RiderStatus.TO_PICKUP,
                RiderStatus.DELIVERING,
            )
        )
        rider_counts = {status.value: 0 for status in rider_statuses}
        for order in self.orders:
            order_counts[order.status.value] += 1
        for rider in self.riders:
            rider_counts[rider.status.value] = rider_counts.get(rider.status.value, 0) + 1

        payload: dict[str, object] = {
            "duration_minutes": self.config.duration_minutes,
            "seed": self.config.seed,
            "generated_orders": len(self.orders),
            "order_counts": order_counts,
            "rider_counts": rider_counts,
            "deliveries_completed": sum(rider.deliveries_completed for rider in self.riders),
            "events_recorded": len(self.events),
            "dispatch": self.dispatch_metrics.summary(
                self.config.duration_minutes,
                [rider.id for rider in self.riders],
            ),
            "stores": [
                {
                    "id": store.id,
                    "name": store.name,
                    "inventory_remaining": dict(sorted(store.inventory.items())),
                    "picker_capacity": store.picker_capacity,
                    "peak_picker_utilization": store.peak_picker_utilization,
                }
                for store in self.stores
            ],
        }
        if self.repositioning_enabled:
            payload["repositioning"] = {
                "count": sum(rider.repositioning_count for rider in self.riders),
                "total_distance_km": round(
                    sum(rider.repositioning_distance_km for rider in self.riders),
                    4,
                ),
            }
        return payload

    def to_dict(self) -> dict[str, object]:
        return {
            **self.summary(),
            "riders": [
                {
                    "id": rider.id,
                    "home_store_id": rider.home_store_id,
                    "status": rider.status.value,
                    "active_order_id": rider.active_order_id,
                    "deliveries_completed": rider.deliveries_completed,
                    "cumulative_busy_minutes": round(rider.cumulative_busy_minutes, 4),
                    "distance_travelled_km": round(rider.distance_travelled_km, 4),
                    "position": rider.position,
                    **(
                        {
                            "repositioning_count": rider.repositioning_count,
                            "repositioning_distance_km": round(
                                rider.repositioning_distance_km,
                                4,
                            ),
                        }
                        if self.repositioning_enabled
                        else {}
                    ),
                }
                for rider in self.riders
            ],
            "orders": [
                {
                    "id": order.id,
                    "store_id": order.store_id,
                    "customer_position": order.customer_position,
                    "lines": [
                        {"product_id": line.product_id, "quantity": line.quantity}
                        for line in order.lines
                    ],
                    "created_at": round(order.created_at, 4),
                    "status": order.status.value,
                    "assigned_rider_id": order.assigned_rider_id,
                    "delivered_at": (
                        round(order.delivered_at, 4) if order.delivered_at is not None else None
                    ),
                }
                for order in self.orders
            ],
            "events": [
                {
                    "time_minutes": event.time_minutes,
                    "entity_type": event.entity_type,
                    "entity_id": event.entity_id,
                    "event_type": event.event_type,
                    "details": event.details,
                }
                for event in self.events
            ],
            "store_selection_decisions": [
                {
                    "order_id": decision.order_id,
                    "time_minutes": decision.time_minutes,
                    "policy_name": decision.policy_name,
                    "selected_store_id": decision.selected_store_id,
                    "rejection_reasons": [
                        {
                            "store_id": rejection.store_id,
                            "product_id": rejection.product_id,
                            "requested_quantity": rejection.requested_quantity,
                            "available_quantity": rejection.available_quantity,
                            "reason": rejection.reason,
                        }
                        for rejection in decision.rejection_reasons
                    ],
                    "candidates": [
                        {
                            "store_id": candidate.store_id,
                            "feasible": candidate.feasible,
                            "estimated_picker_wait_minutes": (
                                candidate.estimated_picker_wait_minutes
                            ),
                            "estimated_fulfillment_time_minutes": (
                                candidate.estimated_fulfillment_time_minutes
                            ),
                            **(
                                {
                                    "estimated_rider_response_minutes": (
                                        candidate.estimated_rider_response_minutes
                                    ),
                                    "preferred_rider_id": (
                                        candidate.preferred_rider_id
                                    ),
                                }
                                if candidate.preferred_rider_id is not None
                                else {}
                            ),
                            "selection_reason": candidate.selection_reason,
                            "rejection_reasons": [
                                {
                                    "product_id": rejection.product_id,
                                    "requested_quantity": (
                                        rejection.requested_quantity
                                    ),
                                    "available_quantity": (
                                        rejection.available_quantity
                                    ),
                                    "reason": rejection.reason,
                                }
                                for rejection in candidate.rejection_reasons
                            ],
                        }
                        for candidate in decision.candidates
                    ],
                }
                for decision in self.store_selection_decisions
            ],
            **(
                {"h3_zones": list(self.h3_zones)}
                if self.h3_zones
                else {}
            ),
            **(
                {"decision_log": list(self.decision_log)}
                if self.decision_log
                else {}
            ),
        }


class DigitalTwin:
    def __init__(
        self,
        config: SimulationConfig | None = None,
        dispatch_policy: DispatchPolicy | None = None,
        store_selection_policy: StoreSelectionPolicy | None = None,
        rider_disruption: RiderDisruptionConfig | None = None,
        repositioning: RepositioningConfig | None = None,
        demand_surge: DemandSurgeConfig | None = None,
        travel_model: BengaluruTravelModel | None = None,
        store_inventory_overrides: dict[str, dict[str, int]] | None = None,
        disruption_target_store_id: str | None = None,
        initial_inventory_multiplier: float = 1.0,
        demand_forecaster: LightGBMDemandForecaster | None = None,
        sync_picking_with_dispatch: bool = False,
        vrptw_dispatcher: RollingHorizonVRPTWDispatcher | None = None,
        rider_safety: RiderSafetyGuard | None = None,
        eta_engine: CustomerMLETAEngine | None = None,
        sla_minutes: float = DEFAULT_SLA_MINUTES,
        disruption_recovery: DisruptionRecoveryEngine | None = None,
        scheduled_injections: Sequence[DisruptionInjectionSpec] = (),
        external_injection_queue: Any = None,
    ) -> None:
        self.config = config or SimulationConfig()
        self.dispatch_policy = (
            BaselineDispatcher() if dispatch_policy is None else dispatch_policy
        )
        self.store_selection_policy = (
            BaselineRandomStorePolicy()
            if store_selection_policy is None
            else store_selection_policy
        )
        self.repositioning = repositioning
        self.demand_surge = demand_surge
        self.travel_model = (
            BengaluruTravelModel(road_factor=self.config.road_factor)
            if travel_model is None
            else travel_model
        )
        self.store_inventory_overrides = (
            {k: dict(v) for k, v in store_inventory_overrides.items()}
            if store_inventory_overrides
            else {}
        )
        self.disruption_target_store_id = disruption_target_store_id
        self.initial_inventory_multiplier = float(initial_inventory_multiplier)
        self.demand_forecaster = demand_forecaster
        self.sync_picking_with_dispatch = sync_picking_with_dispatch
        self.vrptw_dispatcher = vrptw_dispatcher
        self.rider_safety = rider_safety
        self.eta_engine = eta_engine
        self.sla_minutes = float(sla_minutes)
        self.disruption_recovery = disruption_recovery
        self._scheduled_injections = sorted(
            list(scheduled_injections),
            key=lambda s: float(s.at_time_minutes if s.at_time_minutes is not None else 0.0),
        )
        self._pending_injections: deque[DisruptionInjectionSpec] = deque()
        self._injection_lock = threading.Lock()
        self._external_injection_queue = external_injection_queue
        self._decision_log: list[DecisionLogEntry] = []
        self._injected_outage_ids: set[str] = set()
        self._eta_rng = random.Random(self.config.seed + 911)
        self._effective_speed_kmph = (
            self.rider_safety.effective_speed_kmph(
                self.config.rider_speed_kmph,
                self.config.weather_condition,
            )
            if self.rider_safety is not None
            else self.config.rider_speed_kmph
        )
        self._last_h3_forecasts: tuple[HexZoneForecast, ...] = ()
        self._vrptw_latencies_ms: list[float] = []
        self._batch_sizes: list[int] = []
        self._batch_pool: dict[str, dict[str, tuple[OrderState, float, object]]] = {}
        self._claimed_batch_order_ids: set[str] = set()
        self.dispatch_metrics = DispatchMetrics(
            allow_batching=vrptw_dispatcher is not None
        )
        self.env = simpy.Environment()
        self.rng = random.Random(self.config.seed)
        self.stores = self._create_stores()
        self.riders = self._create_riders()
        self.orders: list[OrderState] = []
        self.events: list[SimulationEvent] = []
        self.store_selection_decisions: list[StoreSelectionDecision] = []
        self._picker_resources: dict[str, simpy.Resource] = {
            store.id: simpy.Resource(self.env, capacity=store.picker_capacity)
            for store in self.stores
        }
        self._available_riders = list(self.riders)
        self._rider_waiters: list[simpy.Event] = []
        self.rider_availability: ManagedRiderPool | None = None
        if rider_disruption is not None:
            disruptions = create_rider_disruptions(
                self.riders,
                self.config.seed,
                rider_disruption,
                target_store_id=self.disruption_target_store_id,
            )
            self.rider_availability = ManagedRiderPool(
                self,
                self.riders,
                disruptions,
            )
            self._available_riders = self.rider_availability
        self._has_run = False

    def run(
        self,
        *,
        snapshot_observer: SnapshotObserver | None = None,
        snapshot_interval_minutes: float = 5.0,
    ) -> SimulationResult:
        if self._has_run:
            raise RuntimeError("A DigitalTwin instance can only be run once")
        if snapshot_observer is not None and (
            isinstance(snapshot_interval_minutes, bool)
            or not isinstance(snapshot_interval_minutes, (int, float))
            or not math.isfinite(snapshot_interval_minutes)
            or snapshot_interval_minutes <= 0
        ):
            raise ValueError(
                "snapshot_interval_minutes must be finite and greater than zero"
            )
        self._has_run = True

        sequence = 1
        event_cursor = 0
        assignment_cursor = 0

        def capture_snapshot() -> None:
            nonlocal sequence, event_cursor, assignment_cursor
            if snapshot_observer is None:
                return
            payload = self._build_snapshot_payload(
                sequence=sequence,
                event_cursor=event_cursor,
                assignment_cursor=assignment_cursor,
            )
            snapshot_observer(payload)
            sequence += 1
            event_cursor = len(self.events)
            assignment_cursor = len(self.dispatch_metrics.assignments)

        if snapshot_observer is not None:
            capture_snapshot()
        self.env.process(self._generate_orders())
        if self.repositioning is not None and self.repositioning.enabled:
            self.env.process(self._reposition_loop())
        if (
            self.disruption_recovery is not None
            or self._scheduled_injections
            or self._external_injection_queue is not None
        ):
            self.env.process(self._disruption_monitor_loop())
        if snapshot_observer is not None:
            self.env.process(
                self._capture_periodic_snapshots(
                    snapshot_interval_minutes,
                    capture_snapshot,
                )
            )
        self.env.run(until=self.config.duration_minutes)
        if self.demand_forecaster is not None:
            self._last_h3_forecasts = self._compute_h3_forecasts()
        if snapshot_observer is not None:
            capture_snapshot()
        return SimulationResult(
            config=self.config,
            stores=self.stores,
            riders=self.riders,
            orders=self.orders,
            events=self.events,
            dispatch_metrics=self.dispatch_metrics,
            store_selection_decisions=self.store_selection_decisions,
            repositioning_enabled=bool(
                self.repositioning is not None and self.repositioning.enabled
            ),
            h3_zones=tuple(cell.to_dict() for cell in self._last_h3_forecasts),
            vrptw_latencies_ms=tuple(self._vrptw_latencies_ms),
            batch_sizes=tuple(self._batch_sizes),
            rider_safety_summary=(
                self.rider_safety.summary() if self.rider_safety is not None else None
            ),
            eta_updates_count=(
                self.eta_engine.eta_update_count if self.eta_engine is not None else 0
            ),
            decision_log=tuple(entry.to_dict() for entry in self._decision_log),
        )

    def _capture_periodic_snapshots(
        self,
        interval_minutes: float,
        capture_snapshot: Callable[[], None],
    ):
        next_snapshot_time = interval_minutes
        while next_snapshot_time < self.config.duration_minutes:
            yield self.env.timeout(next_snapshot_time - self.env.now)
            capture_snapshot()
            next_snapshot_time += interval_minutes

    def _build_snapshot_payload(
        self,
        *,
        sequence: int,
        event_cursor: int,
        assignment_cursor: int,
    ) -> str:
        current_time = float(self.env.now)
        available_rider_ids = {rider.id for rider in self._available_riders}
        rider_availability = self.rider_availability
        riders: list[dict[str, object]] = []
        for rider in self.riders:
            position = rider.position
            travel_leg: dict[str, object] | None = None
            outage_active = (
                (
                    rider_availability is not None
                    and rider.id in rider_availability.unavailable_rider_ids
                )
                or rider.id in self._injected_outage_ids
            )
            return_pending = (
                rider_availability is not None
                and rider.id in rider_availability.return_pending_rider_ids
            )
            disruption = (
                rider_availability.disruptions.get(rider.id)
                if rider_availability is not None
                else None
            )
            if rider.status is RiderStatus.REPOSITIONING:
                current_position, remaining_leg_minutes = self._current_travel_leg(
                    rider,
                    current_time,
                )
                if rider.travel_leg_destination is None:
                    raise RuntimeError(
                        f"Repositioning rider {rider.id} has no destination"
                    )
                projected_available_at = current_time + remaining_leg_minutes
                projected_ending_position = rider.travel_leg_destination
            elif rider.status is not RiderStatus.AVAILABLE:
                position, remaining_minutes = self._current_travel_leg(
                    rider,
                    current_time,
                )
                started_at = rider.travel_leg_started_at_minutes
                origin = rider.travel_leg_origin
                destination = rider.travel_leg_destination
                if started_at is None or origin is None or destination is None:
                    if rider.status is RiderStatus.TO_PICKUP and rider.active_order_id is not None:
                        travel_leg = None
                    else:
                        raise RuntimeError(
                            f"Busy rider {rider.id} has no active travel leg"
                        )
                else:
                    elapsed_minutes = max(0.0, current_time - started_at)
                    total_leg_minutes = elapsed_minutes + remaining_minutes
                    progress = (
                        min(1.0, elapsed_minutes / total_leg_minutes)
                        if total_leg_minutes > 0
                        else 1.0
                    )
                    travel_leg = {
                        "start_position": [
                            round(origin[0], 6),
                            round(origin[1], 6),
                        ],
                        "end_position": [
                            round(destination[0], 6),
                            round(destination[1], 6),
                        ],
                        "progress": round(progress, 6),
                    }
            riders.append(
                {
                    "id": rider.id,
                    "position": [round(position[0], 6), round(position[1], 6)],
                    "state": rider.status.value,
                    "available": rider.id in available_rider_ids,
                    "outage_active": outage_active,
                    "return_pending": return_pending,
                    "scheduled_return_time_minutes": (
                        disruption.scheduled_end_minutes
                        if disruption is not None
                        and (outage_active or return_pending)
                        else None
                    ),
                    "active_order_id": rider.active_order_id,
                    "travel_leg": travel_leg,
                    **(
                        {
                            "repositioning_target_store_id": (
                                rider.repositioning_target_store_id
                            )
                        }
                        if rider.status is RiderStatus.REPOSITIONING
                        else {}
                    ),
                }
            )

        active_orders = [
            {
                "id": order.id,
                "state": order.status.value,
                "store_id": order.store_id,
                "customer_position": [
                    round(order.customer_position[0], 6),
                    round(order.customer_position[1], 6),
                ],
                "created_at_minutes": round(order.created_at, 6),
                "assigned_rider_id": order.assigned_rider_id,
            }
            for order in self.orders
            if order.status not in {OrderStatus.DELIVERED, OrderStatus.OUT_OF_STOCK}
        ]
        order_counts = {status.value: 0 for status in OrderStatus}
        for order in self.orders:
            order_counts[order.status.value] += 1

        stores: list[dict[str, object]] = []
        for store in self.stores:
            workload = self.picker_workload_snapshot(store.id)
            stores.append(
                {
                    "id": store.id,
                    "name": store.name,
                    "position": [
                        round(store.position[0], 6),
                        round(store.position[1], 6),
                    ],
                    "inventory": dict(sorted(store.inventory.items())),
                    "picker_workload": {
                        "capacity": workload.picker_capacity,
                        "active_work": [
                            {
                                "order_id": item.order_id,
                                "work_minutes": item.work_minutes,
                                "started_at_minutes": item.started_at_minutes,
                            }
                            for item in workload.active_work
                        ],
                        "queued_work": [
                            {
                                "order_id": item.order_id,
                                "work_minutes": item.work_minutes,
                            }
                            for item in workload.queued_work
                        ],
                    },
                }
            )

        new_assignments = [
            {
                "order_id": assignment.order_id,
                "rider_id": assignment.rider_id,
                "time_minutes": round(assignment.time_minutes, 6),
                "pickup_distance_km": round(assignment.pickup_distance_km, 4),
            }
            for assignment in self.dispatch_metrics.assignments[assignment_cursor:]
        ]
        new_assignment_explanations = [
            assignment.explanation
            for assignment in self.dispatch_metrics.assignments[assignment_cursor:]
            if assignment.explanation is not None
        ]
        new_events = [
            {
                "index": event_cursor + offset,
                "time_minutes": event.time_minutes,
                "entity_type": event.entity_type,
                "entity_id": event.entity_id,
                "event_type": event.event_type,
                "details": event.details,
            }
            for offset, event in enumerate(self.events[event_cursor:])
        ]
        snapshot = {
            "sequence": sequence,
            "simulation_time_minutes": round(current_time, 6),
            "riders": riders,
            "orders": active_orders,
            "order_counts": order_counts,
            "stores": stores,
            "assignments": new_assignments,
            "assignment_explanations": new_assignment_explanations,
            "assignment_cursor": len(self.dispatch_metrics.assignments),
            "events": new_events,
            "event_cursor": len(self.events),
            **(
                {
                    "repositioning": {
                        "enabled": True,
                        "count": sum(rider.repositioning_count for rider in self.riders),
                        "total_distance_km": round(
                            sum(
                                rider.repositioning_distance_km
                                for rider in self.riders
                            ),
                            4,
                        ),
                        "active_riders": [
                            {
                                "rider_id": rider.id,
                                "target_store_id": rider.repositioning_target_store_id,
                            }
                            for rider in self.riders
                            if rider.status is RiderStatus.REPOSITIONING
                        ],
                    }
                }
                if self.repositioning is not None and self.repositioning.enabled
                else {}
            ),
            **(
                {
                    "h3_zones": [
                        cell.to_dict() for cell in self._compute_h3_forecasts()
                    ]
                }
                if self.demand_forecaster is not None
                else {}
            ),
            "decision_log": [entry.to_dict() for entry in self._decision_log],
            "sla_risk_orders": self._build_sla_risk_snapshot(current_time),
            "store_loads": self._build_store_loads_snapshot(stores),
        }
        return json.dumps(snapshot, allow_nan=False, separators=(",", ":"))

    def _compute_h3_forecasts(self) -> tuple[HexZoneForecast, ...]:
        if self.demand_forecaster is None:
            return ()
        unavailable_ids = (
            self.rider_availability.unavailable_rider_ids
            if self.rider_availability is not None
            else set()
        )
        forecasts = self.demand_forecaster.forecast_network(
            current_time_minutes=float(self.env.now),
            duration_minutes=self.config.duration_minutes,
            stores=self.stores,
            orders=self.orders,
            riders=self.riders,
            unavailable_rider_ids=unavailable_ids,
            weather_condition=self.config.weather_condition,
        )
        self._last_h3_forecasts = forecasts
        return forecasts

    def inject_disruption(self, spec: DisruptionInjectionSpec) -> None:
        """Thread-safe enqueue of a live mid-run disruption event."""
        with self._injection_lock:
            self._pending_injections.append(spec)

    def _disruption_monitor_loop(self):
        scheduled = list(self._scheduled_injections)
        while float(self.env.now) < self.config.duration_minutes:
            now = float(self.env.now)
            due: list[DisruptionInjectionSpec] = []
            while scheduled and (
                scheduled[0].at_time_minutes is None
                or float(scheduled[0].at_time_minutes) <= now + 1e-6
            ):
                due.append(scheduled.pop(0))

            with self._injection_lock:
                while self._pending_injections:
                    due.append(self._pending_injections.popleft())

            if self._external_injection_queue is not None:
                while self._external_injection_queue:
                    raw = self._external_injection_queue.pop(0)
                    if isinstance(raw, DisruptionInjectionSpec):
                        due.append(raw)
                    elif isinstance(raw, dict):
                        due.append(DisruptionInjectionSpec(**raw))

            for spec in due:
                self._apply_disruption_spec(spec)

            step = 1.5
            if float(self.env.now) + step >= self.config.duration_minutes:
                return
            yield self.env.timeout(step)

    def _temporary_rider_outage(self, riders: Sequence[RiderState], duration_minutes: float):
        yield self.env.timeout(max(0.1, float(duration_minutes)))
        for rider in riders:
            self._injected_outage_ids.discard(rider.id)
            if rider.status is RiderStatus.AVAILABLE and rider not in self._available_riders:
                self._available_riders.append(rider)
        waiters = self._rider_waiters
        self._rider_waiters = []
        for waiter in waiters:
            if not waiter.triggered:
                waiter.succeed()

    def _apply_disruption_spec(self, spec: DisruptionInjectionSpec) -> DecisionLogEntry:
        now = float(self.env.now)
        zone_id = spec.zone_id or ("DS-02" if spec.event_type == "stockout" else "DS-01")
        if self.disruption_recovery is None:
            self.disruption_recovery = DisruptionRecoveryEngine(
                sla_minutes=self.sla_minutes,
                road_factor=self.config.road_factor,
            )

        self._record(
            "disruption",
            zone_id,
            "disruption_injected",
            f"type={spec.event_type}, duration={spec.duration_minutes:.1f}",
        )

        if spec.event_type in {"rain", "traffic"}:
            end_min = min(self.config.duration_minutes + 1.0, now + max(1.0, spec.duration_minutes))
            if end_min > now:
                new_window = TrafficWindow(
                    start_minutes=now,
                    end_minutes=end_min,
                    multiplier=max(1.05, float(spec.traffic_multiplier)),
                    condition=spec.event_type,
                )
                self.travel_model = BengaluruTravelModel(
                    road_factor=self.travel_model.road_factor,
                    traffic_windows=(*self.travel_model.traffic_windows, new_window),
                    osrm_base_url=self.travel_model.osrm_base_url,
                    osrm_timeout_seconds=self.travel_model.osrm_timeout_seconds,
                )
            if spec.event_type == "rain":
                self.config = replace(self.config, weather_condition="rain")
                self._effective_speed_kmph = (
                    self.rider_safety.effective_speed_kmph(
                        self.config.rider_speed_kmph,
                        "rain",
                    )
                    if self.rider_safety is not None
                    else min(self.config.rider_speed_kmph, 20.0)
                )
        elif spec.event_type == "stockout":
            target_store = next((s for s in self.stores if s.id == zone_id), self.stores[0])
            skus = spec.sku_ids or ("SKU-001", "SKU-002", "SKU-003")
            for sku in skus:
                if sku in target_store.inventory:
                    target_store.inventory[sku] = 0
            # Un-reserve queued orders not yet being picked that depended on depleted SKUs
            for order in self.orders:
                if (
                    order.store_id == target_store.id
                    and order.status in {OrderStatus.CREATED, OrderStatus.QUEUED}
                    and order.picking_started_at_minutes is None
                    and any(line.product_id in skus for line in order.lines)
                ):
                    order.inventory_reserved = False
        elif spec.event_type == "rider_shortage":
            zone_idle = [
                r
                for r in list(self._available_riders)
                if r.home_store_id == zone_id
                and r.status is RiderStatus.AVAILABLE
                and r.active_order_id is None
            ]
            if not zone_idle:
                zone_idle = [
                    r
                    for r in list(self._available_riders)
                    if r.status is RiderStatus.AVAILABLE and r.active_order_id is None
                ]
            drop_count = min(
                len(zone_idle),
                max(1, round(len(zone_idle) * float(spec.affected_fraction))) if zone_idle else 0,
            )
            selected = zone_idle[:drop_count]
            for rider in selected:
                if rider in self._available_riders:
                    self._available_riders.remove(rider)
                self._injected_outage_ids.add(rider.id)
            if selected:
                self.env.process(self._temporary_rider_outage(selected, spec.duration_minutes))

        picker_waits = {
            s.id: estimate_picker_wait(self.picker_workload_snapshot(s.id)).predicted_wait_minutes
            for s in self.stores
        }
        entry = self.disruption_recovery.recover_from_disruption(
            spec=spec,
            current_time_minutes=now,
            stores=self.stores,
            orders=self.orders,
            available_riders=tuple(self._available_riders),
            speed_kmph=self._effective_speed_kmph,
            traffic_multiplier=self.travel_model.traffic_multiplier_at(now),
            is_rain=self.config.weather_condition.lower() == "rain",
            eta_engine=self.eta_engine,
            picker_wait_by_store=picker_waits,
        )
        self._decision_log.append(entry)
        self._record(
            "disruption",
            entry.zone_id,
            "disruption_recovered",
            entry.banner,
        )
        return entry

    def _build_sla_risk_snapshot(self, current_time: float) -> list[dict[str, object]]:
        rows: list[tuple[float, dict[str, object]]] = []
        for order in self.orders:
            if order.status in {OrderStatus.DELIVERED, OrderStatus.OUT_OF_STOCK}:
                continue
            elapsed = max(0.0, current_time - order.created_at)
            remaining = self.sla_minutes - elapsed
            projected = order.promised_eta_minutes
            if remaining <= 5.0 or (projected is not None and projected > self.sla_minutes):
                risk = "critical"
            elif remaining <= 10.0:
                risk = "warning"
            else:
                risk = "ok"
            rows.append(
                (
                    remaining,
                    {
                        "order_id": order.id,
                        "store_id": order.store_id,
                        "state": order.status.value,
                        "assigned_rider_id": order.assigned_rider_id,
                        "elapsed_minutes": round(elapsed, 2),
                        "sla_minutes": round(self.sla_minutes, 1),
                        "remaining_sla_minutes": round(remaining, 2),
                        "projected_eta_minutes": (
                            round(projected, 2) if projected is not None else None
                        ),
                        "risk_level": risk,
                    },
                )
            )
        rows.sort(key=lambda item: item[0])
        return [item[1] for item in rows[:25]]

    def _build_store_loads_snapshot(
        self,
        stores_payload: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        short_names = {
            "DS-01": "St. A · Indiranagar",
            "DS-02": "St. B · Koramangala",
            "DS-03": "St. C · CBD",
        }
        result: list[dict[str, object]] = []
        for store_obj in stores_payload:
            store_id = str(store_obj["id"])
            workload = dict(store_obj["picker_workload"])  # type: ignore[arg-type]
            inv = dict(store_obj["inventory"])  # type: ignore[arg-type]
            capacity = max(1, int(workload["capacity"]))
            active = len(workload["active_work"])
            queued = len(workload["queued_work"])
            util_pct = round(min(100.0, ((active + queued) / capacity) * 100.0), 1)
            low_stock_skus = sum(1 for qty in inv.values() if int(qty) <= 2)
            total_units = sum(int(qty) for qty in inv.values())
            if low_stock_skus >= 2:
                status = "stock_alert"
            elif queued > 0:
                status = "overloaded"
            elif util_pct >= 65.0:
                status = "busy"
            else:
                status = "normal"
            result.append(
                {
                    "store_id": store_id,
                    "store_label": short_names.get(store_id, store_id),
                    "name": str(store_obj["name"]),
                    "active_pickers": active,
                    "picker_capacity": capacity,
                    "queued_orders": queued,
                    "utilization_pct": util_pct,
                    "low_stock_skus": low_stock_skus,
                    "total_inventory_units": total_units,
                    "status": status,
                }
            )
        return result

    def _create_stores(self) -> list[StoreState]:
        stores: list[StoreState] = []
        for store_id, name, position in STORE_DEFINITIONS:
            inventory = {
                product_id: int(round(self.rng.randint(18, 30) * self.initial_inventory_multiplier))
                for product_id in PRODUCT_CATALOG
            }
            if store_id in self.store_inventory_overrides:
                for sku, qty in self.store_inventory_overrides[store_id].items():
                    inventory[sku] = int(qty)
            stores.append(
                StoreState(
                    id=store_id,
                    name=name,
                    position=position,
                    inventory=inventory,
                    picker_capacity=self.config.pickers_per_store,
                )
            )
        return stores

    def _create_riders(self) -> list[RiderState]:
        stores_by_id = {store.id: store for store in self.stores}
        riders: list[RiderState] = []
        for index in range(self.config.rider_count):
            home_store = self.stores[index % len(self.stores)]
            riders.append(
                RiderState(
                    id=f"R-{index + 1:03d}",
                    home_store_id=home_store.id,
                    position=stores_by_id[home_store.id].position,
                )
            )
        return riders

    def _generate_orders(self):
        if self.config.arrival_rate_per_hour == 0:
            return
        rate_per_minute = self.config.arrival_rate_per_hour / 60
        while True:
            interarrival_minutes = self.rng.expovariate(rate_per_minute)
            if self.env.now + interarrival_minutes >= self.config.duration_minutes:
                return
            yield self.env.timeout(interarrival_minutes)
            order = self._new_order()
            self.orders.append(order)
            self._record("order", order.id, "created", f"store={order.store_id}")
            self._transition_order(order, OrderStatus.QUEUED)
            self.env.process(self._fulfil_order(order))

    def _new_order(self) -> OrderState:
        surge = self.demand_surge
        if (
            surge is not None
            and surge.enabled
            and surge.start_minutes <= self.env.now < surge.end_minutes
        ):
            target_store = next(
                (s for s in self.stores if s.id == surge.target_store_id),
                None,
            )
            if target_store is None:
                raise ValueError(f"Unknown surge target store {surge.target_store_id}")
            other_stores = [s for s in self.stores if s.id != surge.target_store_id]
            if not other_stores or self.rng.random() < surge.target_store_probability:
                store = target_store
            else:
                store = self.rng.choice(other_stores)
        else:
            store = self.rng.choice(self.stores)
        line_count = self.rng.randint(1, 3)
        product_ids = self.rng.sample(PRODUCT_CATALOG, line_count)
        lines = tuple(
            OrderLine(product_id=product_id, quantity=self.rng.randint(1, 2))
            for product_id in product_ids
        )
        latitude, longitude = store.position
        customer_position = (
            latitude + self.rng.uniform(-0.012, 0.012),
            longitude + self.rng.uniform(-0.012, 0.012),
        )
        naive_pick = calculate_pick_duration(lines)
        naive_travel = (
            self._distance_km(store.position, customer_position)
            / self.config.rider_speed_kmph
            * 60.0
        )
        promised_eta = naive_pick + naive_travel + 4.0
        return OrderState(
            id=f"ORD-{len(self.orders) + 1:05d}",
            store_id=store.id,
            customer_position=customer_position,
            lines=lines,
            created_at=float(self.env.now),
            promised_eta_minutes=promised_eta,
        )

    def _fulfil_order(self, order: OrderState):
        if not order.inventory_reserved:
            decision = self._select_and_reserve_store(order)
            self.store_selection_decisions.append(decision)
            rejection_summary = ",".join(
                f"{item.store_id}:{item.product_id}:{item.reason}"
                for item in decision.rejection_reasons
            )
            self._record(
                "store_selection",
                order.id,
                "selected",
                f"store={decision.selected_store_id}, rejections={rejection_summary}",
            )
            if decision.selected_store_id is None:
                self._transition_order(order, OrderStatus.OUT_OF_STOCK)
                return

        if order.store_id is None:
            raise RuntimeError(f"Order {order.id} has no selected store")
        store = next(store for store in self.stores if store.id == order.store_id)
        picker_resource = self._picker_resources[store.id]

        def _run_picking():
            order.picker_request_submitted = True
            with picker_resource.request() as request:
                yield request
                order.picker_request_submitted = False
                store.peak_picker_utilization = max(
                    store.peak_picker_utilization,
                    picker_resource.count,
                )
                self._transition_order(order, OrderStatus.PICKING)
                pick_store = next((s for s in self.stores if s.id == order.store_id), store)
                if not order.inventory_reserved:
                    reservation_rejections = self._reserve_order_inventory(order, pick_store)
                    if reservation_rejections:
                        self._record(
                            "inventory",
                            f"{pick_store.id}:{reservation_rejections[0].product_id}",
                            "rejected",
                            f"order={order.id}, reason={reservation_rejections[0].reason}",
                        )
                        self._transition_order(order, OrderStatus.OUT_OF_STOCK)
                        return False
                order.picking_started_at_minutes = float(self.env.now)
                raw_pick = calculate_pick_duration(order.lines)
                if self.eta_engine is not None:
                    raw_pick = max(0.5, raw_pick * self._eta_rng.uniform(0.90, 1.18))
                yield self.env.timeout(raw_pick)
            self._transition_order(order, OrderStatus.READY)
            return True

        picking_proc = None
        if (self.sync_picking_with_dispatch or self.vrptw_dispatcher is not None) and order.inventory_reserved:
            workload = self.picker_workload_snapshot(store.id)
            estimated_wait = estimate_picker_wait(workload).predicted_wait_minutes
            pick_duration = calculate_pick_duration(order.lines)
            estimated_ready_at = float(self.env.now) + estimated_wait + pick_duration
            if self.eta_engine is not None:
                traffic_mult = self.travel_model.traffic_multiplier_at(float(self.env.now))
                eligible_for_pickup = (
                    self.rider_safety.filter_eligible_riders(
                        self._available_riders,
                        current_time_minutes=float(self.env.now),
                    )
                    if self.rider_safety is not None
                    else tuple(self._available_riders)
                )
                est_pickup_min = (
                    min(
                        self._distance_km(r.position, store.position)
                        / self._effective_speed_kmph
                        * 60.0
                        * traffic_mult
                        for r in eligible_for_pickup
                    )
                    if eligible_for_pickup
                    else 2.2 * traffic_mult
                )
                delivery_min = self.travel_model.travel_time_minutes(
                    store.position,
                    order.customer_position,
                    self._effective_speed_kmph,
                    at_time_minutes=float(self.env.now),
                )
                checkout_eta = self.eta_engine.predict_checkout_eta(
                    ETAFeatures(
                        pick_duration_minutes=pick_duration,
                        store_picker_queue_wait_minutes=estimated_wait,
                        rider_queue_pressure=max(
                            0.0,
                            1.0 - len(self._available_riders) / max(1, len(self.riders)),
                        ),
                        pickup_travel_minutes=est_pickup_min,
                        delivery_travel_minutes=delivery_min,
                        traffic_multiplier=traffic_mult,
                        is_rain=self.config.weather_condition.lower() == "rain",
                    )
                )
                order.checkout_promised_eta_minutes = checkout_eta
                order.promised_eta_minutes = checkout_eta
            picking_proc = self.env.process(_run_picking())
            if self.vrptw_dispatcher is not None:
                store_pool = self._batch_pool.setdefault(store.id, {})
                store_pool[order.id] = (order, estimated_ready_at, picking_proc)
                # Brief rolling-horizon accumulation when picking still takes > 1 min
                if estimated_ready_at - float(self.env.now) > 1.2:
                    yield self.env.timeout(0.75)
                if order.id in self._claimed_batch_order_ids:
                    return
        else:
            picked = yield from _run_picking()
            if not picked:
                return

        if self.vrptw_dispatcher is not None:
            while True:
                if order.id in self._claimed_batch_order_ids:
                    return
                eligible = (
                    self.rider_safety.filter_eligible_riders(
                        self._available_riders,
                        current_time_minutes=float(self.env.now),
                    )
                    if self.rider_safety is not None
                    else tuple(self._available_riders)
                )
                if eligible:
                    break
                rider_available = self.env.event()
                self._rider_waiters.append(rider_available)
                yield rider_available
            if order.id in self._claimed_batch_order_ids:
                return

            now = float(self.env.now)
            store_pool = self._batch_pool.get(store.id, {})
            pool_candidates = [
                VRPTWOrderCandidate(
                    id=cand_order.id,
                    store_id=store.id,
                    store_position=store.position,
                    customer_position=cand_order.customer_position,
                    created_at=cand_order.created_at,
                    estimated_ready_at_minutes=cand_ready_at,
                )
                for cand_order, cand_ready_at, _ in store_pool.values()
                if cand_order.id not in self._claimed_batch_order_ids
            ]
            anchor_tuple = store_pool.get(order.id)
            anchor_ready_at = anchor_tuple[1] if anchor_tuple is not None else now
            anchor_cand = VRPTWOrderCandidate(
                id=order.id,
                store_id=store.id,
                store_position=store.position,
                customer_position=order.customer_position,
                created_at=order.created_at,
                estimated_ready_at_minutes=anchor_ready_at,
            )
            traffic_mult = self.travel_model.traffic_multiplier_at(now)
            plan = self.vrptw_dispatcher.plan_dispatch_batch(
                anchor_order=anchor_cand,
                store_pool_candidates=pool_candidates,
                available_riders=tuple(self._available_riders),
                current_time_minutes=now,
                speed_kmph=self._effective_speed_kmph,
                traffic_multiplier=traffic_mult,
                safety_guard=self.rider_safety,
            )
            if plan is None:
                raise RuntimeError("VRPTW dispatcher returned no plan with eligible riders")

            self._vrptw_latencies_ms.append(plan.solver_latency_ms)
            self._batch_sizes.append(len(plan.ordered_orders))
            rider = next(r for r in self._available_riders if r.id == plan.rider_id)
            batch_entries = []
            for stop in plan.ordered_orders:
                self._claimed_batch_order_ids.add(stop.id)
                entry = store_pool.pop(stop.id, None)
                stop_order = entry[0] if entry is not None else order
                stop_ready = entry[1] if entry is not None else now
                stop_proc = entry[2] if entry is not None else picking_proc
                batch_entries.append((stop_order, stop_ready, stop_proc))

            assignment_started_at = now
            pickup_distance_km = self._distance_km(rider.position, store.position)
            self._available_riders.remove(rider)
            rider.active_order_id = batch_entries[0][0].id
            for idx, (stop_order, stop_ready, _) in enumerate(batch_entries):
                stop_order.assigned_rider_id = rider.id
                self.dispatch_metrics.record_assignment(
                    stop_order.id,
                    rider.id,
                    assignment_started_at,
                    pickup_distance_km if idx == 0 else 0.0,
                    explanation={
                        "order_id": stop_order.id,
                        "selected_rider_id": rider.id,
                        "policy_name": f"vrptw_{plan.solver_backend}",
                        "reason_codes": [
                            f"batch_size_{len(batch_entries)}",
                            "sla_validated" if plan.sla_validated else "sla_best_effort",
                            *(["sla_split_reroute"] if plan.sla_split_applied else []),
                        ],
                        "summary": (
                            f"Rider {rider.id} assigned via {plan.solver_backend} "
                            f"(batch {idx + 1}/{len(batch_entries)}, "
                            f"solver {plan.solver_latency_ms:.2f}ms)."
                        ),
                        "pickup_distance_km": round(pickup_distance_km, 4),
                        "pickup_eta_minutes": round(
                            pickup_distance_km / self._effective_speed_kmph * 60.0 * traffic_mult,
                            2,
                        ),
                        "eligible_candidate_count": len(self._available_riders) + 1,
                        "unavailable_rider_counts": {},
                        "unavailable_riders": [],
                        "preferred_store_id": store.id,
                        "selected_store_id": store.id,
                        "store_reason_codes": ["inventory_validated"],
                        "selected_delivery_distance_km": round(
                            self._distance_km(store.position, stop_order.customer_position), 4
                        ),
                        "preferred_delivery_distance_km": round(
                            self._distance_km(store.position, stop_order.customer_position), 4
                        ),
                        "policy_details": {
                            "batch_size": len(batch_entries),
                            "stop_index": idx,
                            "solver_backend": plan.solver_backend,
                            "solver_latency_ms": plan.solver_latency_ms,
                        },
                    },
                )
                self._record(
                    "dispatch",
                    stop_order.id,
                    "assigned",
                    f"rider_id={rider.id}, batch_size={len(batch_entries)}, stop={idx + 1}",
                )

            self._transition_rider(rider, RiderStatus.TO_PICKUP)
            yield from self._move_rider(rider, store.position)
            for _, _, stop_proc in batch_entries:
                if stop_proc is not None and not getattr(stop_proc, "triggered", True):
                    yield stop_proc

            depart_time = float(self.env.now)
            depart_traffic = self.travel_model.traffic_multiplier_at(depart_time)
            cur_pos = store.position
            cumulative_leg_min = 0.0
            for stop_order, _, _ in batch_entries:
                self._transition_order(stop_order, OrderStatus.ASSIGNED)
                self._transition_order(stop_order, OrderStatus.IN_TRANSIT)
                leg_min = self.travel_model.travel_time_minutes(
                    cur_pos,
                    stop_order.customer_position,
                    self._effective_speed_kmph,
                    at_time_minutes=depart_time,
                )
                cumulative_leg_min += leg_min
                if self.eta_engine is not None:
                    stop_order.promised_eta_minutes = self.eta_engine.compute_live_eta_from_plan(
                        order_created_at=stop_order.created_at,
                        current_time_minutes=depart_time,
                        estimated_pick_ready_at=depart_time,
                        rider_arrival_at_store_minutes=depart_time,
                        route_leg_minutes_to_customer=cumulative_leg_min,
                        traffic_multiplier=depart_traffic,
                    )
                cur_pos = stop_order.customer_position

            self._transition_rider(rider, RiderStatus.DELIVERING)
            for stop_order, _, _ in batch_entries:
                rider.active_order_id = stop_order.id
                yield from self._move_rider(
                    rider,
                    stop_order.customer_position,
                    stochastic_jitter=self.eta_engine is not None,
                )
                stop_order.delivered_at = float(self.env.now)
                self._transition_order(stop_order, OrderStatus.DELIVERED)
                self.dispatch_metrics.record_delivery(
                    stop_order.id,
                    rider.id,
                    stop_order.created_at,
                    stop_order.delivered_at,
                )
                rider.deliveries_completed += 1

            trip_busy = float(self.env.now) - assignment_started_at
            rider.cumulative_busy_minutes += trip_busy
            rider.active_order_id = None
            self._transition_rider(rider, RiderStatus.AVAILABLE)
            if self.rider_safety is not None:
                break_min = self.rider_safety.record_completed_trip(
                    rider.id,
                    trip_busy,
                    float(self.env.now),
                )
                if break_min > 0:
                    self._record(
                        "rider",
                        rider.id,
                        "mandatory_break",
                        f"duration_minutes={break_min:.1f}",
                    )
                    yield self.env.timeout(break_min)
                    self.rider_safety.finish_break(rider.id)
            if rider not in self._available_riders:
                self._available_riders.append(rider)
            waiters = self._rider_waiters
            self._rider_waiters = []
            for waiter in waiters:
                if not waiter.triggered:
                    waiter.succeed()
            return

        while not self._available_riders:
            rider_available = self.env.event()
            self._rider_waiters.append(rider_available)
            yield rider_available

        available_riders = tuple(self._available_riders)
        context_selector = getattr(
            self.dispatch_policy,
            "select_rider_from_context",
            None,
        )
        observed_history_selector = getattr(
            self.dispatch_policy,
            "select_rider_from_context_with_history",
            None,
        )
        contextual_selector = getattr(
            self.dispatch_policy,
            "select_rider_with_context",
            None,
        )
        if callable(observed_history_selector):
            context = self._build_dispatch_context(order)
            observed_orders = tuple(
                ObservedOrderSnapshot(
                    id=known_order.id,
                    created_at=known_order.created_at,
                    customer_position=known_order.customer_position,
                )
                for known_order in self.orders
                if known_order.created_at <= context.current_time_minutes
            )
            selected_rider = observed_history_selector(context, observed_orders)
        elif callable(context_selector):
            context = self._build_dispatch_context(order)
            selected_rider = context_selector(context)
        elif callable(contextual_selector):
            selected_rider = contextual_selector(
                order_id=order.id,
                pickup_position=store.position,
                customer_position=order.customer_position,
                available_riders=available_riders,
                order_created_at=order.created_at,
                current_time_minutes=float(self.env.now),
                rider_speed_kmph=self.config.rider_speed_kmph,
            )
        else:
            selected_rider = self.dispatch_policy.select_rider(
                order.id,
                store.position,
                available_riders,
            )
        if selected_rider is None:
            raise RuntimeError("Dispatch policy did not select an available rider")
        rider = next(
            (
                available_rider
                for available_rider in self._available_riders
                if available_rider.id == selected_rider.id
            ),
            None,
        )
        if rider is None:
            raise ValueError("Dispatch policy selected a rider who is not available")
        assignment_started_at = float(self.env.now)
        pickup_distance_km = self._distance_km(rider.position, store.position)
        store_decision = next(
            (
                item
                for item in reversed(self.store_selection_decisions)
                if item.order_id == order.id
            ),
            None,
        )
        explanation = build_assignment_explanation(
            order_id=order.id,
            selected_rider_id=rider.id,
            pickup_position=store.position,
            pickup_distance_km=pickup_distance_km,
            rider_speed_kmph=self.config.rider_speed_kmph,
            dispatch_policy=self.dispatch_policy,
            available_riders=available_riders,
            all_riders=self.riders,
            rider_availability=self.rider_availability,
            store_decision=store_decision,
        )
        self._available_riders.remove(rider)
        order.assigned_rider_id = rider.id
        rider.active_order_id = order.id
        self.dispatch_metrics.record_assignment(
            order.id,
            rider.id,
            assignment_started_at,
            pickup_distance_km,
            explanation=explanation.to_dict(),
        )
        self._record(
            "dispatch",
            order.id,
            "assigned",
            f"rider_id={rider.id}, pickup_distance_km={pickup_distance_km:.4f}",
        )
        if self.sync_picking_with_dispatch:
            self._transition_rider(rider, RiderStatus.TO_PICKUP)
            pickup_position = store.position
            yield from self._move_rider(rider, pickup_position)
            if picking_proc is not None and not picking_proc.triggered:
                yield picking_proc
            self._transition_order(order, OrderStatus.ASSIGNED)
        else:
            self._transition_order(order, OrderStatus.ASSIGNED)
            self._transition_rider(rider, RiderStatus.TO_PICKUP)
            pickup_position = store.position
            yield from self._move_rider(rider, pickup_position)
        self._transition_rider(rider, RiderStatus.DELIVERING)
        self._transition_order(order, OrderStatus.IN_TRANSIT)
        yield from self._move_rider(rider, order.customer_position)

        order.delivered_at = float(self.env.now)
        self._transition_order(order, OrderStatus.DELIVERED)
        self.dispatch_metrics.record_delivery(
            order.id,
            rider.id,
            order.created_at,
            order.delivered_at,
        )
        rider.cumulative_busy_minutes += order.delivered_at - assignment_started_at
        rider.deliveries_completed += 1
        rider.active_order_id = None
        self._transition_rider(rider, RiderStatus.AVAILABLE)
        self._available_riders.append(rider)
        waiters = self._rider_waiters
        self._rider_waiters = []
        for waiter in waiters:
            if not waiter.triggered:
                waiter.succeed()

    def _reserve_order_inventory(
        self,
        order: OrderState,
        store: StoreState,
    ) -> tuple[InventoryRejection, ...]:
        rejections = reserve_inventory(store, order.lines)
        if rejections:
            return rejections

        order.inventory_reserved = True
        requested_quantities: dict[str, int] = {}
        for line in order.lines:
            requested_quantities[line.product_id] = (
                requested_quantities.get(line.product_id, 0) + line.quantity
            )
        for product_id, quantity in sorted(requested_quantities.items()):
            self._record(
                "inventory",
                f"{store.id}:{product_id}",
                "reserved",
                f"order={order.id}, quantity={quantity}",
            )
        return ()

    def picker_workload_snapshot(self, store_id: str) -> PickerWorkloadSnapshot:
        store = next((candidate for candidate in self.stores if candidate.id == store_id), None)
        if store is None:
            raise ValueError(f"Unknown store {store_id}")

        current_time = float(self.env.now)
        active_work: list[PickerWorkItemSnapshot] = []
        queued_work: list[PickerWorkItemSnapshot] = []
        for order in self.orders:
            if order.store_id != store_id or order.created_at > current_time:
                continue
            if order.status is OrderStatus.PICKING:
                if order.picking_started_at_minutes is None:
                    raise RuntimeError(
                        f"Picking order {order.id} has no picker start time"
                    )
                active_work.append(
                    PickerWorkItemSnapshot(
                        order_id=order.id,
                        work_minutes=calculate_pick_duration(order.lines),
                        started_at_minutes=order.picking_started_at_minutes,
                    )
                )
            elif (
                order.status is OrderStatus.QUEUED
                and order.picker_request_submitted
            ):
                queued_work.append(
                    PickerWorkItemSnapshot(
                        order_id=order.id,
                        work_minutes=(
                            calculate_pick_duration(order.lines)
                            if order.inventory_reserved
                            else 0.0
                        ),
                    )
                )

        return PickerWorkloadSnapshot(
            store_id=store.id,
            current_time_minutes=current_time,
            picker_capacity=store.picker_capacity,
            active_work=tuple(active_work),
            queued_work=tuple(queued_work),
        )

    def _select_and_reserve_store(
        self,
        order: OrderState,
    ) -> StoreSelectionDecision:
        preferred_store_id = order.store_id
        picker_workloads = tuple(
            self.picker_workload_snapshot(store.id) for store in self.stores
        )
        context = self._build_store_selection_context(order, picker_workloads)
        selection = self.store_selection_policy.select_store(
            order,
            self.stores,
            picker_workloads=picker_workloads,
            rider_speed_kmph=self.config.rider_speed_kmph,
            context=context,
        )
        rejection_reasons = list(selection.rejection_reasons)
        selected_store_id = selection.selected_store_id
        stores_by_id = {store.id: store for store in self.stores}

        if selected_store_id is not None:
            store = stores_by_id.get(selected_store_id)
            if store is None:
                raise ValueError(
                    f"Store-selection policy returned unknown store {selected_store_id}"
                )
            reservation_rejections = self._reserve_order_inventory(order, store)
            rejection_reasons.extend(reservation_rejections)
            if reservation_rejections and not selection.defer_inventory_rejection:
                selected_store_id = None

        preferred_store = (
            stores_by_id.get(preferred_store_id)
            if preferred_store_id is not None
            else None
        )
        selected_store = (
            stores_by_id.get(selected_store_id)
            if selected_store_id is not None
            else None
        )
        preferred_delivery_distance_km = (
            haversine_distance_km(preferred_store.position, order.customer_position)
            if preferred_store is not None
            else None
        )
        selected_delivery_distance_km = (
            haversine_distance_km(selected_store.position, order.customer_position)
            if selected_store is not None
            else None
        )

        order.store_id = selected_store_id
        return StoreSelectionDecision(
            order_id=order.id,
            time_minutes=float(self.env.now),
            policy_name=self.store_selection_policy.name,
            selected_store_id=selected_store_id,
            rejection_reasons=tuple(rejection_reasons),
            candidates=selection.candidates,
            preferred_store_id=preferred_store_id,
            selected_delivery_distance_km=selected_delivery_distance_km,
            preferred_delivery_distance_km=preferred_delivery_distance_km,
        )

    def _build_store_selection_context(
        self,
        order: OrderState,
        picker_workloads: tuple[PickerWorkloadSnapshot, ...],
    ) -> StoreSelectionContext:
        current_time = float(self.env.now)
        store_locations = tuple(
            StoreLocation(id=store.id, name=store.name, position=store.position)
            for store in self.stores
        )
        store_locations_by_id = {
            store.id: store for store in store_locations
        }
        rider_snapshots = self._build_rider_snapshots(
            current_time,
            store_locations_by_id,
        )
        available_riders = tuple(
            rider_snapshots[rider.id] for rider in self._available_riders
        )
        return StoreSelectionContext(
            current_time_minutes=current_time,
            order=StoreSelectionOrderSnapshot(
                id=order.id,
                created_at=order.created_at,
                customer_position=order.customer_position,
                lines=tuple(
                    OrderLineSnapshot(line.product_id, line.quantity)
                    for line in order.lines
                ),
                status=order.status.value,
            ),
            candidate_stores=tuple(
                CandidateStoreSnapshot(
                    id=store.id,
                    name=store.name,
                    position=store.position,
                    inventory=tuple(sorted(store.inventory.items())),
                    picker_capacity=store.picker_capacity,
                )
                for store in self.stores
            ),
            picker_workloads=picker_workloads,
            available_riders=available_riders,
            riders=tuple(rider_snapshots[rider.id] for rider in self.riders),
            rider_speed_kmph=self.config.rider_speed_kmph,
        )

    def _build_dispatch_context(self, order: OrderState) -> DispatchContext:
        current_time = float(self.env.now)
        stores = tuple(
            StoreLocation(id=store.id, name=store.name, position=store.position)
            for store in self.stores
        )
        stores_by_id = {store.id: store for store in stores}
        rider_snapshots = self._build_rider_snapshots(current_time, stores_by_id)

        sla_minutes = float(
            getattr(self.dispatch_policy, "sla_minutes", DEFAULT_SLA_MINUTES)
        )
        if order.store_id is None:
            raise RuntimeError(f"Ready order {order.id} has no selected store")
        ready_order = ReadyOrderSnapshot(
            id=order.id,
            created_at=order.created_at,
            store=stores_by_id[order.store_id],
            customer_position=order.customer_position,
            lines=tuple(
                OrderLineSnapshot(line.product_id, line.quantity)
                for line in order.lines
            ),
            status=order.status.value,
        )
        return DispatchContext(
            current_time_minutes=current_time,
            ready_order=ready_order,
            available_riders=tuple(
                rider_snapshots[rider.id] for rider in self._available_riders
            ),
            riders=tuple(rider_snapshots[rider.id] for rider in self.riders),
            stores=stores,
            rider_speed_kmph=self.config.rider_speed_kmph,
            sla_minutes=sla_minutes,
        )

    def _build_rider_snapshots(
        self,
        current_time: float,
        stores_by_id: dict[str, StoreLocation],
    ) -> dict[str, RiderSnapshot]:
        orders_by_id = {known_order.id: known_order for known_order in self.orders}
        rider_snapshots: dict[str, RiderSnapshot] = {}

        for rider in self.riders:
            projected_available_at = current_time
            current_position = rider.position
            projected_ending_position = current_position
            active_busy_minutes = 0.0

            if rider.status is RiderStatus.REPOSITIONING:
                current_position, remaining_leg_minutes = self._current_travel_leg(
                    rider,
                    current_time,
                )
                if rider.travel_leg_destination is None:
                    raise RuntimeError(
                        f"Repositioning rider {rider.id} has no destination"
                    )
                projected_available_at = current_time + remaining_leg_minutes
                projected_ending_position = rider.travel_leg_destination
            elif rider.status is not RiderStatus.AVAILABLE:
                if rider.active_order_id is None:
                    raise RuntimeError(
                        f"Busy rider {rider.id} has no active order"
                    )
                active_order = orders_by_id.get(rider.active_order_id)
                if active_order is None:
                    raise RuntimeError(
                        f"Active order {rider.active_order_id} is unavailable"
                    )
                assignment_started_at = (
                    self.dispatch_metrics.active_assignment_start_time(rider.id)
                )
                if assignment_started_at is None:
                    raise RuntimeError(
                        f"Busy rider {rider.id} has no active assignment timestamp"
                    )

                if active_order.store_id is None:
                    raise RuntimeError(
                        f"Active order {active_order.id} has no selected store"
                    )
                store_position = stores_by_id[active_order.store_id].position
                current_position, remaining_leg_minutes = self._current_travel_leg(
                    rider,
                    current_time,
                )
                if rider.status is RiderStatus.TO_PICKUP:
                    if (
                        rider.travel_leg_destination is not None
                        and rider.travel_leg_destination != store_position
                    ):
                        raise RuntimeError(
                            f"Rider {rider.id} is travelling to an unexpected pickup location"
                        )
                    if rider.travel_leg_destination is None and rider.position != store_position:
                        raise RuntimeError(
                            f"Rider {rider.id} is travelling to an unexpected pickup location"
                        )
                    remaining_travel_minutes = remaining_leg_minutes + (
                        self._distance_km(
                            store_position,
                            active_order.customer_position,
                        )
                        / self.config.rider_speed_kmph
                        * 60
                    )
                elif rider.status is RiderStatus.DELIVERING:
                    if rider.travel_leg_destination != active_order.customer_position:
                        raise RuntimeError(
                            f"Rider {rider.id} is travelling to an unexpected customer location"
                        )
                    remaining_travel_minutes = remaining_leg_minutes
                else:
                    raise RuntimeError(f"Unsupported rider status: {rider.status}")

                active_busy_minutes = max(
                    0.0,
                    current_time - assignment_started_at,
                )
                projected_available_at += remaining_travel_minutes
                projected_ending_position = active_order.customer_position
            elif (
                rider.active_order_id is not None
                or rider.travel_leg_origin is not None
                or rider.travel_leg_destination is not None
                or rider.travel_leg_started_at_minutes is not None
            ):
                raise RuntimeError(
                    f"Available rider {rider.id} still has active work"
                )

            rider_snapshots[rider.id] = RiderSnapshot(
                id=rider.id,
                position=current_position,
                status=rider.status.value,
                active_order_id=rider.active_order_id,
                cumulative_busy_minutes=rider.cumulative_busy_minutes,
                active_busy_minutes=active_busy_minutes,
                projected_available_at_minutes=projected_available_at,
                projected_ending_position=projected_ending_position,
            )

        return rider_snapshots

    def _move_rider(
        self,
        rider: RiderState,
        destination: Position,
        *,
        count_towards_delivery_distance: bool = True,
        stochastic_jitter: bool = False,
    ):
        origin = rider.position
        started_at = float(self.env.now)
        distance_km = self._distance_km(origin, destination)
        travel_minutes = self.travel_model.travel_time_minutes(
            origin,
            destination,
            self._effective_speed_kmph,
            at_time_minutes=started_at,
        )
        if stochastic_jitter:
            travel_minutes = max(
                0.5,
                travel_minutes * self._eta_rng.uniform(0.92, 1.15)
                + self._eta_rng.uniform(0.25, 0.90),
            )
        rider.travel_leg_origin = origin
        rider.travel_leg_destination = destination
        rider.travel_leg_started_at_minutes = started_at
        rider.travel_leg_duration_minutes = travel_minutes
        yield self.env.timeout(travel_minutes)
        if count_towards_delivery_distance:
            rider.distance_travelled_km += distance_km
            self.dispatch_metrics.record_distance(distance_km)
        else:
            rider.repositioning_distance_km += distance_km
        rider.position = destination
        rider.travel_leg_origin = None
        rider.travel_leg_destination = None
        rider.travel_leg_started_at_minutes = None
        rider.travel_leg_duration_minutes = None
        self._record(
            "rider",
            rider.id,
            "moved",
            f"distance_km={distance_km:.4f}",
        )

    def _reposition_loop(self):
        config = self.repositioning
        if config is None or not config.enabled:
            return
        while True:
            next_check = self.env.now + config.check_interval_minutes
            if next_check >= self.config.duration_minutes:
                return
            yield self.env.timeout(config.check_interval_minutes)
            self._schedule_repositioning_step(config)

    def _schedule_repositioning_step(self, config: RepositioningConfig) -> None:
        current_time = float(self.env.now)
        stores_by_id = {store.id: store for store in self.stores}
        orders_by_id = {order.id: order for order in self.orders}
        rider_availability = self.rider_availability
        unavailable_ids = (
            rider_availability.unavailable_rider_ids
            if rider_availability is not None
            else set()
        )
        return_pending_ids = (
            rider_availability.return_pending_rider_ids
            if rider_availability is not None
            else set()
        )

        available_ids = {rider.id for rider in self._available_riders}
        eligible_idle_riders = [
            rider
            for rider in self.riders
            if rider.id in available_ids
            and rider.status is RiderStatus.AVAILABLE
            and rider.active_order_id is None
            and rider.id not in unavailable_ids
            and rider.id not in return_pending_ids
            and (
                rider.last_repositioned_at_minutes is None
                or current_time - rider.last_repositioned_at_minutes
                >= config.cooldown_minutes
            )
        ]
        if not eligible_idle_riders:
            return

        in_flight_by_store: dict[str, int] = {store.id: 0 for store in self.stores}
        to_pickup_by_store: dict[str, int] = {store.id: 0 for store in self.stores}
        for rider in self.riders:
            if (
                rider.status is RiderStatus.REPOSITIONING
                and rider.repositioning_target_store_id in in_flight_by_store
            ):
                in_flight_by_store[rider.repositioning_target_store_id] += 1
            elif rider.status is RiderStatus.TO_PICKUP and rider.active_order_id:
                active_order = orders_by_id.get(rider.active_order_id)
                if active_order and active_order.store_id in to_pickup_by_store:
                    to_pickup_by_store[active_order.store_id] += 1

        if self.demand_forecaster is not None:
            forecasts = self._compute_h3_forecasts()
            assessments = score_predictive_h3_repositioning_needs(
                current_time_minutes=current_time,
                stores=self.stores,
                orders=self.orders,
                hex_forecasts=forecasts,
                available_idle_positions=[rider.position for rider in eligible_idle_riders],
                in_flight_by_store=in_flight_by_store,
                to_pickup_by_store=to_pickup_by_store,
                config=config,
            )
        else:
            assessments = score_store_repositioning_needs(
                current_time_minutes=current_time,
                stores=self.stores,
                orders=self.orders,
                store_positions={s.id: s.position for s in self.stores},
                available_idle_positions=[rider.position for rider in eligible_idle_riders],
                in_flight_by_store=in_flight_by_store,
                to_pickup_by_store=to_pickup_by_store,
                config=config,
            )
        if not assessments:
            return

        deficit_store_ids = {
            item.store_id
            for item in assessments
            if item.deficit > config.min_deficit
            and item.surge_ratio >= config.min_surge_ratio
            and item.usable_sku_fraction > 0
        }
        protected_origin_store_ids = (
            {
                item.store_id
                for item in assessments
                if item.usable_sku_fraction > 0 and item.deficit > -0.5
            }
            if config.cost_aware
            else deficit_store_ids
        )
        remaining_candidates = [
            rider
            for rider in eligible_idle_riders
            if not any(
                self._distance_km(rider.position, stores_by_id[store_id].position)
                <= config.supply_radius_km
                for store_id in protected_origin_store_ids
            )
        ]
        if not remaining_candidates:
            return

        ranked_stores = sorted(
            (
                item
                for item in assessments
                if item.deficit > config.min_deficit
                and item.surge_ratio >= config.min_surge_ratio
                and item.usable_sku_fraction > 0
            ),
            key=lambda item: (-item.deficit, item.store_id),
        )
        moves_launched = 0
        for assessment in ranked_stores:
            if not remaining_candidates:
                break
            if (
                config.max_moves_per_interval is not None
                and moves_launched >= config.max_moves_per_interval
            ):
                break
            if in_flight_by_store[assessment.store_id] >= config.max_in_flight_per_store:
                continue
            target_store = stores_by_id[assessment.store_id]
            best_rider = min(
                remaining_candidates,
                key=lambda rider: (
                    self._distance_km(rider.position, target_store.position),
                    rider.id,
                ),
            )
            distance_km = self._distance_km(best_rider.position, target_store.position)
            travel_minutes = distance_km / self.config.rider_speed_kmph * 60
            if travel_minutes < config.min_eta_improvement_minutes:
                continue
            if current_time + travel_minutes >= self.config.duration_minutes:
                continue
            if config.cost_aware:
                expected_orders_horizon = min(
                    2.0,
                    (assessment.short_rate_per_hour / 60.0) * config.cooldown_minutes,
                )
                expected_savings = expected_orders_horizon * travel_minutes
                net_benefit = (
                    expected_savings - config.repositioning_cost_weight * travel_minutes
                )
                if net_benefit < config.min_net_benefit_minutes:
                    continue

            remaining_candidates.remove(best_rider)
            in_flight_by_store[target_store.id] += 1
            moves_launched += 1
            self.env.process(self._reposition_rider(best_rider, target_store))

    def _reposition_rider(self, rider: RiderState, target_store: StoreState):
        if rider in self._available_riders:
            self._available_riders.remove(rider)
        started_at = float(self.env.now)
        distance_km = self._distance_km(rider.position, target_store.position)
        travel_minutes = distance_km / self.config.rider_speed_kmph * 60
        rider.repositioning_target_store_id = target_store.id
        rider.repositioning_started_at_minutes = started_at
        rider.repositioning_expected_arrival_minutes = started_at + travel_minutes
        self._transition_rider(rider, RiderStatus.REPOSITIONING)
        self._record(
            "rider",
            rider.id,
            "reposition_started",
            f"target_store={target_store.id}, distance_km={distance_km:.4f}",
        )

        yield from self._move_rider(
            rider,
            target_store.position,
            count_towards_delivery_distance=False,
        )

        rider.repositioning_count += 1
        rider.last_repositioned_at_minutes = float(self.env.now)
        rider.repositioning_target_store_id = None
        rider.repositioning_started_at_minutes = None
        rider.repositioning_expected_arrival_minutes = None
        self._transition_rider(rider, RiderStatus.AVAILABLE)
        self._record(
            "rider",
            rider.id,
            "repositioned",
            f"target_store={target_store.id}, distance_km={distance_km:.4f}",
        )
        self._available_riders.append(rider)
        if rider in self._available_riders:
            waiters = self._rider_waiters
            self._rider_waiters = []
            for waiter in waiters:
                if not waiter.triggered:
                    waiter.succeed()

    def _current_travel_leg(
        self,
        rider: RiderState,
        current_time: float,
    ) -> tuple[Position, float]:
        origin = rider.travel_leg_origin
        destination = rider.travel_leg_destination
        started_at = rider.travel_leg_started_at_minutes
        if origin is None or destination is None or started_at is None:
            if rider.status is RiderStatus.TO_PICKUP and rider.active_order_id is not None:
                return rider.position, 0.0
            raise RuntimeError(f"Busy rider {rider.id} has no active travel leg")
        if started_at > current_time:
            raise RuntimeError(f"Rider {rider.id} travel leg starts in the future")

        leg_duration_minutes = (
            rider.travel_leg_duration_minutes
            if rider.travel_leg_duration_minutes is not None
            else (
                self._distance_km(origin, destination)
                / self._effective_speed_kmph
                * 60
            )
        )
        elapsed_minutes = max(0.0, current_time - started_at)
        remaining_minutes = max(0.0, leg_duration_minutes - elapsed_minutes)
        progress = (
            min(1.0, elapsed_minutes / leg_duration_minutes)
            if leg_duration_minutes > 0
            else 1.0
        )
        current_position = (
            origin[0] + (destination[0] - origin[0]) * progress,
            origin[1] + (destination[1] - origin[1]) * progress,
        )
        return current_position, remaining_minutes

    def _distance_km(self, start: Position, end: Position) -> float:
        return self.travel_model.distance_km(start, end)

    def _transition_order(self, order: OrderState, new_status: OrderStatus) -> None:
        if new_status not in ORDER_TRANSITIONS.get(order.status, set()):
            raise ValueError(f"Invalid order transition: {order.status.value} -> {new_status.value}")
        old_status = order.status
        order.status = new_status
        self._record(
            "order",
            order.id,
            "state_changed",
            f"{old_status.value}->{new_status.value}",
        )

    def _transition_rider(self, rider: RiderState, new_status: RiderStatus) -> None:
        if new_status not in RIDER_TRANSITIONS.get(rider.status, set()):
            raise ValueError(f"Invalid rider transition: {rider.status.value} -> {new_status.value}")
        old_status = rider.status
        rider.status = new_status
        self._record(
            "rider",
            rider.id,
            "state_changed",
            f"{old_status.value}->{new_status.value}",
        )

    def _record(self, entity_type: str, entity_id: str, event_type: str, details: str) -> None:
        self.events.append(
            SimulationEvent(
                time_minutes=round(float(self.env.now), 6),
                entity_type=entity_type,
                entity_id=entity_id,
                event_type=event_type,
                details=details,
            )
        )


def run_simulation(config: SimulationConfig | None = None) -> SimulationResult:
    return DigitalTwin(config).run()
