from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean, pstdev
from typing import Sequence

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    DEFAULT_CONFIG,
    DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    DEFAULT_SLA_MINUTES,
    _ObservedDispatchPolicy,
    _rider_busy_minutes,
)
from app.benchmarking.runner import (
    _aggregate_metrics,
    _collect_metrics,
    _percentile_nearest_rank,
)
from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.optimization.baseline import (
    BaselineDispatcher,
    DispatchPolicy,
    DispatchRider,
)
from app.optimization.dispatch_context import DispatchContext
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation.engine import (
    DigitalTwin,
    SimulationConfig,
    SimulationResult,
)
from app.simulation.rider_availability import (
    ManagedRiderPool as _ManagedRiderPool,
    RiderDisruption as _RiderDisruption,
    select_disrupted_rider_ids as _selected_disrupted_rider_ids,
)

DEFAULT_SEEDS = tuple(range(1, 31))
DISRUPTION_FRACTIONS = (0.2, 0.4)
DEFAULT_START_TIMES_MINUTES = (30.0, 120.0, 180.0)
DEFAULT_DISRUPTION_DURATION_MINUTES = 30.0
FAIRNESS_BOUND_MINUTES = 0.25

WIN_DIRECTIONS = {
    "average_delivery_time_minutes": "lower",
    "p95_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "unfinished_orders": "lower",
    "average_delivery_distance_km": "lower",
    "rider_busy_time_stddev_minutes": "lower",
    "rider_busy_time_coefficient_of_variation": "lower",
    "average_dispatch_decision_latency_ms": "lower",
    "p95_dispatch_decision_latency_ms": "lower",
}


class _ObservedDynamicDispatchPolicy(_ObservedDispatchPolicy):
    def __init__(self, policy: DispatchPolicy) -> None:
        super().__init__(policy)
        self.dispatch_decisions: list[dict[str, object]] = []

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        available_count = len(context.available_riders)
        selected_rider = super().select_rider_from_context(context)
        self.dispatch_decisions.append(
            {
                "time_minutes": context.current_time_minutes,
                "order_id": context.ready_order.id,
                "available_rider_count": available_count,
                "selected_rider_id": (
                    selected_rider.id if selected_rider is not None else None
                ),
            }
        )
        return selected_rider


@dataclass(frozen=True)
class _DisruptionRun:
    metrics: dict[str, object]
    raw_metrics: dict[str, int | float]
    delivery_times: tuple[float, ...]
    pickup_etas_minutes: tuple[float, ...]
    decision_latencies_ms: tuple[float, ...]
    rider_busy_minutes_by_id: dict[str, float]
    total_fleet_rider_count: int
    eligible_rider_ids: tuple[str, ...]
    disruption_schedule: tuple[_RiderDisruption, ...]
    availability_transitions: tuple[dict[str, object], ...]
    dispatch_decisions: tuple[dict[str, object], ...]
    assigned_rider_ids: tuple[str, ...]
    scenario_fingerprint: str
    disruption_fingerprint: str


def _disruption_fingerprint(
    scenario_fingerprint: str,
    affected_fraction: float,
    start_minutes: float,
    duration_minutes: float,
    rider_ids: Sequence[str],
) -> str:
    payload = {
        "scenario_fingerprint": scenario_fingerprint,
        "affected_fraction": affected_fraction,
        "start_minutes": start_minutes,
        "duration_minutes": duration_minutes,
        "rider_ids": list(rider_ids),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _run_disruption_condition(
    config: SimulationConfig,
    policy: DispatchPolicy,
    *,
    affected_fraction: float,
    start_minutes: float,
    duration_minutes: float,
    sla_minutes: float,
) -> _DisruptionRun:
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
    rider_ids = tuple(rider.id for rider in twin.riders)
    disrupted_ids = _selected_disrupted_rider_ids(
        rider_ids,
        config.seed,
        affected_fraction,
    )
    disruptions = tuple(
        _RiderDisruption(
            rider_id=rider_id,
            requested_start_minutes=start_minutes,
            duration_minutes=duration_minutes,
            affected_fraction=affected_fraction,
        )
        for rider_id in disrupted_ids
    )
    rider_pool = _ManagedRiderPool(twin, twin.riders, disruptions)
    twin._available_riders = rider_pool
    result: SimulationResult = twin.run()
    metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        observed_policy.decision_latencies_ms,
        sla_minutes,
    )
    busy_minutes = _rider_busy_minutes(result)
    rider_busy_minutes_by_id = {
        rider.id: busy_minutes[index]
        for index, rider in enumerate(result.riders)
    }
    busy_values = tuple(rider_busy_minutes_by_id.values())
    mean_busy_minutes = mean(busy_values) if busy_values else 0.0
    busy_time_stddev = pstdev(busy_values) if busy_values else 0.0
    metrics.update(
        {
            "rider_busy_time_stddev_minutes": busy_time_stddev,
            "rider_busy_time_coefficient_of_variation": (
                busy_time_stddev / mean_busy_minutes
                if mean_busy_minutes > 0
                else None
            ),
            "average_pickup_eta_minutes": (
                mean(observed_policy.selected_pickup_etas_minutes)
                if observed_policy.selected_pickup_etas_minutes
                else None
            ),
            "p95_pickup_eta_minutes": _percentile_nearest_rank(
                observed_policy.selected_pickup_etas_minutes,
                95,
            ),
            "average_dispatch_decision_latency_ms": (
                mean(observed_policy.decision_latencies_ms)
                if observed_policy.decision_latencies_ms
                else None
            ),
            "p95_dispatch_decision_latency_ms": _percentile_nearest_rank(
                observed_policy.decision_latencies_ms,
                95,
            ),
            "dispatch_decision_count": len(observed_policy.dispatch_decisions),
            "availability_transition_count": len(rider_pool.transitions) - 1,
        }
    )
    scenario_fingerprint = _scenario_fingerprint(result, initial_inventory)
    disruption_fingerprint = _disruption_fingerprint(
        scenario_fingerprint,
        affected_fraction,
        start_minutes,
        duration_minutes,
        disrupted_ids,
    )
    assigned_rider_ids = tuple(
        assignment.rider_id
        for assignment in result.dispatch_metrics.assignments
    )
    eligible_ids = set(rider_ids)
    if not set(assigned_rider_ids) <= eligible_ids:
        raise RuntimeError("A rider outside the fleet was assigned an order")
    return _DisruptionRun(
        metrics=metrics,
        raw_metrics=raw_metrics,
        delivery_times=delivery_times,
        pickup_etas_minutes=tuple(
            observed_policy.selected_pickup_etas_minutes
        ),
        decision_latencies_ms=tuple(observed_policy.decision_latencies_ms),
        rider_busy_minutes_by_id=rider_busy_minutes_by_id,
        total_fleet_rider_count=len(rider_ids),
        eligible_rider_ids=rider_ids,
        disruption_schedule=disruptions,
        availability_transitions=tuple(rider_pool.transitions),
        dispatch_decisions=tuple(observed_policy.dispatch_decisions),
        assigned_rider_ids=assigned_rider_ids,
        scenario_fingerprint=scenario_fingerprint,
        disruption_fingerprint=disruption_fingerprint,
    )


def _aggregate_runs(runs: Sequence[_DisruptionRun]) -> dict[str, object]:
    aggregate: dict[str, object] = dict(
        _aggregate_metrics(
            [run.raw_metrics for run in runs],
            [run.delivery_times for run in runs],
        )
    )
    pickup_etas = [eta for run in runs for eta in run.pickup_etas_minutes]
    decision_latencies = [
        latency for run in runs for latency in run.decision_latencies_ms
    ]
    aggregate.update(
        {
            "rider_busy_time_stddev_minutes": mean(
                float(run.metrics["rider_busy_time_stddev_minutes"])
                for run in runs
            ),
            "rider_busy_time_coefficient_of_variation": (
                mean(
                    float(
                        run.metrics[
                            "rider_busy_time_coefficient_of_variation"
                        ]
                    )
                    for run in runs
                    if run.metrics[
                        "rider_busy_time_coefficient_of_variation"
                    ]
                    is not None
                )
                if any(
                    run.metrics[
                        "rider_busy_time_coefficient_of_variation"
                    ]
                    is not None
                    for run in runs
                )
                else None
            ),
            "average_pickup_eta_minutes": (
                mean(pickup_etas) if pickup_etas else None
            ),
            "p95_pickup_eta_minutes": _percentile_nearest_rank(
                pickup_etas,
                95,
            ),
            "average_dispatch_decision_latency_ms": (
                mean(decision_latencies) if decision_latencies else None
            ),
            "p95_dispatch_decision_latency_ms": _percentile_nearest_rank(
                decision_latencies,
                95,
            ),
            "dispatch_decision_count": sum(
                int(run.metrics["dispatch_decision_count"])
                for run in runs
            ),
            "availability_transition_count": sum(
                int(run.metrics["availability_transition_count"])
                for run in runs
            ),
        }
    )
    return aggregate


def _delta(
    baseline: dict[str, object],
    fairness: dict[str, object],
) -> dict[str, float | None]:
    metrics = (
        tuple(WIN_DIRECTIONS)
        + (
            "average_pickup_eta_minutes",
            "p95_pickup_eta_minutes",
            "average_dispatch_decision_latency_ms",
            "p95_dispatch_decision_latency_ms",
        )
    )
    return {
        metric: (
            float(fairness[metric]) - float(baseline[metric])
            if baseline.get(metric) is not None
            and fairness.get(metric) is not None
            else None
        )
        for metric in dict.fromkeys(metrics)
    }


def _win_tie_loss_counts(
    per_seed: Sequence[dict[str, object]],
) -> dict[str, dict[str, int | str]]:
    counts: dict[str, dict[str, int | str]] = {
        metric: {
            "direction": direction,
            "baseline_wins": 0,
            "fairness_aware_wins": 0,
            "ties": 0,
            "not_comparable": 0,
        }
        for metric, direction in WIN_DIRECTIONS.items()
    }
    for seed_result in per_seed:
        baseline = seed_result["baseline"]["metrics"]
        fairness = seed_result["fairness_aware"]["metrics"]
        for metric, direction in WIN_DIRECTIONS.items():
            baseline_value = baseline.get(metric)
            fairness_value = fairness.get(metric)
            if baseline_value is None or fairness_value is None:
                counts[metric]["not_comparable"] += 1
            elif math.isclose(
                float(baseline_value),
                float(fairness_value),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ):
                counts[metric]["ties"] += 1
            else:
                baseline_better = (
                    baseline_value < fairness_value
                    if direction == "lower"
                    else baseline_value > fairness_value
                )
                counts[metric][
                    "baseline_wins" if baseline_better else "fairness_aware_wins"
                ] += 1
    return counts


def run_dynamic_rider_disruption_experiment(
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    start_times_minutes: Sequence[float] = DEFAULT_START_TIMES_MINUTES,
    disruption_duration_minutes: float = (
        DEFAULT_DISRUPTION_DURATION_MINUTES
    ),
    higher_load_arrival_rate_per_hour: float = DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
) -> dict[str, object]:
    seed_values = tuple(seeds)
    start_values = tuple(start_times_minutes)
    if not seed_values:
        raise ValueError("At least one random seed is required")
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seed_values):
        raise ValueError("Seeds must be integers")
    if len(set(seed_values)) != len(seed_values):
        raise ValueError("Seeds must be unique")
    if (
        isinstance(disruption_duration_minutes, bool)
        or not math.isfinite(disruption_duration_minutes)
        or disruption_duration_minutes <= 0
    ):
        raise ValueError("Disruption duration must be finite and greater than zero")
    if not start_values or len(set(start_values)) != len(start_values):
        raise ValueError("Disruption start times must be non-empty and unique")
    if any(
        isinstance(start, bool)
        or not math.isfinite(start)
        or start < 0
        or start + disruption_duration_minutes >= config.duration_minutes
        for start in start_values
    ):
        raise ValueError(
            "Every disruption window must be finite, non-negative, and finish "
            "before the simulation cutoff"
        )
    if (
        not math.isfinite(higher_load_arrival_rate_per_hour)
        or higher_load_arrival_rate_per_hour <= config.arrival_rate_per_hour
    ):
        raise ValueError("Higher-load rate must exceed normal arrival rate")
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")

    scenarios = (
        ("normal", config.arrival_rate_per_hour),
        ("higher_load", higher_load_arrival_rate_per_hour),
    )
    scenario_reports: dict[str, object] = {}
    scenario_fingerprint_checks = 0
    disruption_fingerprint_checks = 0
    paired_schedule_checks = 0

    for scenario_name, arrival_rate in scenarios:
        starts_report: dict[str, object] = {}
        for start_minutes in start_values:
            fraction_reports: dict[str, object] = {}
            for affected_fraction in DISRUPTION_FRACTIONS:
                per_seed: list[dict[str, object]] = []
                baseline_runs: list[_DisruptionRun] = []
                fairness_runs: list[_DisruptionRun] = []
                disrupted_rider_count: int | None = None
                total_fleet_rider_count: int | None = None
                for seed in seed_values:
                    seed_config = replace(
                        config,
                        seed=seed,
                        arrival_rate_per_hour=arrival_rate,
                    )
                    baseline_run = _run_disruption_condition(
                        seed_config,
                        BaselineDispatcher(),
                        affected_fraction=affected_fraction,
                        start_minutes=start_minutes,
                        duration_minutes=disruption_duration_minutes,
                        sla_minutes=sla_minutes,
                    )
                    fairness_run = _run_disruption_condition(
                        seed_config,
                        FairnessAwareDispatcher(
                            pickup_eta_eligibility_bound_minutes=(
                                FAIRNESS_BOUND_MINUTES
                            )
                        ),
                        affected_fraction=affected_fraction,
                        start_minutes=start_minutes,
                        duration_minutes=disruption_duration_minutes,
                        sla_minutes=sla_minutes,
                    )
                    scenario_fingerprint_checks += 1
                    disruption_fingerprint_checks += 1
                    paired_schedule_checks += 1
                    baseline_disrupted_ids = tuple(
                        disruption.rider_id
                        for disruption in baseline_run.disruption_schedule
                    )
                    fairness_disrupted_ids = tuple(
                        disruption.rider_id
                        for disruption in fairness_run.disruption_schedule
                    )
                    if (
                        baseline_run.scenario_fingerprint
                        != fairness_run.scenario_fingerprint
                        or baseline_run.disruption_fingerprint
                        != fairness_run.disruption_fingerprint
                        or baseline_disrupted_ids != fairness_disrupted_ids
                    ):
                        raise RuntimeError(
                            f"Scenario or disruption schedule mismatch for seed "
                            f"{seed}, {scenario_name}, {affected_fraction:.0%}, "
                            f"start {start_minutes}"
                        )
                    if disrupted_rider_count is None:
                        disrupted_rider_count = len(baseline_disrupted_ids)
                        total_fleet_rider_count = (
                            baseline_run.total_fleet_rider_count
                        )
                    elif len(baseline_disrupted_ids) != disrupted_rider_count:
                        raise RuntimeError(
                            "Disruption cohort size changed within a condition"
                        )
                    baseline_runs.append(baseline_run)
                    fairness_runs.append(fairness_run)
                    baseline_summary = {
                        "metrics": baseline_run.metrics,
                        "disruption_schedule": [
                            item.to_dict()
                            for item in baseline_run.disruption_schedule
                        ],
                        "availability_transitions": list(
                            baseline_run.availability_transitions
                        ),
                        "dispatch_decisions": list(
                            baseline_run.dispatch_decisions
                        ),
                        "assigned_rider_ids": list(
                            baseline_run.assigned_rider_ids
                        ),
                        "rider_busy_minutes_by_rider": (
                            baseline_run.rider_busy_minutes_by_id
                        ),
                        "scenario_fingerprint": (
                            baseline_run.scenario_fingerprint
                        ),
                        "disruption_fingerprint": (
                            baseline_run.disruption_fingerprint
                        ),
                    }
                    fairness_summary = {
                        "metrics": fairness_run.metrics,
                        "disruption_schedule": [
                            item.to_dict()
                            for item in fairness_run.disruption_schedule
                        ],
                        "availability_transitions": list(
                            fairness_run.availability_transitions
                        ),
                        "dispatch_decisions": list(
                            fairness_run.dispatch_decisions
                        ),
                        "assigned_rider_ids": list(
                            fairness_run.assigned_rider_ids
                        ),
                        "rider_busy_minutes_by_rider": (
                            fairness_run.rider_busy_minutes_by_id
                        ),
                        "scenario_fingerprint": (
                            fairness_run.scenario_fingerprint
                        ),
                        "disruption_fingerprint": (
                            fairness_run.disruption_fingerprint
                        ),
                        "metrics_minus_baseline": _delta(
                            baseline_run.metrics,
                            fairness_run.metrics,
                        ),
                    }
                    per_seed.append(
                        {
                            "seed": seed,
                            "scenario_fingerprint": (
                                baseline_run.scenario_fingerprint
                            ),
                            "disruption_fingerprint": (
                                baseline_run.disruption_fingerprint
                            ),
                            "baseline": baseline_summary,
                            "fairness_aware": fairness_summary,
                        }
                    )

                baseline_aggregate = _aggregate_runs(baseline_runs)
                fairness_aggregate = _aggregate_runs(fairness_runs)
                fraction_reports[f"{affected_fraction:.0%}"] = {
                    "affected_fraction": affected_fraction,
                    "total_fleet_rider_count": total_fleet_rider_count,
                    "disrupted_rider_count": (
                        disrupted_rider_count
                    ),
                    "disruption_duration_minutes": (
                        disruption_duration_minutes
                    ),
                    "per_seed": per_seed,
                    "aggregate": {
                        "baseline": baseline_aggregate,
                        "fairness_aware": fairness_aggregate,
                        "fairness_aware_minus_baseline": _delta(
                            baseline_aggregate,
                            fairness_aggregate,
                        ),
                        "per_seed_win_tie_loss": _win_tie_loss_counts(per_seed),
                    },
                }
            starts_report[str(float(start_minutes))] = {
                "requested_start_minutes": start_minutes,
                "scheduled_end_minutes": (
                    start_minutes + disruption_duration_minutes
                ),
                "fractions": fraction_reports,
            }
        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "demand_phase": (
                "higher_load_peak_load"
                if scenario_name == "higher_load"
                else "normal_load"
            ),
            "start_times": starts_report,
        }

    expected_checks = (
        len(scenarios)
        * len(start_values)
        * len(DISRUPTION_FRACTIONS)
        * len(seed_values)
    )
    if (
        scenario_fingerprint_checks != expected_checks
        or disruption_fingerprint_checks != expected_checks
        or paired_schedule_checks != expected_checks
    ):
        raise RuntimeError("Not all paired disruption runs were verified")
    return {
        "experiment": "dynamic_rider_disruption",
        "configuration": {
            "duration_minutes": config.duration_minutes,
            "normal_arrival_rate_per_hour": config.arrival_rate_per_hour,
            "higher_load_arrival_rate_per_hour": (
                higher_load_arrival_rate_per_hour
            ),
            "pickers_per_store": config.pickers_per_store,
            "rider_speed_kmph": config.rider_speed_kmph,
            "sla_minutes": sla_minutes,
            "seeds": list(seed_values),
            "affected_rider_fractions": list(DISRUPTION_FRACTIONS),
            "disruption_start_times_minutes": list(start_values),
            "disruption_duration_minutes": disruption_duration_minutes,
            "fairness_bound_minutes": FAIRNESS_BOUND_MINUTES,
        },
        "policies": {
            "baseline": "BaselineDispatcher",
            "fairness_aware": (
                "FairnessAwareDispatcher with a fixed 0.25-minute "
                "pickup-ETA eligibility bound"
            ),
            "store_selection": "BaselineRandomStorePolicy for both policies",
        },
        "disruption_semantics": {
            "schedule_pairing": (
                "Each seed, availability fraction, start time, and duration "
                "produces one deterministic rider cohort shared by both policies."
            ),
            "active_assignment_safety": (
                "A busy rider continues the current delivery without interruption. "
                "The disruption blocks new assignments from the scheduled start; "
                "if the rider completes the active delivery during the window, the "
                "rider remains unavailable until the scheduled end."
            ),
            "return_rule": (
                "At the scheduled end, an idle rider returns immediately. If still "
                "completing an assigned delivery, the rider returns immediately "
                "after that delivery completes."
            ),
            "peak_demand": (
                "The simulator uses stationary Poisson arrivals. The higher-load "
                "scenario (48 orders/hour) is treated as sustained peak load; the "
                "120-minute start time tests a mid-run disruption during that load."
            ),
        },
        "scenario_fairness": {
            "paired_scenario_fingerprint_checks": scenario_fingerprint_checks,
            "paired_disruption_fingerprint_checks": (
                disruption_fingerprint_checks
            ),
            "paired_schedule_checks": paired_schedule_checks,
            "fingerprint_matches_required": True,
            "fingerprints_include_scenario_and_disruption_schedule": True,
        },
        "metric_definitions": {
            "delivery_time": (
                "Creation-to-delivery time among completed orders; P95 uses "
                "nearest-rank percentile."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "rider_busy_time": (
                "Assignment start through delivery, or through the simulation "
                "cutoff for an unfinished active assignment."
            ),
            "availability_transitions": (
                "Per-rider scheduled start, completion during an outage, scheduled "
                "return, or return deferred until active delivery completion; each "
                "record includes the available idle rider count."
            ),
            "dispatch_decisions": (
                "Per-dispatch time, order ID, idle eligible rider count, and "
                "selected rider ID."
            ),
            "decision_latency": (
                "Wall-clock time inside the dispatcher call; observer work is "
                "outside the measured policy call."
            ),
        },
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired dynamic rider-disruption stress experiment."
    )
    output_path = (
        Path(__file__).resolve().parents[2]
        / "dynamic-rider-disruption-30-seeds.json"
    )
    parser.add_argument("--output", type=Path, default=output_path)
    parser.add_argument(
        "--disruption-duration-minutes",
        type=float,
        default=DEFAULT_DISRUPTION_DURATION_MINUTES,
    )
    parser.add_argument(
        "--start-times-minutes",
        nargs="+",
        type=float,
        default=list(DEFAULT_START_TIMES_MINUTES),
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing disruption artifact: {args.output}")
    report = run_dynamic_rider_disruption_experiment(
        start_times_minutes=args.start_times_minutes,
        disruption_duration_minutes=args.disruption_duration_minutes,
    )
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
