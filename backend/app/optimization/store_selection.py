from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, MutableMapping, Protocol, Sequence

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import (
    CandidateStoreSnapshot,
    StoreSelectionContext,
)

if TYPE_CHECKING:
    from app.simulation.picker_workload import PickerWorkloadSnapshot


class OrderLineDemand(Protocol):
    product_id: str
    quantity: int


class StoreInventory(Protocol):
    id: str
    inventory: MutableMapping[str, int]
    position: tuple[float, float]
    picker_capacity: int


class StoreSelectionOrder(Protocol):
    id: str
    store_id: str | None
    lines: Sequence[OrderLineDemand]
    customer_position: tuple[float, float]


@dataclass(frozen=True)
class InventoryRejection:
    store_id: str
    product_id: str
    requested_quantity: int
    available_quantity: int | None
    reason: Literal["missing_sku", "insufficient_quantity"]


@dataclass(frozen=True)
class StoreSelectionResult:
    selected_store_id: str | None
    rejection_reasons: tuple[InventoryRejection, ...] = ()
    defer_inventory_rejection: bool = False
    candidates: tuple["StoreSelectionCandidate", ...] = ()


@dataclass(frozen=True)
class StoreSelectionCandidate:
    store_id: str
    feasible: bool
    estimated_picker_wait_minutes: float | None
    estimated_fulfillment_time_minutes: float | None
    selection_reason: str
    rejection_reasons: tuple[InventoryRejection, ...] = ()
    estimated_rider_response_minutes: float | None = None
    preferred_rider_id: str | None = None


@dataclass(frozen=True)
class StoreSelectionDecision:
    order_id: str
    time_minutes: float
    policy_name: str
    selected_store_id: str | None
    rejection_reasons: tuple[InventoryRejection, ...]
    candidates: tuple[StoreSelectionCandidate, ...]
    preferred_store_id: str | None = None
    selected_delivery_distance_km: float | None = None
    preferred_delivery_distance_km: float | None = None


class StoreSelectionPolicy(Protocol):
    name: str

    def select_store(
        self,
        order: StoreSelectionOrder,
        stores: Sequence[StoreInventory],
        *,
        picker_workloads: Sequence[PickerWorkloadSnapshot],
        rider_speed_kmph: float,
        context: StoreSelectionContext | None = None,
    ) -> StoreSelectionResult: ...


class BaselineRandomStorePolicy:
    """Keep the random store already drawn by legacy order generation."""

    name = "baseline_random"

    def select_store(
        self,
        order: StoreSelectionOrder,
        stores: Sequence[StoreInventory],
        *,
        picker_workloads: Sequence[PickerWorkloadSnapshot],
        rider_speed_kmph: float,
        context: StoreSelectionContext | None = None,
    ) -> StoreSelectionResult:
        from app.simulation.picker_workload import (
            calculate_pick_duration,
            estimate_picker_wait,
        )

        selected_store = next(
            (store for store in stores if store.id == order.store_id),
            None,
        )
        rejections = (
            inventory_rejections(selected_store, order.lines)
            if selected_store is not None
            else ()
        )
        workload_by_store = {
            snapshot.store_id: snapshot for snapshot in picker_workloads
        }
        selected_workload = (
            workload_by_store.get(selected_store.id)
            if selected_store is not None
            else None
        )
        estimated_wait = (
            estimate_picker_wait(selected_workload).predicted_wait_minutes
            if selected_workload is not None
            else None
        )
        estimated_fulfillment = None
        if (
            selected_store is not None
            and not rejections
            and estimated_wait is not None
        ):
            delivery_distance_km = haversine_distance_km(
                selected_store.position,
                order.customer_position,
            )
            estimated_fulfillment = (
                estimated_wait
                + calculate_pick_duration(order.lines)
                + delivery_distance_km / rider_speed_kmph * 60
            )
        candidates = (
            (
                StoreSelectionCandidate(
                    store_id=selected_store.id,
                    feasible=not rejections,
                    estimated_picker_wait_minutes=estimated_wait,
                    estimated_fulfillment_time_minutes=estimated_fulfillment,
                    selection_reason=(
                        "baseline_random_store_choice"
                        if not rejections
                        else "baseline_random_store_infeasible"
                    ),
                    rejection_reasons=rejections,
                ),
            )
            if selected_store is not None
            else ()
        )
        return StoreSelectionResult(
            selected_store_id=order.store_id,
            defer_inventory_rejection=True,
            candidates=candidates,
        )


class NearestStoreBaselinePolicy:
    """Conventional reactive baseline: always routes to the nearest store, ignoring stock and deadlines."""

    name = "nearest_store_baseline"

    def select_store(
        self,
        order: StoreSelectionOrder,
        stores: Sequence[StoreInventory],
        *,
        picker_workloads: Sequence[PickerWorkloadSnapshot],
        rider_speed_kmph: float,
        context: StoreSelectionContext | None = None,
    ) -> StoreSelectionResult:
        del context
        from app.simulation.picker_workload import (
            calculate_pick_duration,
            estimate_picker_wait,
        )

        if not stores:
            return StoreSelectionResult(selected_store_id=None)

        nearest_store = min(
            stores,
            key=lambda store: (
                haversine_distance_km(store.position, order.customer_position),
                store.id,
            ),
        )
        rejections = inventory_rejections(nearest_store, order.lines)
        workload_by_store = {
            snapshot.store_id: snapshot for snapshot in picker_workloads
        }
        selected_workload = workload_by_store.get(nearest_store.id)
        estimated_wait = (
            estimate_picker_wait(selected_workload).predicted_wait_minutes
            if selected_workload is not None
            else None
        )
        estimated_fulfillment = None
        if not rejections and estimated_wait is not None:
            delivery_distance_km = haversine_distance_km(
                nearest_store.position,
                order.customer_position,
            )
            estimated_fulfillment = (
                estimated_wait
                + calculate_pick_duration(order.lines)
                + delivery_distance_km / rider_speed_kmph * 60
            )
        candidate = StoreSelectionCandidate(
            store_id=nearest_store.id,
            feasible=not rejections,
            estimated_picker_wait_minutes=estimated_wait,
            estimated_fulfillment_time_minutes=estimated_fulfillment,
            selection_reason=(
                "nearest_store_baseline"
                if not rejections
                else "nearest_store_baseline_infeasible"
            ),
            rejection_reasons=rejections,
        )
        return StoreSelectionResult(
            selected_store_id=nearest_store.id,
            defer_inventory_rejection=True,
            candidates=(candidate,),
        )


class InventoryAwareStoreSelectionPolicy:
    name = "inventory_aware"

    def select_store(
        self,
        order: StoreSelectionOrder,
        stores: Sequence[StoreInventory],
        *,
        picker_workloads: Sequence[PickerWorkloadSnapshot],
        rider_speed_kmph: float,
        context: StoreSelectionContext | None = None,
    ) -> StoreSelectionResult:
        from app.simulation.picker_workload import (
            calculate_pick_duration,
            estimate_picker_wait,
        )

        if not math.isfinite(rider_speed_kmph) or rider_speed_kmph <= 0:
            raise ValueError("rider_speed_kmph must be finite and greater than zero")
        workloads_by_store = {
            snapshot.store_id: snapshot for snapshot in picker_workloads
        }
        if len(workloads_by_store) != len(picker_workloads):
            raise ValueError("Picker workload snapshots must have unique store IDs")
        missing_workloads = {
            store.id for store in stores
        } - workloads_by_store.keys()
        if missing_workloads:
            raise ValueError(
                "Missing picker workload snapshots for stores: "
                + ", ".join(sorted(missing_workloads))
            )

        pick_minutes = calculate_pick_duration(order.lines)
        candidate_data: list[
            tuple[StoreInventory, bool, float, float | None, tuple[InventoryRejection, ...]]
        ] = []
        for store in sorted(stores, key=lambda candidate: candidate.id):
            store_rejections = inventory_rejections(store, order.lines)
            picker_wait = estimate_picker_wait(
                workloads_by_store[store.id]
            ).predicted_wait_minutes
            fulfillment_time = None
            if not store_rejections:
                delivery_distance_km = haversine_distance_km(
                    store.position,
                    order.customer_position,
                )
                delivery_minutes = delivery_distance_km / rider_speed_kmph * 60
                fulfillment_time = picker_wait + pick_minutes + delivery_minutes
            candidate_data.append(
                (
                    store,
                    not store_rejections,
                    picker_wait,
                    fulfillment_time,
                    store_rejections,
                )
            )

        feasible_candidates = [
            item for item in candidate_data if item[1]
        ]
        selected_store_id = (
            min(
                feasible_candidates,
                key=lambda item: (item[3], item[0].id),
            )[0].id
            if feasible_candidates
            else None
        )
        selected_time = next(
            (
                item[3]
                for item in feasible_candidates
                if item[0].id == selected_store_id
            ),
            None,
        )
        selected_ties = (
            sum(item[3] == selected_time for item in feasible_candidates) > 1
            if selected_time is not None
            else False
        )
        candidates = tuple(
            StoreSelectionCandidate(
                store_id=store.id,
                feasible=feasible,
                estimated_picker_wait_minutes=picker_wait,
                estimated_fulfillment_time_minutes=fulfillment_time,
                selection_reason=(
                    "inventory_infeasible"
                    if not feasible
                    else (
                        "selected_by_store_id_tiebreak"
                        if store.id == selected_store_id and selected_ties
                        else (
                            "lowest_estimated_fulfillment_time"
                            if store.id == selected_store_id
                            else (
                                "tied_but_higher_store_id"
                                if fulfillment_time == selected_time
                                else "higher_estimated_fulfillment_time"
                            )
                        )
                    )
                ),
                rejection_reasons=store_rejections,
            )
            for store, feasible, picker_wait, fulfillment_time, store_rejections
            in candidate_data
        )

        return StoreSelectionResult(
            selected_store_id=selected_store_id,
            rejection_reasons=tuple(
                rejection
                for candidate in candidates
                for rejection in candidate.rejection_reasons
            ),
            candidates=candidates,
        )


def inventory_rejections(
    store: StoreInventory | CandidateStoreSnapshot,
    lines: Sequence[OrderLineDemand],
) -> tuple[InventoryRejection, ...]:
    inventory = (
        dict(store.inventory)
        if isinstance(store, CandidateStoreSnapshot)
        else store.inventory
    )
    requested_quantities: dict[str, int] = {}
    for line in lines:
        requested_quantities[line.product_id] = (
            requested_quantities.get(line.product_id, 0) + line.quantity
        )

    rejections: list[InventoryRejection] = []
    for product_id, requested_quantity in sorted(requested_quantities.items()):
        available_quantity = inventory.get(product_id)
        if available_quantity is None:
            rejections.append(
                InventoryRejection(
                    store_id=store.id,
                    product_id=product_id,
                    requested_quantity=requested_quantity,
                    available_quantity=None,
                    reason="missing_sku",
                )
            )
        elif available_quantity < requested_quantity:
            rejections.append(
                InventoryRejection(
                    store_id=store.id,
                    product_id=product_id,
                    requested_quantity=requested_quantity,
                    available_quantity=available_quantity,
                    reason="insufficient_quantity",
                )
            )
    return tuple(rejections)


def reserve_inventory(
    store: StoreInventory,
    lines: Sequence[OrderLineDemand],
) -> tuple[InventoryRejection, ...]:
    rejections = inventory_rejections(store, lines)
    if rejections:
        return rejections

    requested_quantities: dict[str, int] = {}
    for line in lines:
        requested_quantities[line.product_id] = (
            requested_quantities.get(line.product_id, 0) + line.quantity
        )
    for product_id, quantity in requested_quantities.items():
        store.inventory[product_id] -= quantity
    return ()
