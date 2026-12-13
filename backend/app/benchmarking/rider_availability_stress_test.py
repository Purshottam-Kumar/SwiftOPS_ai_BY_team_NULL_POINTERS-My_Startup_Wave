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
    RiderStatus,
    SimulationConfig,
    SimulationEvent,
)

DEFAULT_SEEDS = tuple(range(1, 31))
AVAILABILITY_FRACTIONS = (1.0, 0.8, 0.6)
FAIRNESS_BOUND_MINUTES = 0.25

WIN_DIRECTIONS = {
    "average_delivery_time_minutes": "lower",
    "p95_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "average_delivery_distance_km": "lower",
    "unfinished_orders": "lower",
    "rider_busy_time_stddev_minutes": "lower",
    "rider_busy_time_coefficient_of_variation": "lower",
    "average_dispatch_decision_latency_ms": "lower",
    "p95_dispatch_decision_latency_ms": "lower",
}


class _AvailabilityObservedPolicy(_ObservedDispatchPolicy):
    def __init__(self, policy: DispatchPolicy) -> None:
        super().__init__(policy)
        self.availability_observations: list[dict[str, float | int]] = []

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        self.availability_observations.append(
            {
                "time_minutes": context.current_time_minutes,
                "available_rider_count": len(context.available_riders),
                "eligible_rider_count": len(context.riders),
            }
        )
        return super().select_rider_from_context(context)


@dataclass(frozen=True)
class _AvailabilityRun:
    metrics: dict[str, object]
    raw_metrics: dict[str, int | float]
    delivery_times: tuple[float, ...]
    pickup_etas_minutes: tuple[float, ...]
    decision_latencies_ms: tuple[float, ...]
    rider_busy_minutes_by_id: dict[str, float]
    total_fleet_rider_count: int
    eligible_rider_ids: tuple[str, ...]
    assigned_rider_ids: tuple[str, ...]
    availability_timeline: tuple[dict[str, float | int | str], ...]
    dispatch_availability_observations: tuple[dict[str, float | int], ...]
    scenario_fingerprint: str
    paired_scenario_fingerprint: str


def _deterministic_eligible_rider_ids(
    rider_ids: Sequence[str],
    seed: int,
    availability_fraction: float,
) -> tuple[str, ...]:
    ranked_ids = sorted(
        rider_ids,
        key=lambda rider_id: hashlib.sha256(
            f"{seed}:{rider_id}".encode("utf-8")
        ).digest(),
    )
    eligible_count = int(round(len(rider_ids) * availability_fraction))
    selected_ids = set(ranked_ids[:eligible_count])
    return tuple(rider_id for rider_id in rider_ids if rider_id in selected_ids)


def _availability_timeline(
    events: Sequence[SimulationEvent],
    *,
    initial_available_count: int,
    duration_minutes: float,
) -> tuple[dict[str, float | int | str], ...]:
    available_count = initial_available_count
    timeline: list[dict[str, float | int | str]] = [
        {
            "time_minutes": 0.0,
            "available_rider_count": available_count,
            "event": "simulation_start",
        }
    ]
    for event in events:
        if event.entity_type != "rider" or event.event_type != "state_changed":
            continue
        if event.details == f"{RiderStatus.AVAILABLE.value}->{RiderStatus.TO_PICKUP.value}":
            available_count -= 1
        elif event.details == f"{RiderStatus.DELIVERING.value}->{RiderStatus.AVAILABLE.value}":
            available_count += 1
        else:
            continue
        if not 0 <= available_count <= initial_available_count:
            raise RuntimeError(
                "Rider availability timeline exceeded the eligible fleet size"
            )
        timeline.append(
            {
                "time_minutes": event.time_minutes,
                "available_rider_count": available_count,
                "event": event.details,
                "rider_id": event.entity_id,
            }
        )

    if timeline[-1]["time_minutes"] > duration_minutes:
        raise RuntimeError("Availability event occurred beyond the simulation cutoff")
    return tuple(timeline)


def _time_weighted_available_rider_mean(
    timeline: Sequence[dict[str, float | int | str]],
    duration_minutes: float,
) -> float:
    weighted_available_minutes = 0.0
    for index, point in enumerate(timeline):
        start_time = float(point["time_minutes"])
        end_time = (
            float(timeline[index + 1]["time_minutes"])
            if index + 1 < len(timeline)
            else duration_minutes
        )
        weighted_available_minutes += int(point["available_rider_count"]) * max(
            0.0,
            end_time - start_time,
        )
    return weighted_available_minutes / duration_minutes


def _availability_fingerprint(
    scenario_fingerprint: str,
    availability_fraction: float,
    eligible_rider_ids: Sequence[str],
) -> str:
    payload = {
        "scenario_fingerprint": scenario_fingerprint,
        "availability_fraction": availability_fraction,
        "eligible_rider_ids": list(eligible_rider_ids),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _run_availability_condition(
    config: SimulationConfig,
    policy: DispatchPolicy,
    *,
    availability_fraction: float,
    sla_minutes: float,
) -> _AvailabilityRun:
    observed_policy = _AvailabilityObservedPolicy(policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=observed_policy,
        store_selection_policy=BaselineRandomStorePolicy(),
    )
    total_fleet_rider_ids = tuple(rider.id for rider in twin.riders)
    total_fleet_rider_count = len(total_fleet_rider_ids)
    eligible_rider_ids = _deterministic_eligible_rider_ids(
        total_fleet_rider_ids,
        config.seed,
        availability_fraction,
    )
    eligible_ids = set(eligible_rider_ids)
    eligible_riders = [
        rider for rider in twin.riders if rider.id in eligible_ids
    ]
    if not eligible_riders:
        raise ValueError("Availability condition must leave at least one rider")

    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    twin.riders = eligible_riders
    twin._available_riders = list(eligible_riders)
    result = twin.run()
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
    timeline = _availability_timeline(
        result.events,
        initial_available_count=len(eligible_rider_ids),
        duration_minutes=config.duration_minutes,
    )
    metrics.update(
        {
            "rider_busy_time_stddev_minutes": busy_time_stddev,
            "rider_busy_time_coefficient_of_variation": (
                busy_time_stddev / mean_busy_minutes
                if mean_busy_minutes > 0
                else None
            ),
            "available_rider_time_weighted_mean": (
                _time_weighted_available_rider_mean(
                    timeline,
                    config.duration_minutes,
                )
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
            "dispatch_decision_count": len(
                observed_policy.decision_latencies_ms
            ),
        }
    )
    scenario_fingerprint = _scenario_fingerprint(result, initial_inventory)
    paired_scenario_fingerprint = _availability_fingerprint(
        scenario_fingerprint,
        availability_fraction,
        eligible_rider_ids,
    )
    assigned_rider_ids = tuple(
        assignment.rider_id
        for assignment in result.dispatch_metrics.assignments
    )
    if not set(assigned_rider_ids) <= eligible_ids:
        raise RuntimeError("An ineligible rider was assigned an order")
    return _AvailabilityRun(
        metrics=metrics,
        raw_metrics=raw_metrics,
        delivery_times=delivery_times,
        pickup_etas_minutes=tuple(
            observed_policy.selected_pickup_etas_minutes
        ),
        decision_latencies_ms=tuple(observed_policy.decision_latencies_ms),
        rider_busy_minutes_by_id=rider_busy_minutes_by_id,
        total_fleet_rider_count=total_fleet_rider_count,
        eligible_rider_ids=eligible_rider_ids,
        assigned_rider_ids=assigned_rider_ids,
        availability_timeline=timeline,
        dispatch_availability_observations=tuple(
            observed_policy.availability_observations
        ),
        scenario_fingerprint=scenario_fingerprint,
        paired_scenario_fingerprint=paired_scenario_fingerprint,
    )


def _run_summary(run: _AvailabilityRun) -> dict[str, object]:
    eligible_ids = set(run.eligible_rider_ids)
    return {
        "metrics": run.metrics,
        "total_fleet_rider_count": run.total_fleet_rider_count,
        "eligible_rider_count": len(run.eligible_rider_ids),
        "eligible_rider_ids": list(run.eligible_rider_ids),
        "assigned_rider_ids": list(run.assigned_rider_ids),
        "unavailable_rider_assignment_count": sum(
            rider_id not in eligible_ids
            for rider_id in run.assigned_rider_ids
        ),
        "rider_busy_minutes_by_rider": run.rider_busy_minutes_by_id,
        "available_rider_count_over_time": list(run.availability_timeline),
        "dispatch_time_available_rider_observations": list(
            run.dispatch_availability_observations
        ),
        "scenario_fingerprint": run.scenario_fingerprint,
        "paired_scenario_fingerprint": run.paired_scenario_fingerprint,
    }


def _aggregate_runs(
    runs: Sequence[_AvailabilityRun],
) -> dict[str, object]:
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
            "available_rider_time_weighted_mean": mean(
                float(run.metrics["available_rider_time_weighted_mean"])
                for run in runs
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
            "average_dispatch_time_available_riders": (
                mean(
                    float(observation["available_rider_count"])
                    for run in runs
                    for observation in run.dispatch_availability_observations
                )
                if any(
                    run.dispatch_availability_observations for run in runs
                )
                else None
            ),
        }
    )
    return aggregate


def _delta(
    baseline: dict[str, object],
    fairness: dict[str, object],
) -> dict[str, float | None]:
    metrics = tuple(WIN_DIRECTIONS) + (
        "available_rider_time_weighted_mean",
        "average_pickup_eta_minutes",
        "p95_pickup_eta_minutes",
        "average_dispatch_decision_latency_ms",
        "p95_dispatch_decision_latency_ms",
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
                continue
            if math.isclose(
                float(baseline_value),
                float(fairness_value),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ):
                counts[metric]["ties"] += 1
                continue
            baseline_better = (
                baseline_value < fairness_value
                if direction == "lower"
                else baseline_value > fairness_value
            )
            counts[metric][
                "baseline_wins" if baseline_better else "fairness_aware_wins"
            ] += 1
    return counts


def run_rider_availability_stress_test(
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    higher_load_arrival_rate_per_hour: float = DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
) -> dict[str, object]:
    seed_values = tuple(seeds)
    if not seed_values:
        raise ValueError("At least one random seed is required")
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seed_values):
        raise ValueError("Seeds must be integers")
    if len(set(seed_values)) != len(seed_values):
        raise ValueError("Seeds must be unique")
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
    fingerprint_checks = 0
    availability_pair_checks = 0
    for scenario_name, arrival_rate in scenarios:
        availability_reports: dict[str, object] = {}
        for availability_fraction in AVAILABILITY_FRACTIONS:
            per_seed: list[dict[str, object]] = []
            baseline_runs: list[_AvailabilityRun] = []
            fairness_runs: list[_AvailabilityRun] = []
            eligible_rider_count: int | None = None
            total_fleet_rider_count: int | None = None
            for seed in seed_values:
                seed_config = replace(
                    config,
                    seed=seed,
                    arrival_rate_per_hour=arrival_rate,
                )
                baseline_run = _run_availability_condition(
                    seed_config,
                    BaselineDispatcher(),
                    availability_fraction=availability_fraction,
                    sla_minutes=sla_minutes,
                )
                fairness_run = _run_availability_condition(
                    seed_config,
                    FairnessAwareDispatcher(
                        pickup_eta_eligibility_bound_minutes=(
                            FAIRNESS_BOUND_MINUTES
                        )
                    ),
                    availability_fraction=availability_fraction,
                    sla_minutes=sla_minutes,
                )
                fingerprint_checks += 1
                availability_pair_checks += 1
                if (
                    baseline_run.scenario_fingerprint
                    != fairness_run.scenario_fingerprint
                    or baseline_run.paired_scenario_fingerprint
                    != fairness_run.paired_scenario_fingerprint
                    or baseline_run.eligible_rider_ids
                    != fairness_run.eligible_rider_ids
                ):
                    raise RuntimeError(
                        f"Paired scenario or availability mismatch for seed {seed}, "
                        f"{scenario_name}, {availability_fraction:.0%} availability"
                    )
                eligible_count = len(baseline_run.eligible_rider_ids)
                if eligible_rider_count is None:
                    eligible_rider_count = eligible_count
                    total_fleet_rider_count = (
                        baseline_run.total_fleet_rider_count
                    )
                elif eligible_count != eligible_rider_count:
                    raise RuntimeError("Eligible fleet size varied within a condition")
                baseline_runs.append(baseline_run)
                fairness_runs.append(fairness_run)
                baseline_summary = _run_summary(baseline_run)
                fairness_summary = _run_summary(fairness_run)
                fairness_summary["metrics_minus_baseline"] = _delta(
                    baseline_run.metrics,
                    fairness_run.metrics,
                )
                per_seed.append(
                    {
                        "seed": seed,
                        "scenario_fingerprint": (
                            baseline_run.scenario_fingerprint
                        ),
                        "paired_scenario_fingerprint": (
                            baseline_run.paired_scenario_fingerprint
                        ),
                        "baseline": baseline_summary,
                        "fairness_aware": fairness_summary,
                    }
                )

            baseline_aggregate = _aggregate_runs(baseline_runs)
            fairness_aggregate = _aggregate_runs(fairness_runs)
            availability_reports[f"{availability_fraction:.0%}"] = {
                "availability_fraction": availability_fraction,
                "total_fleet_rider_count": total_fleet_rider_count,
                "eligible_rider_count": eligible_rider_count,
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
        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "availability_conditions": availability_reports,
        }

    expected_checks = (
        len(scenarios) * len(AVAILABILITY_FRACTIONS) * len(seed_values)
    )
    if fingerprint_checks != expected_checks or availability_pair_checks != expected_checks:
        raise RuntimeError("Not all paired runs were fingerprint-verified")
    return {
        "experiment": "rider_availability_stress_test",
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
            "availability_fractions": list(AVAILABILITY_FRACTIONS),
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
        "availability_method": {
            "eligible_riders_selected_deterministically": True,
            "selection": (
                "Rider IDs are ranked by SHA-256 of seed and rider ID; 60% is "
                "a subset of 80%, which is a subset of 100% for each seed."
            ),
            "pairing": (
                "The same eligible rider IDs are used for both dispatch policies "
                "in each seed, load scenario, and availability condition."
            ),
            "unavailable_riders_excluded_from_simulated_fleet": True,
            "availability_timeline": (
                "The per-run time series starts with the eligible idle fleet and "
                "records each assignment and rider return event."
            ),
        },
        "metric_definitions": {
            "delivery_time": (
                "Creation-to-delivery time among completed orders; P95 uses "
                "nearest-rank percentile."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff."
            ),
            "rider_busy_time": (
                "Assignment start through delivery, or through the simulation "
                "cutoff for an unfinished active assignment."
            ),
            "available_rider_time_weighted_mean": (
                "Time-weighted mean idle eligible riders over the simulation."
            ),
            "dispatch_time_available_rider_observations": (
                "Eligible idle rider count recorded at each dispatch decision."
            ),
            "decision_latency": (
                "Wall-clock time inside the dispatcher call; observer work is "
                "outside the measured policy call."
            ),
        },
        "scenario_fairness": {
            "paired_fingerprint_checks": fingerprint_checks,
            "paired_availability_checks": availability_pair_checks,
            "fingerprint_matches_required": True,
            "fingerprint_includes_config_initial_inventory_and_order_requests": True,
            "availability_ids_included_in_paired_fingerprint": True,
        },
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired dispatch stress test under constrained rider supply."
    )
    output_path = (
        Path(__file__).resolve().parents[2]
        / "rider-availability-stress-test-30-seeds.json"
    )
    parser.add_argument("--output", type=Path, default=output_path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing stress-test artifact: {args.output}")
    report = run_rider_availability_stress_test()
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
