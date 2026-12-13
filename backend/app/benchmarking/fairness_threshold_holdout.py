from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    DEFAULT_CONFIG,
    DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    DEFAULT_SLA_MINUTES,
)
from app.benchmarking.fairness_threshold_sensitivity import (
    _ThresholdRun,
    _aggregate_runs,
    _delta,
    _run_dispatcher,
    _run_summary,
)
from app.optimization.baseline import BaselineDispatcher
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.simulation.engine import SimulationConfig

DEVELOPMENT_SEEDS = tuple(range(1, 31))
HOLDOUT_SEEDS = tuple(range(31, 61))
HOLDOUT_THRESHOLD_MINUTES = 0.25
DEFAULT_DEVELOPMENT_ARTIFACT = (
    Path(__file__).resolve().parents[2]
    / "fairness-threshold-sensitivity-30-seeds.json"
)

WIN_DIRECTIONS = {
    "average_delivery_time_minutes": "lower",
    "p95_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "average_delivery_distance_km": "lower",
    "rider_busy_time_stddev_minutes": "lower",
    "rider_busy_time_coefficient_of_variation": "lower",
    "average_pickup_eta_minutes": "lower",
    "p95_pickup_eta_minutes": "lower",
    "average_dispatch_decision_latency_ms": "lower",
    "p95_dispatch_decision_latency_ms": "lower",
}
COMPARISON_METRICS = tuple(WIN_DIRECTIONS)
WORKLOAD_DISTRIBUTION_NAMES = ("minimum", "median", "maximum")


def _validate_development_artifact(
    artifact: dict[str, object],
    *,
    config: SimulationConfig,
    higher_load_arrival_rate_per_hour: float,
    sla_minutes: float,
) -> None:
    configuration = artifact.get("configuration")
    if not isinstance(configuration, dict):
        raise ValueError("Development artifact has no configuration")
    expected = {
        "duration_minutes": config.duration_minutes,
        "normal_arrival_rate_per_hour": config.arrival_rate_per_hour,
        "higher_load_arrival_rate_per_hour": higher_load_arrival_rate_per_hour,
        "pickers_per_store": config.pickers_per_store,
        "rider_speed_kmph": config.rider_speed_kmph,
        "sla_minutes": sla_minutes,
    }
    for key, expected_value in expected.items():
        actual_value = configuration.get(key)
        if isinstance(expected_value, (int, float)):
            if (
                not isinstance(actual_value, (int, float))
                or not math.isclose(
                    float(actual_value),
                    float(expected_value),
                    rel_tol=0,
                    abs_tol=1e-9,
                )
            ):
                raise ValueError(
                    f"Development artifact configuration mismatch for {key}"
                )
        elif actual_value != expected_value:
            raise ValueError(
                f"Development artifact configuration mismatch for {key}"
            )
    if configuration.get("seeds") != list(DEVELOPMENT_SEEDS):
        raise ValueError(
            "Development artifact must contain exactly seeds 1 through 30"
        )
    thresholds = configuration.get("pickup_eta_eligibility_bounds_minutes")
    if not isinstance(thresholds, list) or HOLDOUT_THRESHOLD_MINUTES not in thresholds:
        raise ValueError(
            "Development artifact does not contain the 0.25-minute threshold"
        )
    scenario_fairness = artifact.get("scenario_fairness")
    if (
        not isinstance(scenario_fairness, dict)
        or scenario_fairness.get("fingerprint_matches_required") is not True
        or scenario_fairness.get("matched_fingerprint_checks") != 300
    ):
        raise ValueError(
            "Development artifact is missing verified paired fingerprints"
        )
    scenarios = artifact.get("scenarios")
    if not isinstance(scenarios, dict) or not {"normal", "higher_load"} <= set(scenarios):
        raise ValueError("Development artifact is missing a required scenario")
    for scenario_name in ("normal", "higher_load"):
        scenario = scenarios[scenario_name]
        if not isinstance(scenario, dict):
            raise ValueError(
                f"Development artifact has invalid {scenario_name} scenario"
            )
        aggregate = scenario.get("aggregate")
        if not isinstance(aggregate, dict):
            raise ValueError(
                f"Development artifact has no {scenario_name} aggregates"
            )
        thresholds_report = aggregate.get("thresholds")
        if not isinstance(thresholds_report, dict) or "0.25" not in thresholds_report:
            raise ValueError(
                f"Development artifact has no 0.25-minute {scenario_name} results"
            )


def _flat_metrics(metrics: dict[str, object]) -> dict[str, float | None]:
    flat = {
        name: (
            float(metrics[name])
            if metrics.get(name) is not None
            else None
        )
        for name in COMPARISON_METRICS
    }
    distribution = metrics.get(
        "pooled_rider_busy_time_distribution_across_seed_runs",
        metrics.get("rider_busy_time_distribution"),
    )
    if isinstance(distribution, dict):
        for name in WORKLOAD_DISTRIBUTION_NAMES:
            value = distribution.get(name)
            flat[f"rider_busy_time_{name}_minutes"] = (
                float(value) if value is not None else None
            )
    return flat


def _metric_difference(
    left: dict[str, float | None],
    right: dict[str, float | None],
) -> dict[str, float | None]:
    return {
        name: (
            right[name] - left[name]
            if left.get(name) is not None and right.get(name) is not None
            else None
        )
        for name in left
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


def _development_comparison(
    development_scenario: dict[str, object],
    holdout_baseline: dict[str, object],
    holdout_fairness: dict[str, object],
) -> dict[str, object]:
    development_aggregate = development_scenario["aggregate"]
    development_baseline = development_aggregate["baseline"]
    development_fairness = development_aggregate["thresholds"]["0.25"]["aggregate"]
    holdout_baseline_flat = _flat_metrics(holdout_baseline)
    holdout_fairness_flat = _flat_metrics(holdout_fairness)
    development_baseline_flat = _flat_metrics(development_baseline)
    development_fairness_flat = _flat_metrics(development_fairness)
    development_effect = _metric_difference(
        development_baseline_flat,
        development_fairness_flat,
    )
    holdout_effect = _metric_difference(
        holdout_baseline_flat,
        holdout_fairness_flat,
    )
    return {
        "baseline": {
            "development_aggregate": development_baseline,
            "holdout_aggregate": holdout_baseline,
            "holdout_minus_development": _metric_difference(
                development_baseline_flat,
                holdout_baseline_flat,
            ),
        },
        "fairness_aware_0_25_minutes": {
            "development_aggregate": development_fairness,
            "holdout_aggregate": holdout_fairness,
            "holdout_minus_development": _metric_difference(
                development_fairness_flat,
                holdout_fairness_flat,
            ),
        },
        "fairness_effect": {
            "development_fairness_minus_baseline": development_effect,
            "holdout_fairness_minus_baseline": holdout_effect,
            "holdout_effect_minus_development_effect": _metric_difference(
                development_effect,
                holdout_effect,
            ),
        },
    }


def run_fairness_threshold_holdout_validation(
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
    seeds: Sequence[int] = HOLDOUT_SEEDS,
    higher_load_arrival_rate_per_hour: float = DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
    development_artifact_path: Path = DEFAULT_DEVELOPMENT_ARTIFACT,
) -> dict[str, object]:
    seed_values = tuple(seeds)
    if not seed_values:
        raise ValueError("At least one holdout seed is required")
    if any(
        not isinstance(seed, int)
        or isinstance(seed, bool)
        or seed not in HOLDOUT_SEEDS
        for seed in seed_values
    ):
        raise ValueError("Holdout seeds must be in the range 31 through 60")
    if len(set(seed_values)) != len(seed_values):
        raise ValueError("Holdout seeds must be unique")
    if (
        not math.isfinite(higher_load_arrival_rate_per_hour)
        or higher_load_arrival_rate_per_hour <= config.arrival_rate_per_hour
    ):
        raise ValueError("Higher-load rate must exceed normal arrival rate")
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")
    with development_artifact_path.open(encoding="utf-8") as file:
        development_artifact = json.load(file)
    if not isinstance(development_artifact, dict):
        raise ValueError("Development artifact must contain a JSON object")
    _validate_development_artifact(
        development_artifact,
        config=config,
        higher_load_arrival_rate_per_hour=higher_load_arrival_rate_per_hour,
        sla_minutes=sla_minutes,
    )

    scenarios = (
        ("normal", config.arrival_rate_per_hour),
        ("higher_load", higher_load_arrival_rate_per_hour),
    )
    scenario_reports: dict[str, object] = {}
    fingerprint_checks = 0
    for scenario_name, arrival_rate in scenarios:
        per_seed: list[dict[str, object]] = []
        baseline_runs: list[_ThresholdRun] = []
        fairness_runs: list[_ThresholdRun] = []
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
            fairness_run = _run_dispatcher(
                seed_config,
                FairnessAwareDispatcher(
                    pickup_eta_eligibility_bound_minutes=(
                        HOLDOUT_THRESHOLD_MINUTES
                    )
                ),
                sla_minutes,
            )
            fingerprint_checks += 1
            if (
                baseline_run.scenario_fingerprint
                != fairness_run.scenario_fingerprint
            ):
                raise RuntimeError(
                    f"Scenario fingerprint mismatch for holdout seed {seed} "
                    f"in {scenario_name}"
                )
            baseline_runs.append(baseline_run)
            fairness_runs.append(fairness_run)
            baseline_summary = _run_summary(baseline_run)
            fairness_summary = _run_summary(fairness_run)
            fairness_summary["metrics_minus_baseline"] = _delta(
                baseline_run.metrics,
                fairness_run.metrics,
            )
            baseline_distribution = baseline_run.metrics[
                "rider_busy_time_distribution"
            ]
            fairness_distribution = fairness_run.metrics[
                "rider_busy_time_distribution"
            ]
            fairness_summary["rider_busy_time_distribution_minus_baseline"] = {
                name: (
                    fairness_distribution[name] - baseline_distribution[name]
                    if baseline_distribution[name] is not None
                    and fairness_distribution[name] is not None
                    else None
                )
                for name in WORKLOAD_DISTRIBUTION_NAMES
            }
            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": baseline_run.scenario_fingerprint,
                    "baseline": baseline_summary,
                    "fairness_aware": fairness_summary,
                }
            )

        baseline_aggregate = _aggregate_runs(baseline_runs)
        fairness_aggregate = _aggregate_runs(fairness_runs)
        development_scenario = development_artifact["scenarios"][scenario_name]
        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "baseline": baseline_aggregate,
                "fairness_aware_0_25_minutes": fairness_aggregate,
                "fairness_aware_minus_baseline": _delta(
                    baseline_aggregate,
                    fairness_aggregate,
                ),
                "rider_busy_time_distribution_minus_baseline": {
                    name: (
                        fairness_aggregate[
                            "pooled_rider_busy_time_distribution_across_seed_runs"
                        ][name]
                        - baseline_aggregate[
                            "pooled_rider_busy_time_distribution_across_seed_runs"
                        ][name]
                    )
                    for name in WORKLOAD_DISTRIBUTION_NAMES
                },
                "development_comparison": _development_comparison(
                    development_scenario,
                    baseline_aggregate,
                    fairness_aggregate,
                ),
                "per_seed_win_tie_loss": _win_tie_loss_counts(per_seed),
            },
        }

    return {
        "experiment": "holdout_validation",
        "threshold_minutes": HOLDOUT_THRESHOLD_MINUTES,
        "threshold_selection_source": {
            "experiment": "development sensitivity analysis",
            "development_seeds": list(DEVELOPMENT_SEEDS),
            "holdout_seeds_used_for_retuning": False,
        },
        "configuration": {
            "duration_minutes": config.duration_minutes,
            "normal_arrival_rate_per_hour": config.arrival_rate_per_hour,
            "higher_load_arrival_rate_per_hour": (
                higher_load_arrival_rate_per_hour
            ),
            "pickers_per_store": config.pickers_per_store,
            "rider_speed_kmph": config.rider_speed_kmph,
            "sla_minutes": sla_minutes,
            "holdout_seeds": list(seed_values),
        },
        "policies": {
            "baseline": "BaselineDispatcher",
            "experimental": (
                "FairnessAwareDispatcher with a fixed 0.25-minute "
                "pickup-ETA eligibility bound"
            ),
            "store_selection": "BaselineRandomStorePolicy for both policies",
        },
        "metric_definitions": {
            "delivery_time": (
                "Creation-to-delivery time for completed orders; P95 uses "
                "nearest-rank percentile."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance per completed order."
            ),
            "rider_busy_time": (
                "Assignment start through delivery, or through simulation cutoff "
                "for an unfinished active assignment."
            ),
            "rider_busy_time_distribution": (
                "Per-seed minimum, median, and maximum busy minutes across riders; "
                "each per-seed result also includes every rider's busy minutes."
            ),
            "aggregate_rider_busy_time_distribution": (
                "Pooled minimum, median, and maximum over all rider-by-seed "
                "observations for the scenario."
            ),
            "pickup_eta": (
                "Selected-rider pickup ETA using simulator distance and speed."
            ),
            "decision_latency": (
                "Wall-clock time inside the dispatcher call; observation overhead "
                "is excluded."
            ),
            "per_seed_win_tie_loss": (
                "Each seed compares baseline and 0.25-minute results; ties use "
                "absolute and relative tolerance 1e-9."
            ),
        },
        "scenario_fairness": {
            "paired_fingerprint_checks": fingerprint_checks,
            "fingerprint_matches_required": True,
            "fingerprint_includes_config_initial_inventory_and_order_requests": True,
        },
        "development_reference": {
            "artifact": development_artifact_path.name,
            "seeds": list(DEVELOPMENT_SEEDS),
            "threshold_minutes": HOLDOUT_THRESHOLD_MINUTES,
            "used_for_threshold_selection": True,
        },
        "scenarios": scenario_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Holdout validation for the 0.25-minute fairness threshold."
    )
    backend_root = Path(__file__).resolve().parents[2]
    parser.add_argument(
        "--development-artifact",
        type=Path,
        default=DEFAULT_DEVELOPMENT_ARTIFACT,
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=backend_root / "fairness-threshold-025-holdout-seeds-31-60.json",
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Refusing to overwrite existing holdout artifact: {args.output}")
    report = run_fairness_threshold_holdout_validation(
        development_artifact_path=args.development_artifact,
    )
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
