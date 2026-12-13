from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Sequence

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    _rider_busy_minutes,
    _workload_metrics,
)
from app.benchmarking.runner import _collect_metrics, _percentile_nearest_rank
from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.optimization.baseline import BaselineDispatcher
from app.simulation.engine import DemandSurgeConfig, DigitalTwin, SimulationConfig
from app.simulation.repositioning import RepositioningConfig

DEFAULT_SEEDS: tuple[int, ...] = tuple(range(1, 31))
DEFAULT_SLA_MINUTES = 30.0
DEFAULT_DURATION_MINUTES = 240.0
DEFAULT_ARRIVAL_RATE = 24.0
DEFAULT_OUTPUT_NAME = "localized-demand-repositioning-30-seeds.json"

DEFAULT_SURGE = DemandSurgeConfig(
    enabled=True,
    target_store_id="DS-01",
    start_minutes=60.0,
    end_minutes=120.0,
    target_store_probability=0.60,
)

REPORTED_METRICS: tuple[str, ...] = (
    "average_pickup_eta_minutes",
    "p95_pickup_eta_minutes",
    "surge_window_average_pickup_eta_minutes",
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "completed_orders",
    "unfinished_orders",
    "delivery_distance_km",
    "repositioning_distance_km",
    "total_rider_distance_km",
    "rider_utilization",
    "rider_busy_time_coefficient_of_variation",
    "repositioning_count",
)


@dataclass(frozen=True)
class LocalizedScenarioSpec:
    name: str
    rider_count: int
    arrival_rate_per_hour: float
    demand_surge: DemandSurgeConfig | None = None


DEFAULT_LOCALIZED_SCENARIOS: tuple[LocalizedScenarioSpec, ...] = (
    LocalizedScenarioSpec("uniform_normal", 30, DEFAULT_ARRIVAL_RATE, None),
    LocalizedScenarioSpec("surge_30_riders", 30, DEFAULT_ARRIVAL_RATE, DEFAULT_SURGE),
    LocalizedScenarioSpec("surge_15_riders", 15, DEFAULT_ARRIVAL_RATE, DEFAULT_SURGE),
)


def _summarize(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {"count": 0, "mean": None, "median": None, "stddev": None}
    return {
        "count": len(values),
        "mean": round(mean(values), 6),
        "median": round(median(values), 6),
        "stddev": round(pstdev(values), 6),
    }


def _run_arm(
    config: SimulationConfig,
    *,
    demand_surge: DemandSurgeConfig | None,
    repositioning: RepositioningConfig,
    sla_minutes: float,
) -> tuple[dict[str, float | int | None], str]:
    twin = DigitalTwin(
        config,
        dispatch_policy=BaselineDispatcher(),
        repositioning=repositioning,
        demand_surge=demand_surge,
    )
    initial_inventory = {s.id: dict(s.inventory) for s in twin.stores}
    result = twin.run()
    metrics, _, _ = _collect_metrics(result, (), sla_minutes)
    workload = _workload_metrics(_rider_busy_minutes(result))

    pickup_etas = [
        assignment.pickup_distance_km / config.rider_speed_kmph * 60
        for assignment in result.dispatch_metrics.assignments
    ]
    orders_by_id = {order.id: order for order in result.orders}
    surge_start = demand_surge.start_minutes if demand_surge and demand_surge.enabled else 60.0
    surge_end = demand_surge.end_minutes if demand_surge and demand_surge.enabled else 120.0
    surge_pickup_etas = [
        assignment.pickup_distance_km / config.rider_speed_kmph * 60
        for assignment in result.dispatch_metrics.assignments
        if surge_start <= orders_by_id[assignment.order_id].created_at < surge_end
    ]

    delivery_distance = float(result.dispatch_metrics.total_distance_km)
    repositioning_distance = sum(r.repositioning_distance_km for r in result.riders)
    repositioning_count = sum(r.repositioning_count for r in result.riders)

    arm_metrics: dict[str, float | int | None] = {
        "average_pickup_eta_minutes": (
            mean(pickup_etas) if pickup_etas else None
        ),
        "p95_pickup_eta_minutes": _percentile_nearest_rank(pickup_etas, 95),
        "surge_window_average_pickup_eta_minutes": (
            mean(surge_pickup_etas) if surge_pickup_etas else None
        ),
        "average_delivery_time_minutes": metrics["average_delivery_time_minutes"],
        "p95_delivery_time_minutes": metrics["p95_delivery_time_minutes"],
        "sla_achievement_rate": metrics["sla_achievement_rate"],
        "completed_orders": metrics["completed_orders"],
        "unfinished_orders": metrics["unfinished_orders"],
        "delivery_distance_km": delivery_distance,
        "repositioning_distance_km": repositioning_distance,
        "total_rider_distance_km": delivery_distance + repositioning_distance,
        "rider_utilization": metrics["rider_utilization"],
        "rider_busy_time_coefficient_of_variation": workload[
            "rider_busy_time_coefficient_of_variation"
        ],
        "repositioning_count": repositioning_count,
    }
    return arm_metrics, _scenario_fingerprint(result, initial_inventory)


def run_localized_demand_repositioning_experiment(
    *,
    scenarios: Sequence[LocalizedScenarioSpec] = DEFAULT_LOCALIZED_SCENARIOS,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    repositioning_config: RepositioningConfig | None = None,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
    duration_minutes: float = DEFAULT_DURATION_MINUTES,
) -> dict[str, object]:
    if not scenarios:
        raise ValueError("At least one scenario must be provided")
    if not seeds:
        raise ValueError("At least one seed must be provided")

    repo_on = (
        repositioning_config
        if repositioning_config is not None
        else RepositioningConfig(enabled=True)
    )
    repo_off = replace(repo_on, enabled=False)

    scenario_reports: dict[str, dict[str, object]] = {}
    for scenario in scenarios:
        base_config = SimulationConfig(
            duration_minutes=duration_minutes,
            seed=seeds[0],
            arrival_rate_per_hour=scenario.arrival_rate_per_hour,
            rider_count=scenario.rider_count,
        )
        per_seed: list[dict[str, object]] = []
        for seed in seeds:
            seed_config = replace(base_config, seed=seed)
            off_metrics, off_fp = _run_arm(
                seed_config,
                demand_surge=scenario.demand_surge,
                repositioning=repo_off,
                sla_minutes=sla_minutes,
            )
            on_metrics, on_fp = _run_arm(
                seed_config,
                demand_surge=scenario.demand_surge,
                repositioning=repo_on,
                sla_minutes=sla_minutes,
            )
            if off_fp != on_fp:
                raise RuntimeError(
                    f"Demand fingerprints differed for {scenario.name} seed {seed}"
                )
            diffs = {
                metric: (
                    round(float(on_metrics[metric]) - float(off_metrics[metric]), 6)  # type: ignore[arg-type]
                    if on_metrics[metric] is not None and off_metrics[metric] is not None
                    else None
                )
                for metric in REPORTED_METRICS
            }
            per_seed.append(
                {
                    "seed": seed,
                    "demand_fingerprint": off_fp,
                    "repositioning_off": off_metrics,
                    "repositioning_on": on_metrics,
                    "paired_diff_on_minus_off": diffs,
                }
            )

        agg_off: dict[str, dict[str, float | int | None]] = {}
        agg_on: dict[str, dict[str, float | int | None]] = {}
        agg_diff: dict[str, dict[str, float | int | None]] = {}
        for metric in REPORTED_METRICS:
            agg_off[metric] = _summarize(
                [
                    float(e["repositioning_off"][metric])  # type: ignore[index,arg-type]
                    for e in per_seed
                    if e["repositioning_off"][metric] is not None  # type: ignore[index]
                ]
            )
            agg_on[metric] = _summarize(
                [
                    float(e["repositioning_on"][metric])  # type: ignore[index,arg-type]
                    for e in per_seed
                    if e["repositioning_on"][metric] is not None  # type: ignore[index]
                ]
            )
            agg_diff[metric] = _summarize(
                [
                    float(e["paired_diff_on_minus_off"][metric])  # type: ignore[index,arg-type]
                    for e in per_seed
                    if e["paired_diff_on_minus_off"][metric] is not None  # type: ignore[index]
                ]
            )

        scenario_reports[scenario.name] = {
            "scenario": {
                "name": scenario.name,
                "rider_count": scenario.rider_count,
                "arrival_rate_per_hour": scenario.arrival_rate_per_hour,
                "demand_surge": (
                    asdict(scenario.demand_surge)
                    if scenario.demand_surge is not None
                    else None
                ),
            },
            "aggregate": {
                "repositioning_off": agg_off,
                "repositioning_on": agg_on,
                "paired_diff_on_minus_off": agg_diff,
            },
            "per_seed": per_seed,
        }

    return {
        "duration_minutes": duration_minutes,
        "sla_minutes": sla_minutes,
        "seeds": list(seeds),
        "repositioning_config": asdict(repo_on),
        "scenario_order": [s.name for s in scenarios],
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run paired localized-demand repositioning experiment."
    )
    parser.add_argument("--output", type=str, default=DEFAULT_OUTPUT_NAME)
    args = parser.parse_args()

    report = run_localized_demand_repositioning_experiment()
    encoded = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
