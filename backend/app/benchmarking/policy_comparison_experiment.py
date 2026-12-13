from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, replace
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Sequence

from app.benchmarking.policy_comparison import (
    SUPPORTED_COMPARISON_POLICIES,
    compare_dispatch_policies,
)
from app.simulation.engine import SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig

DEFAULT_SEEDS: tuple[int, ...] = tuple(range(1, 31))
DEFAULT_CONFIG = SimulationConfig(
    duration_minutes=240,
    seed=42,
    arrival_rate_per_hour=24,
    pickers_per_store=2,
    rider_speed_kmph=18,
)
DEFAULT_SLA_MINUTES = 30.0
DEFAULT_OUTPUT_NAME = "policy-comparison-30-seeds.json"

METRIC_DIRECTIONS: dict[str, str] = {
    "average_delivery_time_minutes": "lower",
    "p95_delivery_time_minutes": "lower",
    "sla_achievement_rate": "higher",
    "completed_orders": "higher",
    "unfinished_orders": "lower",
    "total_delivery_distance_km": "lower",
    "rider_utilization": "neutral",
    "rider_busy_time_coefficient_of_variation": "lower",
}


def _summarize_values(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "stddev": None,
            "min": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean": round(mean(values), 6),
        "median": round(median(values), 6),
        "stddev": round(pstdev(values), 6),
        "min": round(min(values), 6),
        "max": round(max(values), 6),
    }


def _win_tie_loss_vs_baseline(
    per_seed: Sequence[dict[str, object]],
    policies: Sequence[str],
) -> dict[str, dict[str, object]]:
    summary: dict[str, dict[str, object]] = {}
    for metric_name, direction in METRIC_DIRECTIONS.items():
        by_policy: dict[str, dict[str, int | None]] = {}
        for policy_name in policies:
            wins = 0
            ties = 0
            losses = 0
            higher = 0
            lower = 0
            evaluated = 0
            for seed_entry in per_seed:
                results_by_policy = seed_entry["results"]
                assert isinstance(results_by_policy, dict)
                base_val = results_by_policy["baseline"]["metrics"].get(metric_name)
                cand_val = results_by_policy[policy_name]["metrics"].get(metric_name)
                if base_val is None or cand_val is None:
                    continue
                evaluated += 1
                diff = float(cand_val) - float(base_val)
                if abs(diff) <= 1e-12:
                    ties += 1
                elif diff > 0:
                    higher += 1
                    if direction == "higher":
                        wins += 1
                    elif direction == "lower":
                        losses += 1
                else:
                    lower += 1
                    if direction == "lower":
                        wins += 1
                    elif direction == "higher":
                        losses += 1

            by_policy[policy_name] = {
                "evaluated_seeds": evaluated,
                "wins": wins if direction != "neutral" else None,
                "ties": ties,
                "losses": losses if direction != "neutral" else None,
                "higher_than_baseline": higher,
                "lower_than_baseline": lower,
            }
        summary[metric_name] = {
            "direction": direction,
            "vs_baseline": by_policy,
        }
    return summary


def run_policy_comparison_experiment(
    *,
    config: SimulationConfig = DEFAULT_CONFIG,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    policies: Sequence[str] = SUPPORTED_COMPARISON_POLICIES,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
    rider_disruption: RiderDisruptionConfig | None = None,
) -> dict[str, object]:
    """Run paired multi-seed comparisons across dispatch policies."""
    if not seeds:
        raise ValueError("At least one seed must be provided")
    if "baseline" not in policies:
        raise ValueError("baseline must be included for paired comparisons")
    if (
        isinstance(sla_minutes, bool)
        or not math.isfinite(sla_minutes)
        or sla_minutes <= 0
    ):
        raise ValueError("sla_minutes must be finite and greater than zero")

    per_seed: list[dict[str, object]] = []
    for seed in seeds:
        seed_config = replace(config, seed=seed)
        comparison = compare_dispatch_policies(
            seed_config,
            policies=policies,
            sla_minutes=float(sla_minutes),
            rider_disruption=rider_disruption,
        )
        per_seed.append(
            {
                "seed": seed,
                "demand_fingerprint": comparison["demand_fingerprint"],
                "results": comparison["results"],
                "differences_vs_baseline": comparison["differences_vs_baseline"],
            }
        )

    aggregate_by_policy: dict[str, dict[str, dict[str, float | int | None]]] = {}
    diff_summary_by_policy: dict[str, dict[str, dict[str, dict[str, float | int | None]]]] = {}

    for policy_name in policies:
        policy_metrics: dict[str, dict[str, float | int | None]] = {}
        policy_diffs: dict[str, dict[str, dict[str, float | int | None]]] = {}
        for metric_name in METRIC_DIRECTIONS:
            metric_values = [
                float(seed_entry["results"][policy_name]["metrics"][metric_name])  # type: ignore[index]
                for seed_entry in per_seed
                if seed_entry["results"][policy_name]["metrics"][metric_name] is not None  # type: ignore[index]
            ]
            policy_metrics[metric_name] = _summarize_values(metric_values)

            abs_diffs = [
                float(seed_entry["differences_vs_baseline"][policy_name][metric_name]["absolute_diff"])  # type: ignore[index]
                for seed_entry in per_seed
                if seed_entry["differences_vs_baseline"][policy_name].get(metric_name, {}).get("absolute_diff") is not None  # type: ignore[index]
            ]
            pct_diffs = [
                float(seed_entry["differences_vs_baseline"][policy_name][metric_name]["percentage_diff"])  # type: ignore[index]
                for seed_entry in per_seed
                if seed_entry["differences_vs_baseline"][policy_name].get(metric_name, {}).get("percentage_diff") is not None  # type: ignore[index]
            ]
            policy_diffs[metric_name] = {
                "absolute_diff": _summarize_values(abs_diffs),
                "percentage_diff": _summarize_values(pct_diffs),
            }
        aggregate_by_policy[policy_name] = policy_metrics
        diff_summary_by_policy[policy_name] = policy_diffs

    return {
        "config": {
            **asdict(config),
            "sla_minutes": float(sla_minutes),
            "rider_disruption": (
                asdict(rider_disruption)
                if rider_disruption is not None
                else None
            ),
        },
        "seeds": list(seeds),
        "policies": list(policies),
        "metrics": list(METRIC_DIRECTIONS.keys()),
        "aggregate": aggregate_by_policy,
        "paired_differences_vs_baseline": diff_summary_by_policy,
        "win_tie_loss_vs_baseline": _win_tie_loss_vs_baseline(per_seed, policies),
        "per_seed": per_seed,
    }


def _parse_seeds(raw_seeds: str) -> tuple[int, ...]:
    return tuple(int(part.strip()) for part in raw_seeds.split(",") if part.strip())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run multi-seed paired dispatch-policy comparison experiment."
    )
    parser.add_argument("--duration-minutes", type=float, default=DEFAULT_CONFIG.duration_minutes)
    parser.add_argument("--arrival-rate-per-hour", type=float, default=DEFAULT_CONFIG.arrival_rate_per_hour)
    parser.add_argument("--pickers-per-store", type=int, default=DEFAULT_CONFIG.pickers_per_store)
    parser.add_argument("--rider-speed-kmph", type=float, default=DEFAULT_CONFIG.rider_speed_kmph)
    parser.add_argument("--sla-minutes", type=float, default=DEFAULT_SLA_MINUTES)
    parser.add_argument(
        "--seeds",
        type=str,
        default=",".join(str(seed) for seed in DEFAULT_SEEDS),
    )
    parser.add_argument(
        "--output",
        type=str,
        default=DEFAULT_OUTPUT_NAME,
    )
    args = parser.parse_args()

    config = SimulationConfig(
        duration_minutes=args.duration_minutes,
        seed=DEFAULT_CONFIG.seed,
        arrival_rate_per_hour=args.arrival_rate_per_hour,
        pickers_per_store=args.pickers_per_store,
        rider_speed_kmph=args.rider_speed_kmph,
    )
    report = run_policy_comparison_experiment(
        config=config,
        seeds=_parse_seeds(args.seeds),
        sla_minutes=args.sla_minutes,
    )
    encoded = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
