import argparse
import json
from pathlib import Path

from app.benchmarking.runner import run_benchmark
from app.simulation.engine import SimulationConfig


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark baseline and adaptive SwiftOps dispatch policies."
    )
    parser.add_argument("--duration-minutes", type=float, default=240.0)
    parser.add_argument("--arrival-rate-per-hour", type=float, default=24.0)
    parser.add_argument("--sla-minutes", type=float, default=30.0)
    parser.add_argument("--seeds", default="1,2,3", help="Comma-separated integer seeds")
    parser.add_argument("--output", type=Path, help="Optional path for the JSON report")
    args = parser.parse_args()

    try:
        seeds = [int(value.strip()) for value in args.seeds.split(",") if value.strip()]
    except ValueError as error:
        parser.error(f"Invalid seed list: {error}")

    report = run_benchmark(
        config=SimulationConfig(
            duration_minutes=args.duration_minutes,
            arrival_rate_per_hour=args.arrival_rate_per_hour,
        ),
        seeds=seeds,
        sla_minutes=args.sla_minutes,
    )
    serialized_report = json.dumps(report, indent=2, sort_keys=True)
    if args.output is None:
        print(serialized_report)
    else:
        args.output.write_text(f"{serialized_report}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
