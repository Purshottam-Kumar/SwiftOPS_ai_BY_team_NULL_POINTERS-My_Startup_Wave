import argparse
import json
import math
from pathlib import Path
from statistics import mean, median
from typing import Sequence

from app.benchmarking.runner import (
    _aggregate_metrics,
    _run_policy,
)
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import BaselineDispatcher
from app.optimization.network_response_dispatcher import NetworkResponseDispatcher
from app.simulation.engine import SimulationConfig

METRIC_KEYS = (
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "average_delivery_distance_km",
    "completed_orders",
    "unfinished_orders",
    "rider_utilization",
    "dispatch_decision_latency_ms",
)


def _signed_differences(
    reference: dict[str, int | float | None],
    candidate: dict[str, int | float | None],
) -> dict[str, float | None]:
    return {
        metric: (
            round(candidate[metric] - reference[metric], 6)
            if candidate[metric] is not None and reference[metric] is not None
            else None
        )
        for metric in METRIC_KEYS
    }


def _difference_summary(
    paired_differences: Sequence[dict[str, float | None]],
) -> dict[str, dict[str, float | int | None]]:
    summary: dict[str, dict[str, float | int | None]] = {}
    for metric in METRIC_KEYS:
        values = [
            difference[metric]
            for difference in paired_differences
            if difference[metric] is not None
        ]
        summary[metric] = {
            "mean": round(mean(values), 6) if values else None,
            "median": round(median(values), 6) if values else None,
            "negative_count": sum(value < 0 for value in values),
            "zero_count": sum(value == 0 for value in values),
            "positive_count": sum(value > 0 for value in values),
        }
    return summary


def run_network_response_experiment(
    config: SimulationConfig | None = None,
    seeds: Sequence[int] = tuple(range(1, 31)),
    *,
    higher_load_arrival_rate_per_hour: float = 48.0,
    sla_minutes: float = 30.0,
    window_minutes: float = 60.0,
    smoothing: float = 1.0,
) -> dict[str, object]:
    base_config = SimulationConfig() if config is None else config
    seed_values = tuple(seeds)
    if not seed_values:
        raise ValueError("At least one random seed is required")
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seed_values):
        raise ValueError("Seeds must be integers")
    if len(set(seed_values)) != len(seed_values):
        raise ValueError("Seeds must be unique")
    if (
        not math.isfinite(higher_load_arrival_rate_per_hour)
        or higher_load_arrival_rate_per_hour <= base_config.arrival_rate_per_hour
    ):
        raise ValueError(
            "higher_load_arrival_rate_per_hour must be finite and exceed normal demand"
        )
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")
    if not math.isfinite(window_minutes) or window_minutes <= 0:
        raise ValueError("window_minutes must be finite and greater than zero")
    if not math.isfinite(smoothing) or smoothing <= 0:
        raise ValueError("smoothing must be finite and greater than zero")

    scenarios = (
        ("normal", base_config.arrival_rate_per_hour),
        ("higher_load", higher_load_arrival_rate_per_hour),
    )
    policy_names = ("baseline", "adaptive", "network_response")
    report: dict[str, object] = {
        "configuration": {
            "duration_minutes": base_config.duration_minutes,
            "normal_arrival_rate_per_hour": base_config.arrival_rate_per_hour,
            "higher_load_arrival_rate_per_hour": higher_load_arrival_rate_per_hour,
            "sla_minutes": sla_minutes,
            "demand_window_minutes": window_minutes,
            "demand_smoothing": smoothing,
            "seeds": list(seed_values),
        },
        "metric_definitions": {
            "average_delivery_time_minutes": (
                "Mean order-creation-to-delivery time for completed orders."
            ),
            "p95_delivery_time_minutes": (
                "Nearest-rank 95th percentile of completed-order delivery times."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders."
            ),
            "average_delivery_distance_km": (
                "Mean completed-order pickup plus delivery route distance."
            ),
            "completed_orders": "Orders delivered by the simulation cutoff.",
            "unfinished_orders": (
                "Generated orders not delivered by cutoff, including out-of-stock."
            ),
            "rider_utilization": (
                "Fleet busy minutes divided by total rider minutes; higher is not "
                "inherently better."
            ),
            "dispatch_decision_latency_ms": (
                "Mean wall-clock time in rider selection; machine-load sensitive."
            ),
            "paired_differences": (
                "Candidate metric minus reference metric; positive SLA differences "
                "are percentage fractions, not percentage points."
            ),
        },
        "scenario_fairness": {
            "policies": list(policy_names),
            "identical_seed_and_configuration": True,
            "scenario_fingerprint_verified_for_every_policy_run": True,
        },
        "scenarios": {},
    }

    scenario_reports: dict[str, object] = {}
    for scenario_index, (scenario_name, arrival_rate) in enumerate(scenarios):
        per_seed_results: list[dict[str, object]] = []
        raw_metrics_by_policy = {name: [] for name in policy_names}
        delivery_times_by_policy = {name: [] for name in policy_names}
        difference_by_pair = {
            "adaptive_minus_baseline": [],
            "network_response_minus_baseline": [],
            "network_response_minus_adaptive": [],
        }

        for seed_index, seed in enumerate(seed_values):
            seed_config = SimulationConfig(
                duration_minutes=base_config.duration_minutes,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
                pickers_per_store=base_config.pickers_per_store,
                rider_speed_kmph=base_config.rider_speed_kmph,
            )
            policy_factories = {
                "baseline": BaselineDispatcher,
                "adaptive": lambda: AdaptiveDispatcher(sla_minutes=sla_minutes),
                "network_response": lambda: NetworkResponseDispatcher(
                    window_minutes=window_minutes,
                    smoothing=smoothing,
                    sla_minutes=sla_minutes,
                ),
            }
            results: dict[str, tuple[dict, dict, tuple[float, ...], str]] = {}
            rotation = (seed_index + scenario_index) % len(policy_names)
            run_order = policy_names[rotation:] + policy_names[:rotation]
            for policy_name in run_order:
                results[policy_name] = _run_policy(
                    seed_config,
                    policy_factories[policy_name](),
                    sla_minutes,
                )

            fingerprints = {
                result[3] for result in results.values()
            }
            if len(fingerprints) != 1:
                raise RuntimeError(
                    f"Policies received different scenarios for seed {seed} "
                    f"in {scenario_name}"
                )

            metrics_by_policy = {
                name: results[name][0] for name in policy_names
            }
            for name in policy_names:
                raw_metrics_by_policy[name].append(results[name][1])
                delivery_times_by_policy[name].append(results[name][2])

            paired_differences = {
                "adaptive_minus_baseline": _signed_differences(
                    metrics_by_policy["baseline"],
                    metrics_by_policy["adaptive"],
                ),
                "network_response_minus_baseline": _signed_differences(
                    metrics_by_policy["baseline"],
                    metrics_by_policy["network_response"],
                ),
                "network_response_minus_adaptive": _signed_differences(
                    metrics_by_policy["adaptive"],
                    metrics_by_policy["network_response"],
                ),
            }
            for pair_name, differences in paired_differences.items():
                difference_by_pair[pair_name].append(differences)

            per_seed_results.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": next(iter(fingerprints)),
                    "metrics_by_policy": metrics_by_policy,
                    "paired_differences": paired_differences,
                }
            )

        aggregate_metrics = {
            name: _aggregate_metrics(
                raw_metrics_by_policy[name],
                delivery_times_by_policy[name],
            )
            for name in policy_names
        }
        aggregate_differences = {
            "adaptive_minus_baseline": _signed_differences(
                aggregate_metrics["baseline"],
                aggregate_metrics["adaptive"],
            ),
            "network_response_minus_baseline": _signed_differences(
                aggregate_metrics["baseline"],
                aggregate_metrics["network_response"],
            ),
            "network_response_minus_adaptive": _signed_differences(
                aggregate_metrics["adaptive"],
                aggregate_metrics["network_response"],
            ),
        }
        scenario_reports[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed_results,
            "aggregate": {
                "metrics_by_policy": aggregate_metrics,
                "paired_differences": aggregate_differences,
                "paired_difference_summary": {
                    pair_name: _difference_summary(differences)
                    for pair_name, differences in difference_by_pair.items()
                },
            },
        }

    report["scenarios"] = scenario_reports
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Compare baseline, adaptive, and demand-weighted network-response "
            "dispatch policies on paired scenarios."
        )
    )
    parser.add_argument("--duration-minutes", type=float, default=240.0)
    parser.add_argument("--normal-arrival-rate-per-hour", type=float, default=24.0)
    parser.add_argument("--higher-load-arrival-rate-per-hour", type=float, default=48.0)
    parser.add_argument("--sla-minutes", type=float, default=30.0)
    parser.add_argument(
        "--seeds",
        default=",".join(str(seed) for seed in range(1, 31)),
        help="Comma-separated integer seeds",
    )
    parser.add_argument("--window-minutes", type=float, default=60.0)
    parser.add_argument("--smoothing", type=float, default=1.0)
    parser.add_argument("--output", type=Path, help="Optional path for the JSON report")
    args = parser.parse_args()

    try:
        seeds = [int(value.strip()) for value in args.seeds.split(",") if value.strip()]
    except ValueError as error:
        parser.error(f"Invalid seed list: {error}")

    report = run_network_response_experiment(
        config=SimulationConfig(
            duration_minutes=args.duration_minutes,
            arrival_rate_per_hour=args.normal_arrival_rate_per_hour,
        ),
        seeds=seeds,
        higher_load_arrival_rate_per_hour=args.higher_load_arrival_rate_per_hour,
        sla_minutes=args.sla_minutes,
        window_minutes=args.window_minutes,
        smoothing=args.smoothing,
    )
    serialized_report = json.dumps(report, indent=2, sort_keys=True)
    if args.output is None:
        print(serialized_report)
    else:
        args.output.write_text(f"{serialized_report}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
