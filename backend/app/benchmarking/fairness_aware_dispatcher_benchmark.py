from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean, pstdev
from typing import Sequence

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
    Position,
    haversine_distance_km,
)
from app.optimization.dispatch_context import DispatchContext
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation.engine import (
    DigitalTwin,
    OrderStatus,
    SimulationConfig,
    SimulationResult,
)

DEFAULT_SEEDS = tuple(range(1, 31))
DEFAULT_CONFIG = SimulationConfig(
    duration_minutes=240,
    seed=42,
    arrival_rate_per_hour=24,
    pickers_per_store=2,
    rider_speed_kmph=18,
)
DEFAULT_HIGHER_LOAD_ARRIVAL_RATE = 48.0
DEFAULT_SLA_MINUTES = 30.0
POLICY_NAMES = ("baseline", "fairness_aware")
METRIC_DIRECTIONS = {
    "average_delivery_time_minutes": "lower",
    "p95_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "average_delivery_distance_km": "lower",
    "completed_orders": "higher",
    "unfinished_orders": "lower",
    "stockout_orders": "lower",
    "rider_busy_time_stddev_minutes": "lower",
    "rider_busy_time_coefficient_of_variation": "lower",
    "max_min_busy_time_ratio": "lower",
    "average_pickup_eta_minutes": "lower",
    "p95_pickup_eta_minutes": "lower",
    "average_dispatch_decision_latency_ms": "lower",
    "p95_dispatch_decision_latency_ms": "lower",
}
DELIVERY_PERFORMANCE_METRICS = (
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "average_delivery_distance_km",
    "completed_orders",
    "unfinished_orders",
    "stockout_orders",
    "average_pickup_eta_minutes",
    "p95_pickup_eta_minutes",
)
WORKLOAD_FAIRNESS_METRICS = (
    "rider_busy_time_stddev_minutes",
    "rider_busy_time_coefficient_of_variation",
    "max_min_busy_time_ratio",
)


class _ObservedDispatchPolicy:
    def __init__(self, policy: DispatchPolicy) -> None:
        self.policy = policy
        self.decision_latencies_ms: list[float] = []
        self.selected_pickup_etas_minutes: list[float] = []

    def select_rider_from_context(
        self,
        context: DispatchContext,
    ) -> DispatchRider | None:
        started_at = time.perf_counter_ns()
        try:
            selected_rider = self.policy.select_rider_from_context(context)
        finally:
            elapsed_ms = (time.perf_counter_ns() - started_at) / 1_000_000
            self.decision_latencies_ms.append(elapsed_ms)
        if selected_rider is not None:
            available_rider = next(
                (
                    rider
                    for rider in context.available_riders
                    if rider.id == selected_rider.id
                ),
                None,
            )
            if available_rider is not None:
                pickup_distance_km = haversine_distance_km(
                    available_rider.position,
                    context.ready_order.store.position,
                )
                self.selected_pickup_etas_minutes.append(
                    pickup_distance_km / context.rider_speed_kmph * 60
                )
        return selected_rider

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        del order_id, pickup_position, available_riders
        raise RuntimeError("Benchmark dispatcher requires a dispatch context")


@dataclass(frozen=True)
class _PolicyRun:
    metrics: dict[str, int | float | None]
    raw_metrics: dict[str, int | float]
    delivery_times: tuple[float, ...]
    pickup_etas_minutes: tuple[float, ...]
    decision_latencies_ms: tuple[float, ...]
    rider_busy_minutes: tuple[float, ...]
    scenario_fingerprint: str


def _rider_busy_minutes(result: SimulationResult) -> tuple[float, ...]:
    orders_by_id = {order.id: order for order in result.orders}
    busy_minutes = {rider.id: 0.0 for rider in result.riders}
    for assignment in result.dispatch_metrics.assignments:
        order = orders_by_id[assignment.order_id]
        end_time = (
            order.delivered_at
            if order.delivered_at is not None
            else result.config.duration_minutes
        )
        busy_minutes[assignment.rider_id] += max(
            0.0,
            end_time - assignment.time_minutes,
        )
    return tuple(busy_minutes[rider.id] for rider in result.riders)


def _workload_metrics(
    rider_busy_minutes: Sequence[float],
) -> dict[str, float | None]:
    if not rider_busy_minutes:
        return {
            "mean_rider_busy_minutes": None,
            "rider_busy_time_stddev_minutes": None,
            "rider_busy_time_coefficient_of_variation": None,
            "min_rider_busy_minutes": None,
            "max_rider_busy_minutes": None,
            "max_min_busy_time_ratio": None,
        }

    average_busy_minutes = mean(rider_busy_minutes)
    standard_deviation = pstdev(rider_busy_minutes)
    minimum_busy_minutes = min(rider_busy_minutes)
    maximum_busy_minutes = max(rider_busy_minutes)
    return {
        "mean_rider_busy_minutes": average_busy_minutes,
        "rider_busy_time_stddev_minutes": standard_deviation,
        "rider_busy_time_coefficient_of_variation": (
            standard_deviation / average_busy_minutes
            if average_busy_minutes > 0
            else None
        ),
        "min_rider_busy_minutes": minimum_busy_minutes,
        "max_rider_busy_minutes": maximum_busy_minutes,
        "max_min_busy_time_ratio": (
            maximum_busy_minutes / minimum_busy_minutes
            if minimum_busy_minutes > 0
            else None
        ),
    }


def _run_policy(
    config: SimulationConfig,
    policy: DispatchPolicy,
    sla_minutes: float,
) -> _PolicyRun:
    observed_policy = _ObservedDispatchPolicy(policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=observed_policy,
        store_selection_policy=BaselineRandomStorePolicy(),
    )
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    result = twin.run()
    metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        observed_policy.decision_latencies_ms,
        sla_minutes,
    )
    stockout_orders = sum(
        order.status is OrderStatus.OUT_OF_STOCK
        for order in result.orders
    )
    metrics["stockout_orders"] = stockout_orders
    metrics["stockout_rate"] = (
        stockout_orders / metrics["generated_orders"]
        if metrics["generated_orders"]
        else None
    )
    metrics["average_pickup_eta_minutes"] = (
        mean(observed_policy.selected_pickup_etas_minutes)
        if observed_policy.selected_pickup_etas_minutes
        else None
    )
    metrics["p95_pickup_eta_minutes"] = _percentile_nearest_rank(
        observed_policy.selected_pickup_etas_minutes,
        95,
    )
    metrics["average_dispatch_decision_latency_ms"] = (
        mean(observed_policy.decision_latencies_ms)
        if observed_policy.decision_latencies_ms
        else None
    )
    metrics["p95_dispatch_decision_latency_ms"] = _percentile_nearest_rank(
        observed_policy.decision_latencies_ms,
        95,
    )
    workload_metrics = _workload_metrics(_rider_busy_minutes(result))
    metrics.update(workload_metrics)
    raw_metrics["stockout_orders"] = stockout_orders
    return _PolicyRun(
        metrics=metrics,
        raw_metrics=raw_metrics,
        delivery_times=delivery_times,
        pickup_etas_minutes=tuple(observed_policy.selected_pickup_etas_minutes),
        decision_latencies_ms=tuple(observed_policy.decision_latencies_ms),
        rider_busy_minutes=_rider_busy_minutes(result),
        scenario_fingerprint=_scenario_fingerprint(result, initial_inventory),
    )


def _difference(
    baseline: dict[str, int | float | None],
    fairness: dict[str, int | float | None],
) -> dict[str, float | None]:
    return {
        metric: (
            round(float(fairness[metric]) - float(baseline[metric]), 6)
            if baseline.get(metric) is not None
            and fairness.get(metric) is not None
            else None
        )
        for metric in METRIC_DIRECTIONS
    }


def _win_loss_tie_counts(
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
        for metric, direction in METRIC_DIRECTIONS.items()
    }
    for seed_result in per_seed:
        baseline = seed_result["baseline"]
        fairness = seed_result["fairness_aware"]
        for metric, direction in METRIC_DIRECTIONS.items():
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


def _aggregate(
    runs: Sequence[_PolicyRun],
) -> dict[str, int | float | None]:
    aggregate = _aggregate_metrics(
        [run.raw_metrics for run in runs],
        [run.delivery_times for run in runs],
    )
    generated_orders = sum(run.raw_metrics["generated_orders"] for run in runs)
    stockout_orders = sum(run.raw_metrics["stockout_orders"] for run in runs)
    pickup_etas = [
        eta for run in runs for eta in run.pickup_etas_minutes
    ]
    decision_latencies = [
        latency for run in runs for latency in run.decision_latencies_ms
    ]
    aggregate.update(
        {
            "stockout_orders": stockout_orders,
            "stockout_rate": (
                stockout_orders / generated_orders if generated_orders else None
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
            "mean_rider_busy_minutes": mean(
                run.metrics["mean_rider_busy_minutes"]
                for run in runs
                if run.metrics["mean_rider_busy_minutes"] is not None
            )
            if runs
            else None,
            "rider_busy_time_stddev_minutes": mean(
                run.metrics["rider_busy_time_stddev_minutes"]
                for run in runs
                if run.metrics["rider_busy_time_stddev_minutes"] is not None
            )
            if runs
            else None,
            "rider_busy_time_coefficient_of_variation": mean(
                run.metrics["rider_busy_time_coefficient_of_variation"]
                for run in runs
                if run.metrics["rider_busy_time_coefficient_of_variation"]
                is not None
            )
            if any(
                run.metrics["rider_busy_time_coefficient_of_variation"]
                is not None
                for run in runs
            )
            else None,
            "mean_min_rider_busy_minutes": mean(
                run.metrics["min_rider_busy_minutes"]
                for run in runs
                if run.metrics["min_rider_busy_minutes"] is not None
            )
            if runs
            else None,
            "mean_max_rider_busy_minutes": mean(
                run.metrics["max_rider_busy_minutes"]
                for run in runs
                if run.metrics["max_rider_busy_minutes"] is not None
            )
            if runs
            else None,
            "mean_max_min_busy_time_ratio": (
                mean(
                    run.metrics["max_min_busy_time_ratio"]
                    for run in runs
                    if run.metrics["max_min_busy_time_ratio"] is not None
                )
                if any(
                    run.metrics["max_min_busy_time_ratio"] is not None
                    for run in runs
                )
                else None
            ),
            "max_min_busy_time_ratio_defined_seeds": sum(
                run.metrics["max_min_busy_time_ratio"] is not None
                for run in runs
            ),
        }
    )
    return aggregate


def run_fairness_aware_dispatcher_benchmark(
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
    matched_seed_pairs = 0
    policy_factories = {
        "baseline": BaselineDispatcher,
        "fairness_aware": FairnessAwareDispatcher,
    }

    for scenario_name, arrival_rate in scenarios:
        per_seed: list[dict[str, object]] = []
        runs_by_policy: dict[str, list[_PolicyRun]] = {
            name: [] for name in POLICY_NAMES
        }
        for seed in seed_values:
            seed_config = replace(
                config,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
            )
            policy_runs = {
                name: _run_policy(
                    seed_config,
                    policy_factories[name](),
                    sla_minutes,
                )
                for name in POLICY_NAMES
            }
            fingerprints = {
                name: run.scenario_fingerprint
                for name, run in policy_runs.items()
            }
            if len(set(fingerprints.values())) != 1:
                raise RuntimeError(
                    f"Policies received different scenarios for seed {seed} "
                    f"in {scenario_name}: {fingerprints}"
                )
            matched_seed_pairs += 1
            for name in POLICY_NAMES:
                runs_by_policy[name].append(policy_runs[name])
            baseline_metrics = policy_runs["baseline"].metrics
            fairness_metrics = policy_runs["fairness_aware"].metrics
            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": fingerprints["baseline"],
                    "baseline": baseline_metrics,
                    "fairness_aware": fairness_metrics,
                    "fairness_aware_minus_baseline": _difference(
                        baseline_metrics,
                        fairness_metrics,
                    ),
                }
            )

        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "policies": {
                    name: _aggregate(runs_by_policy[name])
                    for name in POLICY_NAMES
                },
                "win_tie_loss_by_seed": _win_loss_tie_counts(per_seed),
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
        },
        "policies": {
            "baseline": "BaselineDispatcher",
            "fairness_aware": "FairnessAwareDispatcher",
            "store_selection": "BaselineRandomStorePolicy for both policies",
        },
        "metric_groups": {
            "delivery_performance": list(DELIVERY_PERFORMANCE_METRICS),
            "workload_fairness": list(WORKLOAD_FAIRNESS_METRICS),
        },
        "metric_definitions": {
            "average_delivery_time_minutes": (
                "Mean creation-to-delivery time among completed orders."
            ),
            "p95_delivery_time_minutes": (
                "Nearest-rank P95 of completed-order delivery times."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders; "
                "unfinished and out-of-stock orders count as misses."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff."
            ),
            "stockout_orders": (
                "Orders with OUT_OF_STOCK status at the simulation cutoff."
            ),
            "rider_busy_time_stddev_minutes": (
                "Population standard deviation across all riders in one seed; "
                "aggregate value is the mean of per-seed fleet standard deviations."
            ),
            "rider_busy_time_coefficient_of_variation": (
                "Per-seed fleet busy-time standard deviation divided by mean busy "
                "time; aggregate is the mean across seeds."
            ),
            "max_min_busy_time_ratio": (
                "Per-seed maximum rider busy minutes divided by minimum; undefined "
                "when any rider has zero busy minutes. Aggregate averages defined "
                "seed ratios and reports their count."
            ),
            "rider_busy_minutes": (
                "Assignment start through delivery, or through the simulation "
                "cutoff for an unfinished active assignment."
            ),
            "average_pickup_eta_minutes": (
                "Mean ETA for the selected rider at each dispatch, using the "
                "simulator's haversine distance and rider speed."
            ),
            "p95_pickup_eta_minutes": (
                "Nearest-rank P95 of selected-rider pickup ETAs."
            ),
            "average_dispatch_decision_latency_ms": (
                "Mean wall-clock duration inside the dispatch policy call."
            ),
            "p95_dispatch_decision_latency_ms": (
                "Nearest-rank P95 wall-clock duration inside the dispatch policy call."
            ),
            "win_tie_loss": (
                "Per-seed metric comparison; ties use absolute/relative tolerance "
                "1e-9. Lower or higher is selected by the metric direction."
            ),
        },
        "scenario_fairness": {
            "matched_seed_pairs": matched_seed_pairs,
            "fingerprint_matches_required": True,
            "fingerprint_includes_config_initial_inventory_and_order_requests": True,
        },
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired baseline versus fairness-aware dispatch benchmark."
    )
    default_output = (
        Path(__file__).resolve().parents[2]
        / "fairness-aware-dispatcher-benchmark-30-seeds.json"
    )
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing benchmark artifact: {args.output}")
    report = run_fairness_aware_dispatcher_benchmark()
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
