from __future__ import annotations

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Sequence

from app.benchmarking.localized_demand_repositioning_experiment import (
    DEFAULT_DURATION_MINUTES,
    DEFAULT_LOCALIZED_SCENARIOS,
    DEFAULT_SLA_MINUTES,
    LocalizedScenarioSpec,
    REPORTED_METRICS,
    _run_arm,
    _summarize,
)
from app.simulation.engine import SimulationConfig
from app.simulation.repositioning import RepositioningConfig

TRAINING_SEEDS: tuple[int, ...] = tuple(range(1, 21))
HOLDOUT_SEEDS: tuple[int, ...] = tuple(range(21, 31))
DEFAULT_CALIBRATION_OUTPUT = "repositioning-calibration-30-seeds.json"

CANDIDATE_CONFIGS: dict[str, RepositioningConfig] = {
    "no_repositioning": RepositioningConfig(enabled=False),
    "aggressive_ref": RepositioningConfig(enabled=True),
    "balanced_surge": RepositioningConfig(
        enabled=True,
        check_interval_minutes=5.0,
        short_window_minutes=15.0,
        baseline_window_minutes=60.0,
        min_observations=5,
        supply_radius_km=1.0,
        min_eta_improvement_minutes=2.5,
        max_in_flight_per_store=1,
        cooldown_minutes=20.0,
        min_surge_ratio=1.25,
        min_deficit=0.75,
        max_moves_per_interval=1,
        cost_aware=True,
        repositioning_cost_weight=0.75,
        min_net_benefit_minutes=1.0,
    ),
    "selective_surge": RepositioningConfig(
        enabled=True,
        check_interval_minutes=5.0,
        short_window_minutes=15.0,
        baseline_window_minutes=60.0,
        min_observations=6,
        supply_radius_km=1.0,
        min_eta_improvement_minutes=3.0,
        max_in_flight_per_store=1,
        cooldown_minutes=25.0,
        min_surge_ratio=1.40,
        min_deficit=1.0,
        max_moves_per_interval=1,
        cost_aware=True,
        repositioning_cost_weight=1.0,
        min_net_benefit_minutes=1.5,
    ),
}


def _evaluate_split(
    *,
    scenarios: Sequence[LocalizedScenarioSpec],
    seeds: Sequence[int],
    candidates: dict[str, RepositioningConfig],
    sla_minutes: float,
    duration_minutes: float,
) -> dict[str, object]:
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
            fingerprints: set[str] = set()
            arm_results: dict[str, dict[str, float | int | None]] = {}
            for name, repo_cfg in candidates.items():
                metrics, fp = _run_arm(
                    seed_config,
                    demand_surge=scenario.demand_surge,
                    repositioning=repo_cfg,
                    sla_minutes=sla_minutes,
                )
                fingerprints.add(fp)
                arm_results[name] = metrics
            if len(fingerprints) != 1:
                raise RuntimeError(
                    f"Demand fingerprints differed for {scenario.name} seed {seed}"
                )
            per_seed.append(
                {
                    "seed": seed,
                    "demand_fingerprint": next(iter(fingerprints)),
                    "candidates": arm_results,
                }
            )

        aggregate: dict[str, dict[str, dict[str, float | int | None]]] = {}
        for name in candidates:
            aggregate[name] = {}
            for metric in REPORTED_METRICS:
                values = [
                    float(entry["candidates"][name][metric])  # type: ignore[index,arg-type]
                    for entry in per_seed
                    if entry["candidates"][name][metric] is not None  # type: ignore[index]
                ]
                aggregate[name][metric] = _summarize(values)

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
            "aggregate": aggregate,
            "per_seed": per_seed,
        }
    return scenario_reports


def run_repositioning_calibration(
    *,
    scenarios: Sequence[LocalizedScenarioSpec] = DEFAULT_LOCALIZED_SCENARIOS,
    training_seeds: Sequence[int] = TRAINING_SEEDS,
    holdout_seeds: Sequence[int] = HOLDOUT_SEEDS,
    candidates: dict[str, RepositioningConfig] | None = None,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
    duration_minutes: float = DEFAULT_DURATION_MINUTES,
) -> dict[str, object]:
    active_candidates = CANDIDATE_CONFIGS if candidates is None else candidates
    return {
        "duration_minutes": duration_minutes,
        "sla_minutes": sla_minutes,
        "training_seeds": list(training_seeds),
        "holdout_seeds": list(holdout_seeds),
        "candidate_configs": {
            name: asdict(cfg) for name, cfg in active_candidates.items()
        },
        "scenario_order": [s.name for s in scenarios],
        "training": _evaluate_split(
            scenarios=scenarios,
            seeds=training_seeds,
            candidates=active_candidates,
            sla_minutes=sla_minutes,
            duration_minutes=duration_minutes,
        ),
        "holdout": _evaluate_split(
            scenarios=scenarios,
            seeds=holdout_seeds,
            candidates=active_candidates,
            sla_minutes=sla_minutes,
            duration_minutes=duration_minutes,
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run repositioning calibration (seeds 1-20) and holdout (seeds 21-30)."
    )
    parser.add_argument("--output", type=str, default=DEFAULT_CALIBRATION_OUTPUT)
    args = parser.parse_args()

    report = run_repositioning_calibration()
    encoded = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
