from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.benchmarking.dynamic_rider_disruption_experiment import (
    _ManagedRiderPool,
    _RiderDisruption,
    _ObservedDynamicDispatchPolicy,
    _disruption_fingerprint,
)
from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.optimization.baseline import (
    BaselineDispatcher,
    DispatchPolicy,
    haversine_distance_km,
)
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation.engine import (
    DigitalTwin,
    OrderLine,
    OrderState,
    OrderStatus,
    RiderState,
    SimulationConfig,
    SimulationResult,
)
from app.simulation.picker_workload import calculate_pick_duration

TravelState = Literal["to_pickup", "delivering"]
TRAVEL_STATES: tuple[TravelState, ...] = ("to_pickup", "delivering")
TARGET_RIDER_ID = "R-001"
TARGET_ORDER_ID = "ORD-TARGET"
FOLLOWUP_ORDER_ID = "ORD-FOLLOWUP"
SEED = 2026
SIMULATION_DURATION_MINUTES = 220.0
DISRUPTION_DURATION_MINUTES = 5.0
OUTAGE_LEAD_MINUTES = 1.0
FOLLOWUP_ARRIVAL_DELAY_MINUTES = 0.5
FAIRNESS_BOUND_MINUTES = 0.25
DEFAULT_CONFIG = SimulationConfig(
    duration_minutes=SIMULATION_DURATION_MINUTES,
    seed=SEED,
    arrival_rate_per_hour=0.0,
    pickers_per_store=2,
    rider_speed_kmph=18.0,
)


class _ObservedDisruptionPool(_ManagedRiderPool):
    def _record_transition(
        self,
        rider: RiderState,
        event: str,
        **details: object,
    ) -> None:
        details["rider_status"] = rider.status.value
        super()._record_transition(rider, event, **details)


@dataclass(frozen=True)
class _PolicyRun:
    report: dict[str, object]
    scenario_fingerprint: str
    disruption_fingerprint: str
    schedule: tuple[_RiderDisruption, ...]


def _inject_order(
    twin: DigitalTwin,
    order: OrderState,
    arrival_time_minutes: float,
):
    yield twin.env.timeout(arrival_time_minutes)
    order.created_at = float(twin.env.now)
    twin.orders.append(order)
    twin._record("order", order.id, "created", f"store={order.store_id}")
    twin._transition_order(order, OrderStatus.QUEUED)
    twin.env.process(twin._fulfil_order(order))


def _recorded_order(
    order_id: str,
    store_id: str,
    customer_position: tuple[float, float],
    created_at: float,
) -> OrderState:
    return OrderState(
        id=order_id,
        store_id=store_id,
        customer_position=customer_position,
        lines=(OrderLine("SKU-001", 1),),
        created_at=created_at,
    )


def _run_policy(
    travel_state: TravelState,
    policy: DispatchPolicy,
    config: SimulationConfig,
) -> _PolicyRun:
    observed_policy = _ObservedDynamicDispatchPolicy(policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=observed_policy,
        store_selection_policy=BaselineRandomStorePolicy(),
    )
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }

    target_rider = next(
        rider for rider in twin.riders if rider.id == TARGET_RIDER_ID
    )
    pickup_store = next(store for store in twin.stores if store.id == "DS-02")
    followup_store = next(store for store in twin.stores if store.id == "DS-01")
    target_customer = (
        pickup_store.position[0] + 0.18,
        pickup_store.position[1] + 0.18,
    )
    followup_customer = (
        followup_store.position[0] + 0.001,
        followup_store.position[1] + 0.001,
    )

    pick_duration = calculate_pick_duration((OrderLine("SKU-001", 1),))
    pickup_travel_minutes = (
        haversine_distance_km(target_rider.position, pickup_store.position)
        / config.rider_speed_kmph
        * 60
    )
    customer_travel_minutes = (
        haversine_distance_km(pickup_store.position, target_customer)
        / config.rider_speed_kmph
        * 60
    )
    assignment_time = pick_duration
    disruption_start = assignment_time + OUTAGE_LEAD_MINUTES
    if travel_state == "delivering":
        disruption_start += pickup_travel_minutes
    disruption = _RiderDisruption(
        rider_id=target_rider.id,
        requested_start_minutes=disruption_start,
        duration_minutes=DISRUPTION_DURATION_MINUTES,
        affected_fraction=1 / len(twin.riders),
    )
    scheduled_end = disruption.scheduled_end_minutes
    first_delivery_expected_at = (
        assignment_time + pickup_travel_minutes + customer_travel_minutes
    )
    if scheduled_end >= first_delivery_expected_at:
        raise RuntimeError(
            "The scheduled outage must end before the active delivery completes"
        )

    followup_arrival = (
        scheduled_end + FOLLOWUP_ARRIVAL_DELAY_MINUTES
    )
    first_order = _recorded_order(
        TARGET_ORDER_ID,
        pickup_store.id,
        target_customer,
        0.0,
    )
    followup_order = _recorded_order(
        FOLLOWUP_ORDER_ID,
        followup_store.id,
        followup_customer,
        followup_arrival,
    )
    rider_pool = _ObservedDisruptionPool(
        twin,
        (target_rider,),
        (disruption,),
    )
    twin._available_riders = rider_pool
    twin.env.process(_inject_order(twin, first_order, 0.0))
    twin.env.process(
        _inject_order(twin, followup_order, followup_arrival)
    )

    result: SimulationResult = twin.run()
    first_order_result = next(
        order for order in result.orders if order.id == TARGET_ORDER_ID
    )
    followup_order_result = next(
        order for order in result.orders if order.id == FOLLOWUP_ORDER_ID
    )
    if first_order_result.delivered_at is None:
        raise RuntimeError("The disrupted active delivery did not complete")
    if followup_order_result.delivered_at is None:
        raise RuntimeError("The follow-up delivery did not complete")

    target_transitions = [
        transition
        for transition in rider_pool.transitions
        if transition.get("rider_id") == target_rider.id
    ]
    start_transition = next(
        transition
        for transition in target_transitions
        if transition["event"] == "disruption_started_while_busy"
    )
    end_transition = next(
        transition
        for transition in target_transitions
        if transition["event"] == "disruption_window_ended_while_busy"
    )
    return_transitions = [
        transition
        for transition in target_transitions
        if transition["event"] == "returned_after_active_delivery"
    ]
    if len(return_transitions) != 1:
        raise RuntimeError(
            f"Expected exactly one deferred return, got {len(return_transitions)}"
        )
    return_transition = return_transitions[0]
    ready_event = next(
        event
        for event in result.events
        if event.entity_type == "order"
        and event.entity_id == FOLLOWUP_ORDER_ID
        and event.event_type == "state_changed"
        and event.details == "picking->ready"
    )
    first_assignment = next(
        decision
        for decision in observed_policy.dispatch_decisions
        if decision["order_id"] == TARGET_ORDER_ID
    )
    followup_assignment = next(
        decision
        for decision in observed_policy.dispatch_decisions
        if decision["order_id"] == FOLLOWUP_ORDER_ID
    )

    actual_return = float(return_transition["time_minutes"])
    scheduled_end_transition_time = float(end_transition["time_minutes"])
    first_delivery_time = float(first_order_result.delivered_at)
    followup_ready_time = ready_event.time_minutes
    if start_transition["rider_status"] != travel_state:
        raise RuntimeError(
            f"Outage began in {start_transition['rider_status']}, "
            f"expected {travel_state}"
        )
    if end_transition["rider_status"] != travel_state:
        raise RuntimeError(
            f"Outage ended in {end_transition['rider_status']}, "
            f"expected {travel_state}"
        )
    if start_transition["active_order_id"] != TARGET_ORDER_ID:
        raise RuntimeError("The outage did not start during the target delivery")
    if end_transition["active_order_id"] != TARGET_ORDER_ID:
        raise RuntimeError(
            "The target delivery was not active at the scheduled outage end"
        )
    if not math.isclose(
        actual_return,
        first_delivery_time,
        rel_tol=0.0,
        abs_tol=1e-6,
    ):
        raise RuntimeError("The rider did not return exactly at delivery completion")
    if not scheduled_end_transition_time < followup_ready_time < actual_return:
        raise RuntimeError(
            "The follow-up order must be ready after outage end and before return"
        )
    if not math.isclose(
        float(followup_assignment["time_minutes"]),
        actual_return,
        rel_tol=0.0,
        abs_tol=1e-6,
    ):
        raise RuntimeError(
            "The follow-up order was not assigned immediately after rider return"
        )
    if float(first_assignment["time_minutes"]) >= disruption_start:
        raise RuntimeError("The active delivery must start before the outage")
    if int(end_transition["available_rider_count"]) != 0:
        raise RuntimeError("A busy disrupted rider re-entered the pool at outage end")
    if int(return_transition["available_rider_count"]) != 1:
        raise RuntimeError("The rider was not added to the pool exactly at return")

    first_rider_moves = [
        event
        for event in result.events
        if event.entity_type == "rider"
        and event.entity_id == target_rider.id
        and event.event_type == "moved"
        and event.time_minutes <= first_delivery_time
    ]
    if len(first_rider_moves) != 2:
        raise RuntimeError(
            "The active order must complete both travel legs without interruption"
        )

    scenario_fingerprint = _scenario_fingerprint(result, initial_inventory)
    disruption_fingerprint = _disruption_fingerprint(
        scenario_fingerprint,
        disruption.affected_fraction,
        disruption.requested_start_minutes,
        disruption.duration_minutes,
        (target_rider.id,),
    )
    report: dict[str, object] = {
        "travel_state": travel_state,
        "schedule": disruption.to_dict(),
        "actual_return_time_minutes": actual_return,
        "active_order": {
            "order_id": TARGET_ORDER_ID,
            "assigned_at_minutes": first_assignment["time_minutes"],
            "delivered_at_minutes": first_delivery_time,
            "status_at_outage_start": start_transition["rider_status"],
            "status_at_scheduled_end": end_transition["rider_status"],
            "active_order_id_at_outage_start": (
                start_transition["active_order_id"]
            ),
            "active_order_id_at_scheduled_end": (
                end_transition["active_order_id"]
            ),
            "travel_move_events": len(first_rider_moves),
        },
        "followup_order": {
            "order_id": FOLLOWUP_ORDER_ID,
            "ready_at_minutes": followup_ready_time,
            "assigned_at_minutes": followup_assignment["time_minutes"],
            "delivered_at_minutes": followup_order_result.delivered_at,
            "selected_rider_id": followup_assignment["selected_rider_id"],
        },
        "availability_transitions": [
            dict(transition) for transition in target_transitions
        ],
        "dispatch_decisions": list(observed_policy.dispatch_decisions),
        "rider_state_changes": [
            {
                "time_minutes": event.time_minutes,
                "details": event.details,
            }
            for event in result.events
            if event.entity_type == "rider"
            and event.entity_id == target_rider.id
            and event.event_type == "state_changed"
        ],
        "checks": {
            "outage_started_in_requested_travel_state": True,
            "active_delivery_finished_without_interruption": True,
            "followup_ready_after_scheduled_end_before_return": True,
            "no_assignment_before_deferred_return": True,
            "returned_once_at_delivery_completion": True,
            "followup_assigned_after_return": True,
        },
        "scenario_fingerprint": scenario_fingerprint,
        "disruption_fingerprint": disruption_fingerprint,
    }
    return _PolicyRun(
        report=report,
        scenario_fingerprint=scenario_fingerprint,
        disruption_fingerprint=disruption_fingerprint,
        schedule=(disruption,),
    )


def run_deferred_return_scenario(
    travel_state: TravelState,
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
) -> dict[str, object]:
    if travel_state not in TRAVEL_STATES:
        raise ValueError(f"Unsupported travel state: {travel_state}")
    baseline = _run_policy(travel_state, BaselineDispatcher(), config)
    fairness_aware = _run_policy(
        travel_state,
        FairnessAwareDispatcher(
            pickup_eta_eligibility_bound_minutes=FAIRNESS_BOUND_MINUTES
        ),
        config,
    )
    if baseline.schedule != fairness_aware.schedule:
        raise RuntimeError("Policies used different disruption schedules")
    if baseline.scenario_fingerprint != fairness_aware.scenario_fingerprint:
        raise RuntimeError("Paired scenario fingerprints do not match")
    if baseline.disruption_fingerprint != fairness_aware.disruption_fingerprint:
        raise RuntimeError("Paired disruption fingerprints do not match")
    return {
        "travel_state": travel_state,
        "configuration": {
            "duration_minutes": config.duration_minutes,
            "seed": config.seed,
            "arrival_rate_per_hour": config.arrival_rate_per_hour,
            "rider_speed_kmph": config.rider_speed_kmph,
            "fairness_bound_minutes": FAIRNESS_BOUND_MINUTES,
        },
        "disruption_schedule": [
            disruption.to_dict() for disruption in baseline.schedule
        ],
        "scenario_fingerprint": baseline.scenario_fingerprint,
        "disruption_fingerprint": baseline.disruption_fingerprint,
        "paired_fingerprint_checks": {
            "scenario_match": True,
            "disruption_match": True,
            "schedule_match": True,
        },
        "policy_results": {
            "baseline": baseline.report,
            "fairness_aware": fairness_aware.report,
        },
    }


def run_deferred_return_integration() -> dict[str, object]:
    cases = {
        travel_state: run_deferred_return_scenario(travel_state)
        for travel_state in TRAVEL_STATES
    }
    return {
        "experiment": "targeted_deferred_return_integration",
        "description": (
            "Deterministic paired dispatcher scenarios that end an outage "
            "while the rider is still travelling to pickup or to the customer."
        ),
        "policy_names": {
            "baseline": "BaselineDispatcher",
            "fairness_aware": (
                "FairnessAwareDispatcher with a fixed 0.25-minute "
                "pickup-ETA eligibility bound"
            ),
        },
        "scenario_count": len(cases),
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run targeted deferred rider-return integration scenarios."
    )
    output_path = Path(__file__).resolve().parents[2] / "deferred-return-integration.json"
    parser.add_argument("--output", type=Path, default=output_path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing artifact: {args.output}")
    report = run_deferred_return_integration()
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
