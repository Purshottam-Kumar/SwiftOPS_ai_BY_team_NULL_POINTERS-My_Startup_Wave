from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Sequence

from app.benchmarking.policy_comparison import SUPPORTED_COMPARISON_POLICIES
from app.benchmarking.policy_comparison_experiment import (
    DEFAULT_CONFIG,
    DEFAULT_SEEDS,
    DEFAULT_SLA_MINUTES,
    run_policy_comparison_experiment,
)
from app.simulation.engine import SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig

DEFAULT_SCENARIO_OUTPUT_NAME = "policy-comparison-scenarios-30-seeds.json"
DEFAULT_DISRUPTION = RiderDisruptionConfig(
    affected_fraction=0.20,
    start_minutes=60.0,
    duration_minutes=30.0,
)


@dataclass(frozen=True)
class ComparisonScenarioSpec:
    name: str
    arrival_rate_per_hour: float
    rider_disruption: RiderDisruptionConfig | None = None


DEFAULT_SCENARIOS: tuple[ComparisonScenarioSpec, ...] = (
    ComparisonScenarioSpec(
        name="normal_load",
        arrival_rate_per_hour=24.0,
        rider_disruption=None,
    ),
    ComparisonScenarioSpec(
        name="high_load",
        arrival_rate_per_hour=36.0,
        rider_disruption=None,
    ),
    ComparisonScenarioSpec(
        name="rider_disruption",
        arrival_rate_per_hour=24.0,
        rider_disruption=DEFAULT_DISRUPTION,
    ),
    ComparisonScenarioSpec(
        name="combined_stress",
        arrival_rate_per_hour=36.0,
        rider_disruption=DEFAULT_DISRUPTION,
    ),
)


def run_multi_scenario_policy_comparison(
    *,
    base_config: SimulationConfig = DEFAULT_CONFIG,
    scenarios: Sequence[ComparisonScenarioSpec] = DEFAULT_SCENARIOS,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    policies: Sequence[str] = SUPPORTED_COMPARISON_POLICIES,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
) -> dict[str, object]:
    """Run paired multi-seed policy comparisons across operating scenarios."""
    if not scenarios:
        raise ValueError("At least one scenario must be provided")
    scenario_names = [item.name for item in scenarios]
    if len(set(scenario_names)) != len(scenario_names):
        raise ValueError("Scenario names must be unique")

    scenario_reports: dict[str, dict[str, object]] = {}
    for scenario in scenarios:
        scenario_config = replace(
            base_config,
            arrival_rate_per_hour=scenario.arrival_rate_per_hour,
        )
        scenario_reports[scenario.name] = run_policy_comparison_experiment(
            config=scenario_config,
            seeds=seeds,
            policies=policies,
            sla_minutes=sla_minutes,
            rider_disruption=scenario.rider_disruption,
        )

    return {
        "base_config": {
            **asdict(base_config),
            "sla_minutes": float(sla_minutes),
        },
        "seeds": list(seeds),
        "policies": list(policies),
        "scenario_order": scenario_names,
        "scenarios": scenario_reports,
    }


def _parse_seeds(raw_seeds: str) -> tuple[int, ...]:
    return tuple(int(part.strip()) for part in raw_seeds.split(",") if part.strip())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run multi-scenario, multi-seed paired dispatch-policy comparisons."
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default=",".join(str(seed) for seed in DEFAULT_SEEDS),
    )
    parser.add_argument(
        "--output",
        type=str,
        default=DEFAULT_SCENARIO_OUTPUT_NAME,
    )
    args = parser.parse_args()

    report = run_multi_scenario_policy_comparison(
        seeds=_parse_seeds(args.seeds),
    )
    encoded = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
