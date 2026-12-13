import hashlib
import json
import math
import time
from dataclasses import replace
from typing import Callable, Sequence

from app.optimization.adaptive import (
    AdaptiveDispatcher,
    AdaptiveDispatchScales,
    AdaptiveDispatchWeights,
)
from app.optimization.baseline import (
    BaselineDispatcher,
    DispatchPolicy,
    DispatchRider,
    Position,
    haversine_distance_km,
)
from app.optimization.dispatch_context import (
    DispatchContext,
    ObservedOrderSnapshot,
)
from app.simulation.engine import (
    DigitalTwin,
    OrderStatus,
    SimulationConfig,
    SimulationResult,
)


class _TimedDispatchPolicy:
    def __init__(self, policy: DispatchPolicy) -> None:
        self.policy = policy
        self.decision_latencies_ms: list[float] = []

    def _measure(self, selection: Callable[[], DispatchRider | None]) -> DispatchRider | None:
        started_at = time.perf_counter_ns()
        try:
            return selection()
        finally:
            elapsed_ms = (time.perf_counter_ns() - started_at) / 1_000_000
            self.decision_latencies_ms.append(elapsed_ms)

    def select_rider(
        self,
        order_id: str,
        pickup_position: Position,
        available_riders: Sequence[DispatchRider],
    ) -> DispatchRider | None:
        return self._measure(
            lambda: self.policy.select_rider(
                order_id,
                pickup_position,
                available_riders,
            )
        )

    def select_rider_with_context(
        self,
        order_id: str,
        pickup_position: Position,
        customer_position: Position,
        available_riders: Sequence[DispatchRider],
        order_created_at: float,
        current_time_minutes: float,
        rider_speed_kmph: float,
    ) -> DispatchRider | None:
        contextual_selector = getattr(
            self.policy,
            "select_rider_with_context",
            None,
        )
        if callable(contextual_selector):
            return self._measure(
                lambda: contextual_selector(
                    order_id=order_id,
                    pickup_position=pickup_position,
                    customer_position=customer_position,
                    available_riders=available_riders,
                    order_created_at=order_created_at,
                    current_time_minutes=current_time_minutes,
                    rider_speed_kmph=rider_speed_kmph,
                )
            )
        return self.select_rider(order_id, pickup_position, available_riders)

    def select_rider_from_context_with_history(
        self,
        context: DispatchContext,
        observed_orders: Sequence[ObservedOrderSnapshot],
    ) -> DispatchRider | None:
        history_selector = getattr(
            self.policy,
            "select_rider_from_context_with_history",
            None,
        )
        if callable(history_selector):
            return self._measure(
                lambda: history_selector(context, observed_orders)
            )

        context_selector = getattr(
            self.policy,
            "select_rider_from_context",
            None,
        )
        if callable(context_selector):
            return self._measure(lambda: context_selector(context))

        return self.select_rider_with_context(
            order_id=context.ready_order.id,
            pickup_position=context.ready_order.store.position,
            customer_position=context.ready_order.customer_position,
            available_riders=context.available_riders,
            order_created_at=context.ready_order.created_at,
            current_time_minutes=context.current_time_minutes,
            rider_speed_kmph=context.rider_speed_kmph,
        )


def _scenario_fingerprint(
    result: SimulationResult,
    initial_inventory: dict[str, dict[str, int]],
) -> str:
    scenario = {
        "initial_inventory": initial_inventory,
        "orders": [
            {
                "id": order.id,
                "store_id": order.store_id,
                "customer_position": order.customer_position,
                "lines": [
                    {"product_id": line.product_id, "quantity": line.quantity}
                    for line in order.lines
                ],
                "created_at": order.created_at,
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


def _run_policy(
    config: SimulationConfig,
    policy: DispatchPolicy,
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
    str,
]:
    timed_policy = _TimedDispatchPolicy(policy)
    twin = DigitalTwin(config, dispatch_policy=timed_policy)
    initial_inventory = {
        store.id: dict(store.inventory)
        for store in twin.stores
    }
    result = twin.run()
    metrics, raw_metrics, delivery_times = _collect_metrics(
        result,
        timed_policy.decision_latencies_ms,
        sla_minutes,
    )
    fingerprint = _scenario_fingerprint(result, initial_inventory)
    return metrics, raw_metrics, delivery_times, fingerprint


def _percentile_nearest_rank(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered_values = sorted(values)
    rank = max(1, math.ceil(percentile / 100 * len(ordered_values)))
    return ordered_values[rank - 1]


def _collect_metrics(
    result: SimulationResult,
    decision_latencies_ms: Sequence[float],
    sla_minutes: float,
) -> tuple[
    dict[str, int | float | None],
    dict[str, int | float],
    tuple[float, ...],
]:
    orders = result.orders
    completed_orders = [
        order for order in orders if order.status is OrderStatus.DELIVERED
    ]
    in_progress_orders = [
        order
        for order in orders
        if order.status not in {OrderStatus.DELIVERED, OrderStatus.OUT_OF_STOCK}
    ]
    on_time_orders = [
        order
        for order in completed_orders
        if order.delivered_at is not None
        and order.delivered_at - order.created_at <= sla_minutes
    ]
    assignments_by_order = {
        assignment.order_id: assignment
        for assignment in result.dispatch_metrics.assignments
    }
    stores_by_id = {store.id: store for store in result.stores}
    completed_distance_km = 0.0
    for order in completed_orders:
        assignment = assignments_by_order[order.id]
        store = stores_by_id[order.store_id]
        completed_distance_km += assignment.pickup_distance_km + haversine_distance_km(
            store.position,
            order.customer_position,
        )

    completed_count = len(completed_orders)
    order_count = len(orders)
    delivery_times = tuple(
        order.delivered_at - order.created_at
        for order in completed_orders
        if order.delivered_at is not None
    )
    delivery_time_total = sum(delivery_times)
    decision_count = len(decision_latencies_ms)
    decision_latency_total_ms = sum(decision_latencies_ms)
    dispatch_metrics = result.dispatch_metrics.summary(
        result.config.duration_minutes,
        [rider.id for rider in result.riders],
    )
    average_delivery_time = (
        delivery_time_total / completed_count if completed_count else None
    )
    sla_rate = len(on_time_orders) / order_count if order_count else None
    average_delivery_distance = (
        completed_distance_km / completed_count if completed_count else None
    )
    average_decision_latency = (
        decision_latency_total_ms / decision_count if decision_count else None
    )
    metrics: dict[str, int | float | None] = {
        "generated_orders": order_count,
        "completed_orders": completed_count,
        "unfinished_orders": order_count - completed_count,
        "in_progress_orders": len(in_progress_orders),
        "out_of_stock_orders": order_count - completed_count - len(in_progress_orders),
        "average_delivery_time_minutes": average_delivery_time,
        "p95_delivery_time_minutes": _percentile_nearest_rank(delivery_times, 95),
        "sla_achievement_rate": sla_rate,
        "average_delivery_distance_km": average_delivery_distance,
        "rider_utilization": dispatch_metrics["fleet_utilization"],
        "dispatch_decision_latency_ms": average_decision_latency,
        "dispatch_decision_count": decision_count,
    }
    raw_metrics: dict[str, int | float] = {
        "generated_orders": order_count,
        "completed_orders": completed_count,
        "unfinished_orders": order_count - completed_count,
        "in_progress_orders": len(in_progress_orders),
        "out_of_stock_orders": order_count - completed_count - len(in_progress_orders),
        "on_time_orders": len(on_time_orders),
        "delivery_time_total_minutes": delivery_time_total,
        "delivery_distance_total_km": completed_distance_km,
        "rider_utilization": float(dispatch_metrics["fleet_utilization"]),
        "decision_latency_total_ms": decision_latency_total_ms,
        "decision_count": decision_count,
    }
    return metrics, raw_metrics, delivery_times


def _percentage_improvement(
    baseline: int | float | None,
    adaptive: int | float | None,
    *,
    higher_is_better: bool,
) -> float | None:
    if baseline is None or adaptive is None or baseline == 0:
        return None
    difference = adaptive - baseline if higher_is_better else baseline - adaptive
    return round(difference / abs(baseline) * 100, 4)


def _improvements(
    baseline: dict[str, int | float | None],
    adaptive: dict[str, int | float | None],
) -> dict[str, float | None]:
    directions = {
        "average_delivery_time_minutes": False,
        "p95_delivery_time_minutes": False,
        "sla_achievement_rate": True,
        "average_delivery_distance_km": False,
        "rider_utilization": True,
        "completed_orders": True,
        "unfinished_orders": False,
        "dispatch_decision_latency_ms": False,
    }
    return {
        metric: _percentage_improvement(
            baseline[metric],
            adaptive[metric],
            higher_is_better=higher_is_better,
        )
        for metric, higher_is_better in directions.items()
    }


def _aggregate_metrics(
    per_seed_raw: Sequence[dict[str, int | float]],
    per_seed_delivery_times: Sequence[Sequence[float]],
) -> dict[str, int | float | None]:
    sums = {
        name: sum(metrics[name] for metrics in per_seed_raw)
        for name in (
            "generated_orders",
            "completed_orders",
            "unfinished_orders",
            "in_progress_orders",
            "out_of_stock_orders",
            "on_time_orders",
            "delivery_time_total_minutes",
            "delivery_distance_total_km",
            "decision_latency_total_ms",
            "decision_count",
        )
    }
    generated = sums["generated_orders"]
    completed = sums["completed_orders"]
    decisions = sums["decision_count"]
    delivery_times = [
        delivery_time
        for seed_times in per_seed_delivery_times
        for delivery_time in seed_times
    ]
    return {
        "runs": len(per_seed_raw),
        "generated_orders": generated,
        "completed_orders": completed,
        "unfinished_orders": sums["unfinished_orders"],
        "in_progress_orders": sums["in_progress_orders"],
        "out_of_stock_orders": sums["out_of_stock_orders"],
        "average_delivery_time_minutes": (
            sums["delivery_time_total_minutes"] / completed if completed else None
        ),
        "p95_delivery_time_minutes": _percentile_nearest_rank(delivery_times, 95),
        "sla_achievement_rate": (
            sums["on_time_orders"] / generated if generated else None
        ),
        "average_delivery_distance_km": (
            sums["delivery_distance_total_km"] / completed if completed else None
        ),
        "rider_utilization": (
            sum(metrics["rider_utilization"] for metrics in per_seed_raw)
            / len(per_seed_raw)
            if per_seed_raw
            else None
        ),
        "dispatch_decision_latency_ms": (
            sums["decision_latency_total_ms"] / decisions if decisions else None
        ),
        "dispatch_decision_count": decisions,
    }


def run_benchmark(
    config: SimulationConfig | None = None,
    seeds: Sequence[int] = (1, 2, 3),
    sla_minutes: float = 30.0,
    adaptive_weights: AdaptiveDispatchWeights | None = None,
    adaptive_scales: AdaptiveDispatchScales | None = None,
) -> dict[str, object]:
    base_config = SimulationConfig() if config is None else config
    seed_values = tuple(seeds)
    if not seed_values:
        raise ValueError("At least one random seed is required")
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seed_values):
        raise ValueError("Seeds must be integers")
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")

    per_seed_results: list[dict[str, object]] = []
    baseline_raw: list[dict[str, int | float]] = []
    adaptive_raw: list[dict[str, int | float]] = []
    baseline_delivery_times: list[tuple[float, ...]] = []
    adaptive_delivery_times: list[tuple[float, ...]] = []
    for seed in seed_values:
        seed_config = replace(base_config, seed=seed)
        (
            baseline_metrics,
            baseline_details,
            baseline_seed_delivery_times,
            baseline_fingerprint,
        ) = _run_policy(
            seed_config,
            BaselineDispatcher(),
            sla_minutes,
        )
        (
            adaptive_metrics,
            adaptive_details,
            adaptive_seed_delivery_times,
            adaptive_fingerprint,
        ) = _run_policy(
            seed_config,
            AdaptiveDispatcher(
                weights=adaptive_weights,
                scales=adaptive_scales,
                sla_minutes=sla_minutes,
            ),
            sla_minutes,
        )
        if baseline_fingerprint != adaptive_fingerprint:
            raise RuntimeError(f"Policies received different scenarios for seed {seed}")

        per_seed_results.append(
            {
                "seed": seed,
                "scenario_fingerprint": baseline_fingerprint,
                "baseline": baseline_metrics,
                "adaptive": adaptive_metrics,
                "improvement_percentages": _improvements(
                    baseline_metrics,
                    adaptive_metrics,
                ),
                "sla_achievement_rate_percentage_points": (
                    round(
                        (
                            adaptive_metrics["sla_achievement_rate"]
                            - baseline_metrics["sla_achievement_rate"]
                        )
                        * 100,
                        4,
                    )
                    if baseline_metrics["sla_achievement_rate"] is not None
                    and adaptive_metrics["sla_achievement_rate"] is not None
                    else None
                ),
            }
        )
        baseline_raw.append(baseline_details)
        adaptive_raw.append(adaptive_details)
        baseline_delivery_times.append(baseline_seed_delivery_times)
        adaptive_delivery_times.append(adaptive_seed_delivery_times)

    baseline_aggregate = _aggregate_metrics(baseline_raw, baseline_delivery_times)
    adaptive_aggregate = _aggregate_metrics(adaptive_raw, adaptive_delivery_times)
    return {
        "configuration": {
            "duration_minutes": base_config.duration_minutes,
            "arrival_rate_per_hour": base_config.arrival_rate_per_hour,
            "pickers_per_store": base_config.pickers_per_store,
            "rider_speed_kmph": base_config.rider_speed_kmph,
            "sla_minutes": sla_minutes,
            "seeds": list(seed_values),
        },
        "metric_definitions": {
            "sla_achievement_rate": (
                "On-time deliveries divided by all generated orders; "
                "unfinished and out-of-stock orders count as misses."
            ),
            "average_delivery_time_minutes": (
                "Mean order-creation-to-delivery time for completed orders only."
            ),
            "p95_delivery_time_minutes": (
                "95th percentile of completed-order delivery times using nearest rank."
            ),
            "average_delivery_distance_km": (
                "Mean completed-order pickup plus delivery route distance."
            ),
            "rider_utilization": (
                "Fleet busy minutes divided by total rider minutes; higher is reported "
                "as positive relative change but is not always operationally preferable."
            ),
            "unfinished_orders": (
                "Generated orders not delivered by the simulation cutoff, including "
                "in-progress and out-of-stock orders."
            ),
            "dispatch_decision_latency_ms": (
                "Mean wall-clock time spent inside the policy's rider-selection method."
            ),
        },
        "per_seed": per_seed_results,
        "aggregate": {
            "baseline": baseline_aggregate,
            "adaptive": adaptive_aggregate,
            "improvement_percentages": _improvements(
                baseline_aggregate,
                adaptive_aggregate,
            ),
            "sla_achievement_rate_percentage_points": (
                round(
                    (
                        adaptive_aggregate["sla_achievement_rate"]
                        - baseline_aggregate["sla_achievement_rate"]
                    )
                    * 100,
                    4,
                )
                if baseline_aggregate["sla_achievement_rate"] is not None
                and adaptive_aggregate["sla_achievement_rate"] is not None
                else None
            ),
        },
    }
