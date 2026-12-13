from __future__ import annotations

import math
from dataclasses import asdict
from typing import Sequence

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    _rider_busy_minutes,
    _workload_metrics,
)
from app.benchmarking.runner import _TimedDispatchPolicy, _collect_metrics
from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import BaselineDispatcher, DispatchPolicy
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    StoreSelectionPolicy,
)
from app.simulation.engine import DigitalTwin, SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig

SUPPORTED_COMPARISON_POLICIES: tuple[str, ...] = (
    "baseline",
    "fairness_aware",
    "adaptive",
    "joint_store_rider",
)

COMPARED_NUMERIC_METRICS: tuple[str, ...] = (
    "completed_orders",
    "unfinished_orders",
    "average_delivery_time_minutes",
    "p95_delivery_time_minutes",
    "sla_achievement_rate",
    "total_delivery_distance_km",
    "rider_utilization",
    "rider_busy_time_stddev_minutes",
    "rider_busy_time_coefficient_of_variation",
)


def _build_policy_pair(
    policy_name: str,
    sla_minutes: float,
) -> tuple[DispatchPolicy, StoreSelectionPolicy]:
    if policy_name == "baseline":
        return BaselineDispatcher(), BaselineRandomStorePolicy()
    if policy_name == "fairness_aware":
        return FairnessAwareDispatcher(), BaselineRandomStorePolicy()
    if policy_name == "adaptive":
        return AdaptiveDispatcher(sla_minutes=sla_minutes), BaselineRandomStorePolicy()
    if policy_name == "joint_store_rider":
        joint_policy = JointStoreRiderPolicy()
        return joint_policy, joint_policy
    raise ValueError(f"Unsupported dispatch policy for comparison: {policy_name}")


def _run_single_policy(
    config: SimulationConfig,
    policy_name: str,
    *,
    sla_minutes: float,
    rider_disruption: RiderDisruptionConfig | None,
) -> dict[str, object]:
    dispatch_policy, store_selection_policy = _build_policy_pair(
        policy_name,
        sla_minutes,
    )
    timed_dispatch = _TimedDispatchPolicy(dispatch_policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=timed_dispatch,
        store_selection_policy=store_selection_policy,
        rider_disruption=rider_disruption,
    )
    initial_inventory = {
        store.id: dict(store.inventory) for store in twin.stores
    }
    result = twin.run()
    metrics, raw_metrics, _ = _collect_metrics(
        result,
        timed_dispatch.decision_latencies_ms,
        sla_minutes,
    )
    busy_minutes = _rider_busy_minutes(result)
    workload = _workload_metrics(busy_minutes)
    demand_fingerprint = _scenario_fingerprint(result, initial_inventory)

    combined_metrics: dict[str, int | float | None] = {
        "generated_orders": metrics["generated_orders"],
        "completed_orders": metrics["completed_orders"],
        "unfinished_orders": metrics["unfinished_orders"],
        "in_progress_orders": metrics["in_progress_orders"],
        "out_of_stock_orders": metrics["out_of_stock_orders"],
        "average_delivery_time_minutes": metrics["average_delivery_time_minutes"],
        "p95_delivery_time_minutes": metrics["p95_delivery_time_minutes"],
        "sla_achievement_rate": metrics["sla_achievement_rate"],
        "total_delivery_distance_km": float(
            raw_metrics["delivery_distance_total_km"]
        ),
        "average_delivery_distance_km": metrics["average_delivery_distance_km"],
        "rider_utilization": metrics["rider_utilization"],
        "rider_busy_time_stddev_minutes": workload[
            "rider_busy_time_stddev_minutes"
        ],
        "rider_busy_time_coefficient_of_variation": workload[
            "rider_busy_time_coefficient_of_variation"
        ],
        "dispatch_decision_latency_ms": metrics["dispatch_decision_latency_ms"],
        "dispatch_decision_count": metrics["dispatch_decision_count"],
    }
    return {
        "policy": policy_name,
        "demand_fingerprint": demand_fingerprint,
        "disruption_cohort": (
            tuple(
                item.to_dict()
                for item in twin.rider_availability.disruptions.values()
            )
            if twin.rider_availability is not None
            else ()
        ),
        "initial_inventory": initial_inventory,
        "metrics": combined_metrics,
    }


def _diff_against_baseline(
    baseline_metrics: dict[str, int | float | None],
    candidate_metrics: dict[str, int | float | None],
) -> dict[str, dict[str, float | None]]:
    differences: dict[str, dict[str, float | None]] = {}
    for metric_name in COMPARED_NUMERIC_METRICS:
        baseline_value = baseline_metrics.get(metric_name)
        candidate_value = candidate_metrics.get(metric_name)
        if baseline_value is None or candidate_value is None:
            differences[metric_name] = {
                "absolute_diff": None,
                "percentage_diff": None,
            }
            continue
        absolute_diff = float(candidate_value - baseline_value)
        percentage_diff = (
            round(absolute_diff / abs(baseline_value) * 100, 4)
            if baseline_value != 0
            else None
        )
        differences[metric_name] = {
            "absolute_diff": round(absolute_diff, 6),
            "percentage_diff": percentage_diff,
        }
    return differences


def compare_dispatch_policies(
    config: SimulationConfig,
    policies: Sequence[str] = SUPPORTED_COMPARISON_POLICIES,
    *,
    sla_minutes: float = 30.0,
    rider_disruption: RiderDisruptionConfig | None = None,
) -> dict[str, object]:
    """Run paired simulations across dispatch policies with identical initial state."""
    if not policies:
        raise ValueError("At least one dispatch policy must be specified")
    if len(set(policies)) != len(policies):
        raise ValueError("Dispatch policies for comparison must be unique")
    for policy_name in policies:
        if policy_name not in SUPPORTED_COMPARISON_POLICIES:
            raise ValueError(
                f"Unsupported dispatch policy for comparison: {policy_name}"
            )
    if (
        isinstance(sla_minutes, bool)
        or not math.isfinite(sla_minutes)
        or sla_minutes <= 0
    ):
        raise ValueError("sla_minutes must be finite and greater than zero")

    policy_runs: dict[str, dict[str, object]] = {}
    fingerprints: set[str] = set()
    disruption_cohorts: set[tuple[tuple[tuple[str, object], ...], ...]] = set()
    for policy_name in policies:
        run_output = _run_single_policy(
            config,
            policy_name,
            sla_minutes=float(sla_minutes),
            rider_disruption=rider_disruption,
        )
        fingerprints.add(str(run_output["demand_fingerprint"]))
        cohort = tuple(
            tuple(sorted(item.items()))
            for item in run_output["disruption_cohort"]  # type: ignore[attr-defined]
        )
        disruption_cohorts.add(cohort)
        policy_runs[policy_name] = run_output

    if len(fingerprints) != 1:
        raise RuntimeError(
            "Paired policy runs did not receive identical demand-generation scenarios"
        )
    if len(disruption_cohorts) != 1:
        raise RuntimeError(
            "Paired policy runs did not receive identical rider disruption schedules"
        )
    shared_fingerprint = next(iter(fingerprints))

    baseline_run = policy_runs.get("baseline")
    differences_vs_baseline: dict[str, dict[str, dict[str, float | None]]] | None = None
    if baseline_run is not None:
        baseline_metrics = baseline_run["metrics"]
        assert isinstance(baseline_metrics, dict)
        differences_vs_baseline = {
            policy_name: _diff_against_baseline(
                baseline_metrics,
                run_output["metrics"],  # type: ignore[arg-type]
            )
            for policy_name, run_output in policy_runs.items()
        }

    return {
        "config": {
            **asdict(config),
            "sla_minutes": float(sla_minutes),
        },
        "policies": list(policies),
        "demand_fingerprint": shared_fingerprint,
        "baseline_policy": "baseline" if baseline_run is not None else None,
        "results": {
            policy_name: {
                "demand_fingerprint": run_output["demand_fingerprint"],
                "metrics": run_output["metrics"],
            }
            for policy_name, run_output in policy_runs.items()
        },
        "differences_vs_baseline": differences_vs_baseline,
    }
