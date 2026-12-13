from __future__ import annotations

import math
from typing import TYPE_CHECKING, Sequence

from app.optimization.baseline import BaselineDispatcher, haversine_distance_km
from app.optimization.dispatch_context import StoreSelectionContext
from app.optimization.store_selection import (
    InventoryRejection,
    StoreInventory,
    StoreSelectionCandidate,
    StoreSelectionOrder,
    StoreSelectionResult,
    inventory_rejections,
)

if TYPE_CHECKING:
    from app.simulation.picker_workload import PickerWorkloadSnapshot


class JointStoreRiderPolicy(BaselineDispatcher):
    """Experimental store selection with fresh nearest-rider dispatch."""

    name = "joint_store_rider"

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

        if context is None:
            raise ValueError("Joint store-rider selection requires a selection context")
        if context.order.id != order.id:
            raise ValueError("Store-selection context is for a different order")
        if (
            not math.isfinite(context.rider_speed_kmph)
            or context.rider_speed_kmph <= 0
        ):
            raise ValueError("rider_speed_kmph must be finite and greater than zero")
        if rider_speed_kmph != context.rider_speed_kmph:
            raise ValueError("Context rider speed does not match the selection input")
        if not context.riders:
            raise ValueError("Store-rider selection requires at least one rider")

        candidate_store_ids = [store.id for store in context.candidate_stores]
        if len(candidate_store_ids) != len(set(candidate_store_ids)):
            raise ValueError("Candidate stores must have unique IDs")
        if set(candidate_store_ids) != {store.id for store in stores}:
            raise ValueError("Selection context candidate stores do not match stores")

        workloads_by_store = {
            workload.store_id: workload
            for workload in context.picker_workloads
        }
        if len(workloads_by_store) != len(context.picker_workloads):
            raise ValueError("Picker workload snapshots must have unique store IDs")
        if set(workloads_by_store) != set(candidate_store_ids):
            raise ValueError(
                "Picker workload snapshots must match candidate store IDs"
            )
        if tuple(picker_workloads) != context.picker_workloads:
            raise ValueError("Selection context picker workloads are stale")

        speed = context.rider_speed_kmph
        order_lines = context.order.lines
        pick_minutes = calculate_pick_duration(order_lines)
        order_ready_before_picker_wait = context.current_time_minutes + pick_minutes
        candidate_data: list[
            tuple[
                str,
                bool,
                float,
                float | None,
                float,
                str,
                tuple[InventoryRejection, ...],
            ]
        ] = []

        for store in sorted(context.candidate_stores, key=lambda item: item.id):
            rejections = inventory_rejections(store, order_lines)
            picker_wait = estimate_picker_wait(
                workloads_by_store[store.id]
            ).predicted_wait_minutes
            order_ready_at = order_ready_before_picker_wait + picker_wait
            rider_response, preferred_rider_id = min(
                (
                    max(
                        0.0,
                        rider.projected_available_at_minutes - order_ready_at,
                    )
                    + haversine_distance_km(
                        rider.projected_ending_position,
                        store.position,
                    )
                    / speed
                    * 60,
                    rider.id,
                )
                for rider in context.riders
            )
            delivery_minutes = (
                haversine_distance_km(
                    store.position,
                    context.order.customer_position,
                )
                / speed
                * 60
            )
            total_time = (
                picker_wait + pick_minutes + rider_response + delivery_minutes
                if not rejections
                else None
            )
            candidate_data.append(
                (
                    store.id,
                    not rejections,
                    picker_wait,
                    total_time,
                    rider_response,
                    preferred_rider_id,
                    rejections,
                )
            )

        feasible_candidates = [
            item for item in candidate_data if item[1]
        ]
        selected_store_id = (
            min(
                feasible_candidates,
                key=lambda item: (item[3], item[0]),
            )[0]
            if feasible_candidates
            else None
        )
        selected_total_time = next(
            (
                item[3]
                for item in feasible_candidates
                if item[0] == selected_store_id
            ),
            None,
        )
        selected_ties = (
            sum(item[3] == selected_total_time for item in feasible_candidates) > 1
            if selected_total_time is not None
            else False
        )
        candidates = tuple(
            StoreSelectionCandidate(
                store_id=store_id,
                feasible=feasible,
                estimated_picker_wait_minutes=picker_wait,
                estimated_fulfillment_time_minutes=total_time,
                selection_reason=(
                    "inventory_infeasible"
                    if not feasible
                    else (
                        "selected_by_store_id_tiebreak"
                        if store_id == selected_store_id and selected_ties
                        else (
                            "lowest_estimated_fulfillment_time"
                            if store_id == selected_store_id
                            else (
                                "tied_but_higher_store_id"
                                if total_time == selected_total_time
                                else "higher_estimated_fulfillment_time"
                            )
                        )
                    )
                ),
                rejection_reasons=rejections,
                estimated_rider_response_minutes=rider_response,
                preferred_rider_id=preferred_rider_id,
            )
            for (
                store_id,
                feasible,
                picker_wait,
                total_time,
                rider_response,
                preferred_rider_id,
                rejections,
            ) in candidate_data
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
