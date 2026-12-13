from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Sequence

from app.benchmarking.policy_comparison import (
    SUPPORTED_COMPARISON_POLICIES,
    compare_dispatch_policies,
)
from app.simulation.engine import SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig

DEFAULT_SEEDS: tuple[int, ...] = tuple(range(1, 11))
DEFAULT_SLA_MINUTES = 30.0
DEFAULT_OUTPUT_NAME = "fleet-capacity-stress-10-seeds.json"
DEFAULT_OUTAGE = RiderDisruptionConfig(
    affected_fraction=0.20,
    start_minutes=60.0,
    duration_minutes=30.0,
)

REPORTED_METRICS: tuple[str, ...] = (
    "rider_utilization",
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "completed_orders",
    "unfinished_orders",
    "out_of_stock_orders",
    "total_delivery_distance_km",
    "rider_busy_time_coefficient_of_variation",
)


@dataclass(frozen=True)
class FleetStressScenario:
    name: str
    rider_count: int
    arrival_rate_per_hour: float
    rider_disruption: RiderDisruptionConfig | None = None


DEFAULT_STRESS_SCENARIOS: tuple[FleetStressScenario, ...] = (
    FleetStressScenario("riders30_rate36", 30, 36.0, None),
    FleetStressScenario("riders30_rate48", 30, 48.0, None),
    FleetStressScenario("riders30_rate60", 30, 60.0, None),
    FleetStressScenario("riders20_rate36", 20, 36.0, None),
    FleetStressScenario("riders20_rate48", 20, 48.0, None),
    FleetStressScenario("riders20_rate60", 20, 60.0, None),
    FleetStressScenario("riders20_rate48_outage20", 20, 48.0, DEFAULT_OUTAGE),
    FleetStressScenario("riders20_rate60_outage20", 20, 60.0, DEFAULT_OUTAGE),
    FleetStressScenario("riders15_rate36", 15, 36.0, None),
    FleetStressScenario("riders15_rate48", 15, 48.0, None),
    FleetStressScenario("riders15_rate60", 15, 60.0, None),
    FleetStressScenario("riders15_rate48_outage20", 15, 48.0, DEFAULT_OUTAGE),
    FleetStressScenario("riders15_rate60_outage20", 15, 60.0, DEFAULT_OUTAGE),
)


def _summarize(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "stddev": None,
        }
    return {
        "count": len(values),
        "mean": round(mean(values), 6),
        "median": round(median(values), 6),
        "stddev": round(pstdev(values), 6),
    }


def run_fleet_capacity_stress_experiment(
    *,
    scenarios: Sequence[FleetStressScenario] = DEFAULT_STRESS_SCENARIOS,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    policies: Sequence[str] = SUPPORTED_COMPARISON_POLICIES,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
    duration_minutes: float = 240.0,
) -> dict[str, object]:
    """Run paired comparisons across fleet sizes, arrival rates, and outages."""
    if not scenarios:
        raise ValueError("At least one scenario must be provided")
    if not seeds:
        raise ValueError("At least one seed must be provided")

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
            comparison = compare_dispatch_policies(
                replace(base_config, seed=seed),
                policies=policies,
                sla_minutes=sla_minutes,
                rider_disruption=scenario.rider_disruption,
            )
            per_seed.append(
                {
                    "seed": seed,
                    "demand_fingerprint": comparison["demand_fingerprint"],
                    "results": comparison["results"],
                }
            )

        aggregate: dict[str, dict[str, dict[str, float | int | None]]] = {}
        for policy_name in policies:
            aggregate[policy_name] = {}
            for metric_name in REPORTED_METRICS:
                values = [
                    float(entry["results"][policy_name]["metrics"][metric_name])  # type: ignore[index]
                    for entry in per_seed
                    if entry["results"][policy_name]["metrics"][metric_name] is not None  # type: ignore[index]
                ]
                aggregate[policy_name][metric_name] = _summarize(values)

        scenario_reports[scenario.name] = {
            "scenario": {
                "name": scenario.name,
                "rider_count": scenario.rider_count,
                "arrival_rate_per_hour": scenario.arrival_rate_per_hour,
                "rider_disruption": (
                    asdict(scenario.rider_disruption)
                    if scenario.rider_disruption is not None
                    else None
                ),
            },
            "aggregate": aggregate,
            "per_seed": per_seed,
        }

    return {
        "duration_minutes": duration_minutes,
        "sla_minutes": sla_minutes,
        "seeds": list(seeds),
        "policies": list(policies),
        "scenario_order": [scenario.name for scenario in scenarios],
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run fleet-capacity stress experiment across fleet sizes and demand rates."
    )
    parser.add_argument("--output", type=str, default=DEFAULT_OUTPUT_NAME)
    args = parser.parse_args()

    report = run_fleet_capacity_stress_experiment()
    encoded = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
