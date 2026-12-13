import argparse
import hashlib
import json
import math
from dataclasses import asdict, replace
from pathlib import Path
from statistics import mean, median
from typing import Sequence

from app.benchmarking.runner import _aggregate_metrics, _collect_metrics
from app.optimization.baseline import BaselineDispatcher
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryAwareStoreSelectionPolicy,
)
from app.simulation.engine import (
    DigitalTwin,
    SimulationConfig,
    SimulationResult,
)

DEFAULT_SEEDS = tuple(range(1, 31))
DEFAULT_HIGHER_LOAD_ARRIVAL_RATE = 48.0
DEFAULT_SLA_MINUTES = 30.0
METRICS_TO_COMPARE = (
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "average_delivery_distance_km",
    "completed_orders",
    "unfinished_orders",
    "stockout_rate",
    "average_picker_wait_minutes",
)


def _scenario_fingerprint(
    result: SimulationResult,
    initial_inventory: dict[str, dict[str, int]],
) -> str:
    scenario = {
        "config": asdict(result.config),
        "initial_inventory": initial_inventory,
        "orders": [
            {
                "id": order.id,
                "created_at": order.created_at,
                "customer_position": order.customer_position,
                "lines": [
                    {"product_id": line.product_id, "quantity": line.quantity}
                    for line in order.lines
                ],
            }
            for order in result.orders
        ],
    }
    encoded_scenario = json.dumps(
        scenario,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded_scenario).hexdigest()


def _picker_wait_observations(
    result: SimulationResult,
) -> tuple[float, ...]:
    picker_start_times = {
        event.entity_id: event.time_minutes
        for event in result.events
        if event.entity_type == "order"
        and event.event_type == "state_changed"
        and event.details == "queued->picking"
    }
    waits = []
    for order in result.orders:
        picker_start = picker_start_times.get(order.id)
        if picker_start is None:
            continue
        wait_minutes = picker_start - order.created_at
        if wait_minutes < -1e-6:
            raise RuntimeError(
                f"Order {order.id} started picking before it was created"
            )
        waits.append(max(0.0, wait_minutes))
    return tuple(waits)


def _collect_store_selection_metrics(
    result: SimulationResult,
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
]:
    metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        (),
        sla_minutes,
    )
    picker_waits = _picker_wait_observations(result)
    generated_orders = metrics["generated_orders"]
    out_of_stock_orders = metrics["out_of_stock_orders"]
    metrics["stockout_rate"] = (
        out_of_stock_orders / generated_orders if generated_orders else None
    )
    metrics["average_picker_wait_minutes"] = (
        mean(picker_waits) if picker_waits else None
    )
    metrics["picker_wait_observations"] = len(picker_waits)
    raw_metrics["picker_wait_total_minutes"] = sum(picker_waits)
    raw_metrics["picker_wait_observations"] = len(picker_waits)
    return metrics, raw_metrics, delivery_times


def _run_store_policy(
    config: SimulationConfig,
    store_selection_policy: BaselineRandomStorePolicy
    | InventoryAwareStoreSelectionPolicy,
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
    str,
]:
    twin = DigitalTwin(
        config,
        dispatch_policy=BaselineDispatcher(),
        store_selection_policy=store_selection_policy,
    )
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    result = twin.run()
    metrics, raw_metrics, delivery_times = _collect_store_selection_metrics(
        result,
        sla_minutes,
    )
    return (
        metrics,
        raw_metrics,
        delivery_times,
        _scenario_fingerprint(result, initial_inventory),
    )


def _paired_differences(
    baseline: dict[str, int | float | None],
    experimental: dict[str, int | float | None],
) -> dict[str, float | None]:
    return {
        metric: (
            round(float(experimental[metric]) - float(baseline[metric]), 6)
            if baseline[metric] is not None
            and experimental[metric] is not None
            else None
        )
        for metric in METRICS_TO_COMPARE
    }


def _difference_summary(
    paired_differences: Sequence[dict[str, float | None]],
) -> dict[str, dict[str, float | int | None]]:
    summary: dict[str, dict[str, float | int | None]] = {}
    for metric in METRICS_TO_COMPARE:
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


def _aggregate_store_metrics(
    per_seed_raw: Sequence[dict[str, int | float]],
    per_seed_delivery_times: Sequence[Sequence[float]],
) -> dict[str, int | float | None]:
    aggregate = _aggregate_metrics(per_seed_raw, per_seed_delivery_times)
    generated_orders = sum(
        metrics["generated_orders"] for metrics in per_seed_raw
    )
    out_of_stock_orders = sum(
        metrics["out_of_stock_orders"] for metrics in per_seed_raw
    )
    picker_wait_count = sum(
        metrics["picker_wait_observations"] for metrics in per_seed_raw
    )
    picker_wait_total = sum(
        metrics["picker_wait_total_minutes"] for metrics in per_seed_raw
    )
    aggregate["stockout_rate"] = (
        out_of_stock_orders / generated_orders if generated_orders else None
    )
    aggregate["average_picker_wait_minutes"] = (
        picker_wait_total / picker_wait_count if picker_wait_count else None
    )
    aggregate["picker_wait_observations"] = picker_wait_count
    return aggregate


def run_store_selection_benchmark(
    *,
    config: SimulationConfig | None = None,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    higher_load_arrival_rate_per_hour: float = DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    sla_minutes: float = DEFAULT_SLA_MINUTES,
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
        raise ValueError("Higher-load rate must exceed normal arrival rate")
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")

    scenarios = (
        ("normal", base_config.arrival_rate_per_hour),
        ("higher_load", higher_load_arrival_rate_per_hour),
    )
    scenario_results: dict[str, object] = {}
    paired_run_count = 0

    for scenario_name, arrival_rate in scenarios:
        baseline_raw: list[dict[str, int | float]] = []
        experimental_raw: list[dict[str, int | float]] = []
        baseline_delivery_times: list[tuple[float, ...]] = []
        experimental_delivery_times: list[tuple[float, ...]] = []
        per_seed: list[dict[str, object]] = []
        paired_differences: list[dict[str, float | None]] = []

        for seed in seed_values:
            seed_config = replace(
                base_config,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
            )
            (
                baseline_metrics,
                baseline_details,
                baseline_times,
                baseline_fingerprint,
            ) = _run_store_policy(
                seed_config,
                BaselineRandomStorePolicy(),
                sla_minutes,
            )
            (
                experimental_metrics,
                experimental_details,
                experimental_times,
                experimental_fingerprint,
            ) = _run_store_policy(
                seed_config,
                InventoryAwareStoreSelectionPolicy(),
                sla_minutes,
            )
            if baseline_fingerprint != experimental_fingerprint:
                raise RuntimeError(
                    f"Policies received different exogenous scenarios for "
                    f"seed {seed} in {scenario_name}"
                )
            paired_run_count += 1
            differences = _paired_differences(
                baseline_metrics,
                experimental_metrics,
            )
            paired_differences.append(differences)
            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": baseline_fingerprint,
                    "baseline": baseline_metrics,
                    "workload_aware": experimental_metrics,
                    "workload_aware_minus_baseline": differences,
                }
            )
            baseline_raw.append(baseline_details)
            experimental_raw.append(experimental_details)
            baseline_delivery_times.append(baseline_times)
            experimental_delivery_times.append(experimental_times)

        baseline_aggregate = _aggregate_store_metrics(
            baseline_raw,
            baseline_delivery_times,
        )
        experimental_aggregate = _aggregate_store_metrics(
            experimental_raw,
            experimental_delivery_times,
        )
        scenario_results[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "baseline": baseline_aggregate,
                "workload_aware": experimental_aggregate,
                "workload_aware_minus_baseline": _paired_differences(
                    baseline_aggregate,
                    experimental_aggregate,
                ),
                "paired_seed_difference_summary": _difference_summary(
                    paired_differences
                ),
            },
        }

    return {
        "configuration": {
            "duration_minutes": base_config.duration_minutes,
            "normal_arrival_rate_per_hour": base_config.arrival_rate_per_hour,
            "higher_load_arrival_rate_per_hour": (
                higher_load_arrival_rate_per_hour
            ),
            "pickers_per_store": base_config.pickers_per_store,
            "rider_speed_kmph": base_config.rider_speed_kmph,
            "sla_minutes": sla_minutes,
            "seeds": list(seed_values),
        },
        "metric_definitions": {
            "average_delivery_time_minutes": (
                "Mean creation-to-delivery time for completed orders."
            ),
            "p95_delivery_time_minutes": (
                "Nearest-rank P95 of completed-order delivery times."
            ),
            "sla_achievement_rate": (
                "On-time completed deliveries divided by all generated orders; "
                "out-of-stock and unfinished orders are misses."
            ),
            "average_delivery_distance_km": (
                "Mean pickup plus store-to-customer distance for completed orders."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff, including "
                "out-of-stock and in-progress orders."
            ),
            "stockout_rate": (
                "Orders in OUT_OF_STOCK state at the cutoff divided by generated "
                "orders."
            ),
            "average_picker_wait_minutes": (
                "Mean order-creation-to-picker-start time among orders that entered "
                "picking; orders rejected before picker enqueue are excluded."
            ),
        },
        "scenario_fairness": {
            "matched_exogenous_scenario_pairs": paired_run_count,
            "fingerprint_matches_required": True,
            "fingerprint_excludes_selected_store": True,
            "fingerprint_includes_config_inventory_and_order_requests": True,
        },
        "scenarios": scenario_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Paired benchmark for baseline and workload-aware store selection."
    )
    parser.add_argument("--duration-minutes", type=float, default=240.0)
    parser.add_argument("--normal-arrival-rate-per-hour", type=float, default=24.0)
    parser.add_argument(
        "--higher-load-arrival-rate-per-hour",
        type=float,
        default=DEFAULT_HIGHER_LOAD_ARRIVAL_RATE,
    )
    parser.add_argument("--pickers-per-store", type=int, default=2)
    parser.add_argument("--rider-speed-kmph", type=float, default=18.0)
    parser.add_argument("--sla-minutes", type=float, default=DEFAULT_SLA_MINUTES)
    parser.add_argument(
        "--seeds",
        default=",".join(str(seed) for seed in DEFAULT_SEEDS),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    try:
        seeds = tuple(
            int(value.strip())
            for value in args.seeds.split(",")
            if value.strip()
        )
    except ValueError as error:
        parser.error(f"Invalid seed list: {error}")

    report = run_store_selection_benchmark(
        config=SimulationConfig(
            duration_minutes=args.duration_minutes,
            arrival_rate_per_hour=args.normal_arrival_rate_per_hour,
            pickers_per_store=args.pickers_per_store,
            rider_speed_kmph=args.rider_speed_kmph,
        ),
        seeds=seeds,
        higher_load_arrival_rate_per_hour=args.higher_load_arrival_rate_per_hour,
        sla_minutes=args.sla_minutes,
    )
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.output is None:
        print(output)
    else:
        args.output.write_text(f"{output}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
