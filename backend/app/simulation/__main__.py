from __future__ import annotations

import argparse
import json

from app.benchmarking.kpis import compare_baseline_vs_swiftops, run_preset_scenario
from app.simulation.engine import SimulationConfig, run_simulation
from app.storage.sqlite_store import DEFAULT_DB_PATH


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the SwiftOps AI Bengaluru delivery digital twin."
    )
    parser.add_argument(
        "--scenario",
        type=str,
        default=None,
        help="Preset scenario ID (A, B, C, or D).",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--engine",
        type=str,
        default="baseline",
        choices=("baseline", "nearest_rider_legacy", "swiftops_p2", "swiftops_p3", "swiftops_p4", "swiftops"),
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Run Baseline vs SwiftOps side-by-side comparison for the preset scenario.",
    )
    parser.add_argument("--duration-minutes", type=float, default=None)
    parser.add_argument("--arrival-rate-per-hour", type=float, default=None)
    parser.add_argument("--rider-count", type=int, default=None)
    parser.add_argument(
        "--no-persist",
        action="store_true",
        help="Do not write the run summary to SQLite.",
    )
    args = parser.parse_args()

    if args.scenario:
        if args.compare:
            engine = "swiftops_p3" if args.engine == "baseline" else args.engine
            report = compare_baseline_vs_swiftops(
                args.scenario,
                seed=args.seed,
                engine_name=engine,
                duration_minutes=args.duration_minutes,
                arrival_rate_per_hour=args.arrival_rate_per_hour,
                rider_count=args.rider_count,
                persist_db_path=None if args.no_persist else DEFAULT_DB_PATH,
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return
        report = run_preset_scenario(
            args.scenario,
            seed=args.seed,
            engine_name=args.engine,
            duration_minutes=args.duration_minutes,
            arrival_rate_per_hour=args.arrival_rate_per_hour,
            rider_count=args.rider_count,
            persist_db_path=None if args.no_persist else DEFAULT_DB_PATH,
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return

    config = SimulationConfig(
        duration_minutes=(
            args.duration_minutes if args.duration_minutes is not None else 240.0
        ),
        seed=args.seed,
        arrival_rate_per_hour=(
            args.arrival_rate_per_hour
            if args.arrival_rate_per_hour is not None
            else 24.0
        ),
        rider_count=args.rider_count if args.rider_count is not None else 30,
    )
    result = run_simulation(config)
    print(json.dumps(result.summary(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
