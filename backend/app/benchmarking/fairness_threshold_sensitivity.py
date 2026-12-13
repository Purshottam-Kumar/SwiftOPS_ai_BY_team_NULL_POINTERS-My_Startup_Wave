from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Sequence

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    DEFAULT_CONFIG,
    DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    DEFAULT_SLA_MINUTES,
    DEFAULT_SEEDS,
    _ObservedDispatchPolicy,
    _rider_busy_minutes,
)
from app.benchmarking.runner import (
    _aggregate_metrics,
    _collect_metrics,
    _percentile_nearest_rank,
)
from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.optimization.baseline import BaselineDispatcher
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation.engine import DigitalTwin, SimulationConfig, SimulationResult

DEFAULT_THRESHOLDS_MINUTES = (0.0, 0.25, 0.5, 0.75, 1.0)
DELTA_METRICS = (
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "average_delivery_distance_km",
    "rider_busy_time_stddev_minutes",
    "rider_busy_time_coefficient_of_variation",
    "average_pickup_eta_minutes",
    "p95_pickup_eta_minutes",
    "average_dispatch_decision_latency_ms",
    "p95_dispatch_decision_latency_ms",
)


@dataclass(frozen=True)
class _ThresholdRun:
    metrics: dict[str, object]
    raw_metrics: dict[str, int | float]
    delivery_times: tuple[float, ...]
    pickup_etas_minutes: tuple[float, ...]
    decision_latencies_ms: tuple[float, ...]
    rider_busy_minutes_by_id: dict[str, float]
    assignment_trace: tuple[tuple[str, str, float], ...]
    scenario_fingerprint: str


def _distribution(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"minimum": None, "median": None, "maximum": None}
    return {
        "minimum": min(values),
        "median": median(values),
        "maximum": max(values),
    }


def _run_dispatcher(
    config: SimulationConfig,
    dispatcher: BaselineDispatcher | FairnessAwareDispatcher,
    sla_minutes: float,
) -> _ThresholdRun:
    observed_dispatcher = _ObservedDispatchPolicy(dispatcher)
    twin = DigitalTwin(
        config,
        dispatch_policy=observed_dispatcher,
        store_selection_policy=BaselineRandomStorePolicy(),
    )
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    result: SimulationResult = twin.run()
    collected_metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        observed_dispatcher.decision_latencies_ms,
        sla_minutes,
    )
    metrics: dict[str, object] = dict(collected_metrics)
    busy_minutes = _rider_busy_minutes(result)
    rider_busy_minutes_by_id = {
        rider.id: busy_minutes[index]
        for index, rider in enumerate(result.riders)
    }
    busy_values = tuple(rider_busy_minutes_by_id.values())
    average_busy_minutes = mean(busy_values) if busy_values else 0.0
    busy_time_stddev = pstdev(busy_values) if busy_values else 0.0
    metrics.update(
        {
            "rider_busy_time_stddev_minutes": busy_time_stddev,
            "rider_busy_time_coefficient_of_variation": (
                busy_time_stddev / average_busy_minutes
                if average_busy_minutes > 0
                else None
            ),
            "rider_busy_time_distribution": _distribution(busy_values),
            "average_pickup_eta_minutes": (
                mean(observed_dispatcher.selected_pickup_etas_minutes)
                if observed_dispatcher.selected_pickup_etas_minutes
                else None
            ),
            "p95_pickup_eta_minutes": _percentile_nearest_rank(
                observed_dispatcher.selected_pickup_etas_minutes,
                95,
            ),
            "average_dispatch_decision_latency_ms": (
                mean(observed_dispatcher.decision_latencies_ms)
                if observed_dispatcher.decision_latencies_ms
                else None
            ),
            "p95_dispatch_decision_latency_ms": _percentile_nearest_rank(
                observed_dispatcher.decision_latencies_ms,
                95,
            ),
        }
    )
    return _ThresholdRun(
        metrics=metrics,
        raw_metrics=raw_metrics,
        delivery_times=delivery_times,
        pickup_etas_minutes=tuple(
            observed_dispatcher.selected_pickup_etas_minutes
        ),
        decision_latencies_ms=tuple(observed_dispatcher.decision_latencies_ms),
        rider_busy_minutes_by_id=rider_busy_minutes_by_id,
        assignment_trace=tuple(
            (item.order_id, item.rider_id, item.time_minutes)
            for item in result.dispatch_metrics.assignments
        ),
        scenario_fingerprint=_scenario_fingerprint(result, initial_inventory),
    )


def _run_summary(run: _ThresholdRun) -> dict[str, object]:
    return {
        "metrics": run.metrics,
        "rider_busy_minutes_by_rider": run.rider_busy_minutes_by_id,
        "scenario_fingerprint": run.scenario_fingerprint,
    }


def _aggregate_runs(runs: Sequence[_ThresholdRun]) -> dict[str, object]:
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
    busy_values = [
        busy
        for run in runs
        for busy in run.rider_busy_minutes_by_id.values()
    ]
    per_seed_distributions = [
        run.metrics["rider_busy_time_distribution"]
        for run in runs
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
            "mean_per_seed_rider_busy_time_distribution": {
                name: mean(
                    float(distribution[name])
                    for distribution in per_seed_distributions
                    if distribution[name] is not None
                )
                if any(
                    distribution[name] is not None
                    for distribution in per_seed_distributions
                )
                else None
                for name in ("minimum", "median", "maximum")
            },
            "pooled_rider_busy_time_distribution_across_seed_runs": (
                _distribution(busy_values)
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
        }
    )
    return aggregate


def _delta(
    baseline: dict[str, object],
    candidate: dict[str, object],
) -> dict[str, float | None]:
    return {
        metric: (
            float(candidate[metric]) - float(baseline[metric])
            if baseline.get(metric) is not None
            and candidate.get(metric) is not None
            else None
        )
        for metric in DELTA_METRICS
    }


def _threshold_key(threshold: float) -> str:
    return str(float(threshold))


def run_fairness_threshold_sensitivity(
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    thresholds_minutes: Sequence[float] = DEFAULT_THRESHOLDS_MINUTES,
    higher_load_arrival_rate_per_hour: float = DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
) -> dict[str, object]:
    seed_values = tuple(seeds)
    threshold_values = tuple(thresholds_minutes)
    if not seed_values:
        raise ValueError("At least one random seed is required")
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seed_values):
        raise ValueError("Seeds must be integers")
    if len(set(seed_values)) != len(seed_values):
        raise ValueError("Seeds must be unique")
    if not threshold_values or 0.0 not in threshold_values:
        raise ValueError("Thresholds must include the baseline-equivalent 0.0 bound")
    if len(set(threshold_values)) != len(threshold_values):
        raise ValueError("Thresholds must be unique")
    if any(
        isinstance(threshold, bool)
        or not math.isfinite(threshold)
        or threshold < 0
        for threshold in threshold_values
    ):
        raise ValueError("Thresholds must be finite and non-negative")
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
    baseline_equivalence_checks = 0

    for scenario_name, arrival_rate in scenarios:
        per_seed: list[dict[str, object]] = []
        baseline_runs: list[_ThresholdRun] = []
        runs_by_threshold: dict[float, list[_ThresholdRun]] = {
            threshold: [] for threshold in threshold_values
        }
        for seed in seed_values:
            seed_config = replace(
                config,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
            )
            baseline_run = _run_dispatcher(
                seed_config,
                BaselineDispatcher(),
                sla_minutes,
            )
            baseline_runs.append(baseline_run)
            threshold_results: dict[str, object] = {}
            for threshold in threshold_values:
                threshold_run = _run_dispatcher(
                    seed_config,
                    FairnessAwareDispatcher(
                        pickup_eta_eligibility_bound_minutes=threshold
                    ),
                    sla_minutes,
                )
                fingerprint_checks += 1
                if threshold_run.scenario_fingerprint != baseline_run.scenario_fingerprint:
                    raise RuntimeError(
                        f"Scenario fingerprint mismatch for seed {seed}, "
                        f"scenario {scenario_name}, threshold {threshold}"
                    )
                trace_matches = (
                    threshold_run.assignment_trace
                    == baseline_run.assignment_trace
                )
                if threshold == 0.0:
                    baseline_equivalence_checks += 1
                    if not trace_matches:
                        raise RuntimeError(
                            "The 0.0-minute threshold did not reproduce "
                            f"baseline assignments for seed {seed} in {scenario_name}"
                        )
                runs_by_threshold[threshold].append(threshold_run)
                threshold_summary = _run_summary(threshold_run)
                threshold_summary.update(
                    {
                        "assignment_trace_matches_baseline": trace_matches,
                        "metrics_minus_baseline": _delta(
                            baseline_run.metrics,
                            threshold_run.metrics,
                        ),
                    }
                )
                threshold_results[_threshold_key(threshold)] = threshold_summary

            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": baseline_run.scenario_fingerprint,
                    "baseline": _run_summary(baseline_run),
                    "thresholds": threshold_results,
                }
            )

        baseline_aggregate = _aggregate_runs(baseline_runs)
        threshold_aggregates = {}
        for threshold in threshold_values:
            aggregate = _aggregate_runs(runs_by_threshold[threshold])
            threshold_aggregates[_threshold_key(threshold)] = {
                "eligibility_bound_minutes": threshold,
                "aggregate": aggregate,
                "aggregate_metrics_minus_baseline": _delta(
                    baseline_aggregate,
                    aggregate,
                ),
            }
        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "baseline": baseline_aggregate,
                "thresholds": threshold_aggregates,
            },
        }

    return {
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
            "pickup_eta_eligibility_bounds_minutes": list(threshold_values),
        },
        "policies": {
            "baseline": "BaselineDispatcher",
            "thresholds": "FairnessAwareDispatcher",
            "store_selection": "BaselineRandomStorePolicy for every run",
        },
        "metric_definitions": {
            "average_delivery_time_minutes": (
                "Mean creation-to-delivery time among completed orders."
            ),
            "p95_delivery_time_minutes": (
                "Nearest-rank P95 of completed-order delivery times."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "rider_busy_time_stddev_minutes": (
                "Population standard deviation of each seed's per-rider busy "
                "minutes; aggregate is the mean of per-seed standard deviations."
            ),
            "rider_busy_time_coefficient_of_variation": (
                "Per-seed busy-time standard deviation divided by mean; aggregate "
                "is the mean of per-seed coefficients."
            ),
            "rider_busy_time_distribution": (
                "Minimum, median, and maximum busy minutes across riders in one seed."
            ),
            "pooled_rider_busy_time_distribution_across_seed_runs": (
                "Minimum, median, and maximum over every rider-by-seed busy-time "
                "observation in the scenario."
            ),
            "rider_busy_minutes": (
                "Assignment start through delivery, or through the simulation "
                "cutoff for an unfinished active assignment."
            ),
            "pickup_eta": (
                "Selected-rider pickup ETA measured with the simulator's distance "
                "and speed conventions."
            ),
            "decision_latency": (
                "Wall-clock time inside the dispatcher call; observation overhead "
                "is excluded."
            ),
            "baseline_equivalent_bound": (
                "At 0.0 minutes, the fairness-aware dispatcher selects minimum ETA, "
                "then rider ID, matching BaselineDispatcher."
            ),
        },
        "scenario_fairness": {
            "matched_fingerprint_checks": fingerprint_checks,
            "fingerprint_matches_required": True,
            "fingerprint_includes_config_initial_inventory_and_order_requests": True,
            "zero_bound_baseline_assignment_checks": baseline_equivalence_checks,
        },
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired fairness-threshold sensitivity experiment."
    )
    default_output = (
        Path(__file__).resolve().parents[2]
        / "fairness-threshold-sensitivity-30-seeds.json"
    )
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing experiment artifact: {args.output}")
    report = run_fairness_threshold_sensitivity()
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
