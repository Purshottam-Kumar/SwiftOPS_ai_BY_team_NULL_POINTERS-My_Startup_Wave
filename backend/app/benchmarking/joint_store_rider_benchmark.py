from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import replace
from pathlib import Path
from statistics import mean, median
from typing import Sequence

from app.benchmarking.runner import (
    _TimedDispatchPolicy,
    _aggregate_metrics,
    _collect_metrics,
)
from app.benchmarking.store_selection_benchmark import (
    _picker_wait_observations,
    _scenario_fingerprint,
)
from app.optimization.baseline import BaselineDispatcher, DispatchPolicy
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryAwareStoreSelectionPolicy,
    StoreInventory,
    StoreSelectionOrder,
    StoreSelectionPolicy,
    StoreSelectionResult,
)
from app.optimization.dispatch_context import StoreSelectionContext
from app.simulation.engine import DigitalTwin, SimulationConfig, SimulationResult
from app.simulation.picker_workload import PickerWorkloadSnapshot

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
POLICY_NAMES = ("baseline", "inventory_aware", "joint_store_rider")
METRICS_TO_COMPARE = (
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "average_delivery_distance_km",
    "completed_orders",
    "unfinished_orders",
    "stockout_rate",
    "average_picker_wait_minutes",
    "dispatch_decision_latency_ms",
    "store_selection_decision_latency_ms",
    "overall_decision_latency_ms",
)
WIN_METRICS = {
    "average_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "average_delivery_distance_km": "lower",
}


class _TimedStoreSelectionPolicy:
    def __init__(self, policy: StoreSelectionPolicy) -> None:
        self.policy = policy
        self.decision_latencies_ms: list[float] = []

    @property
    def name(self) -> str:
        return self.policy.name

    def select_store(
        self,
        order: StoreSelectionOrder,
        stores: Sequence[StoreInventory],
        *,
        picker_workloads: Sequence[PickerWorkloadSnapshot],
        rider_speed_kmph: float,
        context: StoreSelectionContext | None = None,
    ) -> StoreSelectionResult:
        started_at = time.perf_counter_ns()
        try:
            return self.policy.select_store(
                order,
                stores,
                picker_workloads=picker_workloads,
                rider_speed_kmph=rider_speed_kmph,
                context=context,
            )
        finally:
            elapsed_ms = (time.perf_counter_ns() - started_at) / 1_000_000
            self.decision_latencies_ms.append(elapsed_ms)


def _policy_pair(
    policy_name: str,
) -> tuple[StoreSelectionPolicy, DispatchPolicy]:
    if policy_name == "baseline":
        return BaselineRandomStorePolicy(), BaselineDispatcher()
    if policy_name == "inventory_aware":
        return InventoryAwareStoreSelectionPolicy(), BaselineDispatcher()
    if policy_name == "joint_store_rider":
        policy = JointStoreRiderPolicy()
        return policy, policy
    raise ValueError(f"Unknown benchmark policy: {policy_name}")


def _collect_policy_metrics(
    result: SimulationResult,
    dispatch_latencies_ms: Sequence[float],
    store_selection_latencies_ms: Sequence[float],
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
]:
    metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        dispatch_latencies_ms,
        sla_minutes,
    )
    picker_waits = _picker_wait_observations(result)
    generated_orders = metrics["generated_orders"]
    out_of_stock_orders = metrics["out_of_stock_orders"]
    dispatch_latency_total_ms = sum(dispatch_latencies_ms)
    store_latency_total_ms = sum(store_selection_latencies_ms)
    dispatch_decision_count = len(dispatch_latencies_ms)
    store_selection_decision_count = len(store_selection_latencies_ms)
    overall_decision_count = (
        dispatch_decision_count + store_selection_decision_count
    )
    overall_latency_total_ms = (
        dispatch_latency_total_ms + store_latency_total_ms
    )

    metrics["stockout_rate"] = (
        out_of_stock_orders / generated_orders if generated_orders else None
    )
    metrics["average_picker_wait_minutes"] = (
        mean(picker_waits) if picker_waits else None
    )
    metrics["picker_wait_observations"] = len(picker_waits)
    metrics["store_selection_decision_latency_ms"] = (
        store_latency_total_ms / store_selection_decision_count
        if store_selection_decision_count
        else None
    )
    metrics["store_selection_decision_count"] = store_selection_decision_count
    metrics["overall_decision_latency_ms"] = (
        overall_latency_total_ms / overall_decision_count
        if overall_decision_count
        else None
    )
    metrics["overall_decision_count"] = overall_decision_count

    raw_metrics["picker_wait_total_minutes"] = sum(picker_waits)
    raw_metrics["picker_wait_observations"] = len(picker_waits)
    raw_metrics["store_selection_latency_total_ms"] = store_latency_total_ms
    raw_metrics["store_selection_decision_count"] = store_selection_decision_count
    raw_metrics["overall_decision_latency_total_ms"] = overall_latency_total_ms
    raw_metrics["overall_decision_count"] = overall_decision_count
    return metrics, raw_metrics, delivery_times


def _run_policy(
    config: SimulationConfig,
    store_selection_policy: StoreSelectionPolicy,
    dispatch_policy: DispatchPolicy,
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
    str,
]:
    timed_store_policy = _TimedStoreSelectionPolicy(store_selection_policy)
    timed_dispatch_policy = _TimedDispatchPolicy(dispatch_policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=timed_dispatch_policy,
        store_selection_policy=timed_store_policy,
    )
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    result = twin.run()
    metrics, raw_metrics, delivery_times = _collect_policy_metrics(
        result,
        timed_dispatch_policy.decision_latencies_ms,
        timed_store_policy.decision_latencies_ms,
        sla_minutes,
    )
    return (
        metrics,
        raw_metrics,
        delivery_times,
        _scenario_fingerprint(result, initial_inventory),
    )


def _paired_difference(
    left: dict[str, int | float | None],
    right: dict[str, int | float | None],
) -> dict[str, float | None]:
    return {
        metric: (
            round(float(left[metric]) - float(right[metric]), 6)
            if left.get(metric) is not None and right.get(metric) is not None
            else None
        )
        for metric in METRICS_TO_COMPARE
    }


def _difference_summary(
    differences: Sequence[dict[str, float | None]],
) -> dict[str, dict[str, float | int | None]]:
    summary: dict[str, dict[str, float | int | None]] = {}
    for metric in METRICS_TO_COMPARE:
        values = [
            item[metric]
            for item in differences
            if item[metric] is not None
        ]
        summary[metric] = {
            "mean": round(mean(values), 6) if values else None,
            "median": round(median(values), 6) if values else None,
            "negative_count": sum(value < 0 for value in values),
            "zero_count": sum(value == 0 for value in values),
            "positive_count": sum(value > 0 for value in values),
        }
    return summary


def _aggregate_policy_metrics(
    raw_metrics: Sequence[dict[str, int | float]],
    delivery_times: Sequence[Sequence[float]],
) -> dict[str, int | float | None]:
    aggregate = _aggregate_metrics(raw_metrics, delivery_times)
    generated = sum(item["generated_orders"] for item in raw_metrics)
    out_of_stock = sum(item["out_of_stock_orders"] for item in raw_metrics)
    picker_wait_count = sum(
        item["picker_wait_observations"] for item in raw_metrics
    )
    picker_wait_total = sum(
        item["picker_wait_total_minutes"] for item in raw_metrics
    )
    store_selection_count = sum(
        item["store_selection_decision_count"] for item in raw_metrics
    )
    store_selection_latency_total = sum(
        item["store_selection_latency_total_ms"] for item in raw_metrics
    )
    overall_decision_count = sum(
        item["overall_decision_count"] for item in raw_metrics
    )
    overall_latency_total = sum(
        item["overall_decision_latency_total_ms"] for item in raw_metrics
    )
    aggregate.update(
        {
            "stockout_rate": out_of_stock / generated if generated else None,
            "average_picker_wait_minutes": (
                picker_wait_total / picker_wait_count
                if picker_wait_count
                else None
            ),
            "picker_wait_observations": picker_wait_count,
            "store_selection_decision_latency_ms": (
                store_selection_latency_total / store_selection_count
                if store_selection_count
                else None
            ),
            "store_selection_decision_count": store_selection_count,
            "overall_decision_latency_ms": (
                overall_latency_total / overall_decision_count
                if overall_decision_count
                else None
            ),
            "overall_decision_count": overall_decision_count,
        }
    )
    return aggregate


def _win_summary(
    per_seed: Sequence[dict[str, object]],
) -> dict[str, object]:
    summary: dict[str, object] = {}
    for metric, direction in WIN_METRICS.items():
        strict_wins = {name: 0 for name in POLICY_NAMES}
        best_tie_counts = {name: 0 for name in POLICY_NAMES}
        ties = 0
        evaluated = 0
        pairwise = {
            f"{left}_vs_{right}": {
                f"{left}_wins": 0,
                f"{right}_wins": 0,
                "ties": 0,
            }
            for index, left in enumerate(POLICY_NAMES)
            for right in POLICY_NAMES[index + 1 :]
        }
        for seed_result in per_seed:
            policy_results = seed_result["policies"]
            values = {
                name: policy_results[name].get(metric)
                for name in POLICY_NAMES
            }
            valid = {
                name: float(value)
                for name, value in values.items()
                if value is not None
            }
            if len(valid) != len(POLICY_NAMES):
                continue
            evaluated += 1
            best_value = (
                min(valid.values()) if direction == "lower" else max(valid.values())
            )
            winners = [name for name, value in valid.items() if value == best_value]
            if len(winners) == 1:
                strict_wins[winners[0]] += 1
            else:
                ties += 1
                for winner in winners:
                    best_tie_counts[winner] += 1

            for pair_name, pair_result in pairwise.items():
                left, right = pair_name.split("_vs_")
                if values[left] == values[right]:
                    pair_result["ties"] += 1
                elif (
                    values[left] < values[right]
                    if direction == "lower"
                    else values[left] > values[right]
                ):
                    pair_result[f"{left}_wins"] += 1
                else:
                    pair_result[f"{right}_wins"] += 1
        summary[metric] = {
            "direction": direction,
            "evaluated_seed_count": evaluated,
            "strict_wins": strict_wins,
            "ties_for_best": ties,
            "policies_sharing_best": best_tie_counts,
            "pairwise": pairwise,
        }
    return summary


def run_joint_store_rider_benchmark(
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
    scenario_results: dict[str, object] = {}
    verified_triplet_count = 0

    for scenario_name, arrival_rate in scenarios:
        per_seed: list[dict[str, object]] = []
        raw_by_policy: dict[str, list[dict[str, int | float]]] = {
            name: [] for name in POLICY_NAMES
        }
        delivery_times_by_policy: dict[str, list[tuple[float, ...]]] = {
            name: [] for name in POLICY_NAMES
        }

        for seed in seed_values:
            seed_config = replace(
                config,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
            )
            metrics_by_policy = {}
            fingerprints = {}
            for policy_name in POLICY_NAMES:
                store_policy, dispatch_policy = _policy_pair(policy_name)
                metrics, raw_metrics, delivery_times, fingerprint = _run_policy(
                    seed_config,
                    store_policy,
                    dispatch_policy,
                    sla_minutes,
                )
                metrics_by_policy[policy_name] = metrics
                fingerprints[policy_name] = fingerprint
                raw_by_policy[policy_name].append(raw_metrics)
                delivery_times_by_policy[policy_name].append(delivery_times)

            if len(set(fingerprints.values())) != 1:
                raise RuntimeError(
                    f"Policies received different exogenous scenarios for "
                    f"seed {seed} in {scenario_name}: {fingerprints}"
                )
            verified_triplet_count += 1
            pairwise_differences = {
                f"{left}_minus_{right}": _paired_difference(
                    metrics_by_policy[left],
                    metrics_by_policy[right],
                )
                for index, left in enumerate(POLICY_NAMES)
                for right in POLICY_NAMES[index + 1 :]
            }
            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": fingerprints[POLICY_NAMES[0]],
                    "scenario_fingerprints": fingerprints,
                    "policies": metrics_by_policy,
                    "pairwise_differences": pairwise_differences,
                }
            )

        aggregate_by_policy = {
            name: _aggregate_policy_metrics(
                raw_by_policy[name],
                delivery_times_by_policy[name],
            )
            for name in POLICY_NAMES
        }
        aggregate_pairwise_differences = {
            f"{left}_minus_{right}": _paired_difference(
                aggregate_by_policy[left],
                aggregate_by_policy[right],
            )
            for index, left in enumerate(POLICY_NAMES)
            for right in POLICY_NAMES[index + 1 :]
        }
        scenario_results[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "policies": aggregate_by_policy,
                "pairwise_differences": aggregate_pairwise_differences,
                "paired_seed_difference_summary": {
                    pair_name: _difference_summary(
                        [
                            seed_result["pairwise_differences"][pair_name]
                            for seed_result in per_seed
                        ]
                    )
                    for pair_name in aggregate_pairwise_differences
                },
                "wins_by_seed": _win_summary(per_seed),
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
            "baseline": "BaselineRandomStorePolicy + BaselineDispatcher",
            "inventory_aware": (
                "InventoryAwareStoreSelectionPolicy + BaselineDispatcher"
            ),
            "joint_store_rider": (
                "JointStoreRiderPolicy for store selection and dispatch"
            ),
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
                "out-of-stock and unfinished orders are misses."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff."
            ),
            "stockout_rate": (
                "Orders in OUT_OF_STOCK state at the cutoff divided by generated "
                "orders."
            ),
            "average_picker_wait_minutes": (
                "Mean creation-to-picker-start time for orders that entered picking."
            ),
            "dispatch_decision_latency_ms": (
                "Mean wall-clock time in the rider-selection policy call."
            ),
            "store_selection_decision_latency_ms": (
                "Mean wall-clock time in the store-selection policy call."
            ),
            "overall_decision_latency_ms": (
                "Mean wall-clock time per store-selection or rider-selection call."
            ),
            "paired_differences": (
                "For left_minus_right, subtract the right policy's metric from the "
                "left policy's metric."
            ),
        },
        "win_counting": {
            "strict_win": (
                "A policy is counted as a strict win when it is uniquely best for "
                "that metric on a paired seed."
            ),
            "ties": (
                "Exact equal values are counted as ties; shared-best policies are "
                "listed separately and are not added to strict wins."
            ),
            "directions": WIN_METRICS,
        },
        "scenario_fairness": {
            "matched_seed_triplets": verified_triplet_count,
            "fingerprint_matches_required": True,
            "fingerprint_includes_config_initial_inventory_and_order_requests": True,
            "fingerprint_excludes_selected_store": True,
        },
        "scenarios": scenario_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired benchmark for joint store-rider selection."
    )
    default_output = (
        Path(__file__).resolve().parents[2]
        / "joint-store-rider-benchmark-30-seeds.json"
    )
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing benchmark artifact: {args.output}")

    report = run_joint_store_rider_benchmark()
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
