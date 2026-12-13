import argparse
import itertools
import json
import math
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Sequence

from app.benchmarking.runner import _aggregate_metrics, _run_policy
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import BaselineDispatcher, haversine_distance_km
from app.optimization.demand_by_zone import ObservedOrder
from app.optimization.dispatch_context import (
    DEFAULT_SLA_MINUTES,
    DispatchContext,
    ObservedOrderSnapshot,
)
from app.optimization.network_response import (
    calculate_assignment_response_impact,
    zone_for_location,
)
from app.optimization.network_response_dispatcher import (
    NetworkResponseDispatcher,
)
from app.simulation.engine import SimulationConfig

DEFAULT_DEVELOPMENT_SEEDS = tuple(range(31, 51))
DEFAULT_HOLDOUT_SEEDS = tuple(range(71, 91))
DEFAULT_HORIZONS_MINUTES = (15.0, 30.0, 60.0, 120.0)
DEFAULT_THRESHOLDS_ORDER_MINUTES = (0.0, 0.25, 0.5, 1.0)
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


@dataclass(frozen=True)
class ZoneHorizonContribution:
    zone_id: str
    recent_order_count: int
    expected_future_orders: float
    nearest_response_minutes: float
    network_response_minutes: float
    contribution_order_minutes: float


@dataclass(frozen=True)
class HorizonNetworkBenefit:
    nearest_rider_id: str
    network_rider_id: str
    zones: tuple[ZoneHorizonContribution, ...]
    total_coverage_benefit_order_minutes: float
    extra_pickup_time_minutes: float
    net_benefit_order_minutes: float


@dataclass(frozen=True)
class HorizonSelectiveDecision:
    order_id: str
    time_minutes: float
    nearest_rider_id: str | None
    network_rider_id: str | None
    selected_rider_id: str | None
    threshold_order_minutes: float
    net_benefit_order_minutes: float | None
    accepted_network_candidate: bool
    zone_contributions: tuple[ZoneHorizonContribution, ...]


def estimate_expected_future_orders_by_zone(
    context: DispatchContext,
    observed_orders: Sequence[ObservedOrderSnapshot],
    *,
    forecast_horizon_minutes: float,
    history_window_minutes: float = 60.0,
) -> tuple[tuple[str, int, float], ...]:
    if (
        not math.isfinite(forecast_horizon_minutes)
        or forecast_horizon_minutes <= 0
    ):
        raise ValueError(
            "forecast_horizon_minutes must be finite and greater than zero"
        )
    if (
        not math.isfinite(history_window_minutes)
        or history_window_minutes <= 0
    ):
        raise ValueError(
            "history_window_minutes must be finite and greater than zero"
        )
    if not context.stores:
        raise ValueError("At least one store is required to define service zones")

    window_start = context.current_time_minutes - history_window_minutes
    counts = {store.id: 0 for store in context.stores}
    for order in observed_orders:
        if order.id == context.ready_order.id:
            continue
        if order.created_at >= context.current_time_minutes:
            continue
        if order.created_at < window_start:
            continue
        zone_id = zone_for_location(context, order.customer_position)
        counts[zone_id] += 1

    scale = forecast_horizon_minutes / history_window_minutes
    return tuple(
        (store.id, counts[store.id], counts[store.id] * scale)
        for store in context.stores
    )


def calculate_horizon_network_benefit(
    context: DispatchContext,
    observed_orders: Sequence[ObservedOrderSnapshot],
    nearest_rider_id: str,
    network_rider_id: str,
    *,
    forecast_horizon_minutes: float,
    history_window_minutes: float = 60.0,
) -> HorizonNetworkBenefit:
    expected_orders = estimate_expected_future_orders_by_zone(
        context,
        observed_orders,
        forecast_horizon_minutes=forecast_horizon_minutes,
        history_window_minutes=history_window_minutes,
    )
    nearest_impact = calculate_assignment_response_impact(
        context,
        nearest_rider_id,
    )
    network_impact = calculate_assignment_response_impact(
        context,
        network_rider_id,
    )
    nearest_responses = {
        response.zone_id: response.response_time_minutes
        for response in nearest_impact.after.zone_responses
    }
    network_responses = {
        response.zone_id: response.response_time_minutes
        for response in network_impact.after.zone_responses
    }
    zones = tuple(
        ZoneHorizonContribution(
            zone_id=zone_id,
            recent_order_count=recent_order_count,
            expected_future_orders=expected_count,
            nearest_response_minutes=nearest_responses[zone_id],
            network_response_minutes=network_responses[zone_id],
            contribution_order_minutes=expected_count
            * (nearest_responses[zone_id] - network_responses[zone_id]),
        )
        for zone_id, recent_order_count, expected_count in expected_orders
    )
    total_benefit = sum(
        zone.contribution_order_minutes for zone in zones
    )
    available_riders = {
        rider.id: rider for rider in context.available_riders
    }
    nearest = available_riders[nearest_rider_id]
    network = available_riders[network_rider_id]
    extra_pickup_time = max(
        0.0,
        haversine_distance_km(
            network.position,
            context.ready_order.store.position,
        )
        - haversine_distance_km(
            nearest.position,
            context.ready_order.store.position,
        ),
    ) / context.rider_speed_kmph * 60
    return HorizonNetworkBenefit(
        nearest_rider_id=nearest_rider_id,
        network_rider_id=network_rider_id,
        zones=zones,
        total_coverage_benefit_order_minutes=total_benefit,
        extra_pickup_time_minutes=extra_pickup_time,
        net_benefit_order_minutes=total_benefit - extra_pickup_time,
    )


class HorizonSelectiveDispatcher(NetworkResponseDispatcher):
    def __init__(
        self,
        *,
        forecast_horizon_minutes: float,
        minimum_net_benefit_order_minutes: float,
        history_window_minutes: float = 60.0,
        smoothing: float = 1.0,
        sla_minutes: float = DEFAULT_SLA_MINUTES,
    ) -> None:
        if (
            not math.isfinite(minimum_net_benefit_order_minutes)
            or minimum_net_benefit_order_minutes < 0
        ):
            raise ValueError(
                "minimum_net_benefit_order_minutes must be finite and non-negative"
            )
        if (
            not math.isfinite(forecast_horizon_minutes)
            or forecast_horizon_minutes <= 0
        ):
            raise ValueError(
                "forecast_horizon_minutes must be finite and greater than zero"
            )
        if (
            not math.isfinite(history_window_minutes)
            or history_window_minutes <= 0
        ):
            raise ValueError(
                "history_window_minutes must be finite and greater than zero"
            )
        super().__init__(
            window_minutes=history_window_minutes,
            smoothing=smoothing,
            sla_minutes=sla_minutes,
        )
        self.forecast_horizon_minutes = forecast_horizon_minutes
        self.history_window_minutes = history_window_minutes
        self.minimum_net_benefit_order_minutes = (
            minimum_net_benefit_order_minutes
        )
        self.horizon_decisions: list[HorizonSelectiveDecision] = []

    def select_rider_from_context_with_history(
        self,
        context: DispatchContext,
        observed_orders: Sequence[ObservedOrder],
    ):
        historical_orders = tuple(
            order
            for order in observed_orders
            if getattr(order, "id", None) != context.ready_order.id
            and order.created_at < context.current_time_minutes
        )
        network_rider = super().select_rider_from_context_with_history(
            context,
            historical_orders,
        )
        nearest_rider = min(
            context.available_riders,
            key=lambda rider: (
                haversine_distance_km(
                    rider.position,
                    context.ready_order.store.position,
                ),
                rider.id,
            ),
            default=None,
        )
        benefit = None
        accepted = False
        zones: tuple[ZoneHorizonContribution, ...] = ()
        selected_rider = nearest_rider
        if nearest_rider is not None and network_rider is not None:
            horizon_benefit = calculate_horizon_network_benefit(
                context,
                historical_orders,
                nearest_rider.id,
                network_rider.id,
                forecast_horizon_minutes=self.forecast_horizon_minutes,
                history_window_minutes=self.history_window_minutes,
            )
            benefit = horizon_benefit.net_benefit_order_minutes
            zones = horizon_benefit.zones
            accepted = (
                network_rider.id != nearest_rider.id
                and benefit >= self.minimum_net_benefit_order_minutes
            )
            if accepted:
                selected_rider = network_rider

        self.horizon_decisions.append(
            HorizonSelectiveDecision(
                order_id=context.ready_order.id,
                time_minutes=context.current_time_minutes,
                nearest_rider_id=(
                    nearest_rider.id if nearest_rider is not None else None
                ),
                network_rider_id=(
                    network_rider.id if network_rider is not None else None
                ),
                selected_rider_id=(
                    selected_rider.id if selected_rider is not None else None
                ),
                threshold_order_minutes=(
                    self.minimum_net_benefit_order_minutes
                ),
                net_benefit_order_minutes=benefit,
                accepted_network_candidate=accepted,
                zone_contributions=zones,
            )
        )
        return selected_rider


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


def _candidate_key(
    candidate: dict[str, object],
) -> tuple[float, float, float, float, float, int, float, float]:
    scenarios = candidate["scenarios"]
    average_deltas = [
        scenarios[name]["difference_vs_baseline"][
            "average_delivery_time_minutes"
        ]
        for name in ("normal", "higher_load")
    ]
    p95_deltas = [
        scenarios[name]["difference_vs_baseline"][
            "p95_delivery_time_minutes"
        ]
        for name in ("normal", "higher_load")
    ]
    sla_deltas = [
        scenarios[name]["difference_vs_baseline"]["sla_achievement_rate"]
        for name in ("normal", "higher_load")
    ]
    distance_deltas = [
        scenarios[name]["difference_vs_baseline"][
            "average_delivery_distance_km"
        ]
        for name in ("normal", "higher_load")
    ]
    return (
        max(average_deltas),
        mean(average_deltas),
        max(p95_deltas),
        -min(sla_deltas),
        mean(distance_deltas),
        -candidate["accepted_decisions"],
        candidate["forecast_horizon_minutes"],
        candidate["minimum_net_benefit_order_minutes"],
    )


def run_horizon_selective_experiment(
    *,
    config: SimulationConfig | None = None,
    development_seeds: Sequence[int] = DEFAULT_DEVELOPMENT_SEEDS,
    holdout_seeds: Sequence[int] = DEFAULT_HOLDOUT_SEEDS,
    higher_load_arrival_rate_per_hour: float = 48.0,
    sla_minutes: float = 30.0,
    history_window_minutes: float = 60.0,
    forecast_horizons_minutes: Sequence[float] = DEFAULT_HORIZONS_MINUTES,
    minimum_net_benefit_thresholds: Sequence[float] = (
        DEFAULT_THRESHOLDS_ORDER_MINUTES
    ),
) -> dict[str, object]:
    base_config = SimulationConfig() if config is None else config
    development_seed_values = tuple(development_seeds)
    holdout_seed_values = tuple(holdout_seeds)
    if not development_seed_values or not holdout_seed_values:
        raise ValueError("Development and holdout seed sets must both be non-empty")
    all_seeds = development_seed_values + holdout_seed_values
    if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in all_seeds):
        raise ValueError("Seeds must be integers")
    if len(set(development_seed_values)) != len(development_seed_values):
        raise ValueError("Development seeds must be unique")
    if len(set(holdout_seed_values)) != len(holdout_seed_values):
        raise ValueError("Holdout seeds must be unique")
    if set(development_seed_values) & set(holdout_seed_values):
        raise ValueError("Development and holdout seeds must be disjoint")
    if (
        not math.isfinite(higher_load_arrival_rate_per_hour)
        or higher_load_arrival_rate_per_hour <= base_config.arrival_rate_per_hour
    ):
        raise ValueError("Higher-load rate must exceed normal arrival rate")
    if not math.isfinite(sla_minutes) or sla_minutes <= 0:
        raise ValueError("sla_minutes must be finite and greater than zero")
    if not math.isfinite(history_window_minutes) or history_window_minutes <= 0:
        raise ValueError("history_window_minutes must be finite and greater than zero")

    horizons = tuple(forecast_horizons_minutes)
    thresholds = tuple(minimum_net_benefit_thresholds)
    if not horizons or any(not math.isfinite(value) or value <= 0 for value in horizons):
        raise ValueError("Forecast horizons must be finite and greater than zero")
    if len(set(horizons)) != len(horizons):
        raise ValueError("Forecast horizons must be unique")
    if not thresholds or any(
        not math.isfinite(value) or value < 0 for value in thresholds
    ):
        raise ValueError("Thresholds must be finite and non-negative")
    if len(set(thresholds)) != len(thresholds):
        raise ValueError("Thresholds must be unique")

    scenarios = (
        ("normal", base_config.arrival_rate_per_hour),
        ("higher_load", higher_load_arrival_rate_per_hour),
    )
    candidate_parameters = tuple(itertools.product(horizons, thresholds))
    development_reference: dict[str, dict[str, dict[str, list]]] = {}
    development_candidates: dict[
        tuple[float, float],
        dict[str, dict[str, object]],
    ] = {
        parameters: {
            scenario_name: {
                "raw": [],
                "delivery_times": [],
                "accepted_decisions": 0,
                "decision_count": 0,
            }
            for scenario_name, _ in scenarios
        }
        for parameters in candidate_parameters
    }
    development_fingerprints_verified = True

    for scenario_name, arrival_rate in scenarios:
        development_reference[scenario_name] = {
            policy_name: {"raw": [], "delivery_times": []}
            for policy_name in ("baseline", "adaptive", "network_response")
        }
        for seed in development_seed_values:
            seed_config = SimulationConfig(
                duration_minutes=base_config.duration_minutes,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
                pickers_per_store=base_config.pickers_per_store,
                rider_speed_kmph=base_config.rider_speed_kmph,
            )
            factories = {
                "baseline": BaselineDispatcher,
                "adaptive": lambda: AdaptiveDispatcher(sla_minutes=sla_minutes),
                "network_response": NetworkResponseDispatcher,
            }
            for policy_name, factory in factories.items():
                _, raw, delivery_times, fingerprint = _run_policy(
                    seed_config,
                    factory(),
                    sla_minutes,
                )
                if policy_name == "baseline":
                    baseline_fingerprint = fingerprint
                elif fingerprint != baseline_fingerprint:
                    raise RuntimeError(
                        f"Policy scenarios differ for development seed {seed} "
                        f"in {scenario_name}"
                    )
                development_reference[scenario_name][policy_name]["raw"].append(raw)
                development_reference[scenario_name][policy_name][
                    "delivery_times"
                ].append(delivery_times)

            for parameters in candidate_parameters:
                horizon, threshold = parameters
                policy = HorizonSelectiveDispatcher(
                    forecast_horizon_minutes=horizon,
                    minimum_net_benefit_order_minutes=threshold,
                    history_window_minutes=history_window_minutes,
                    sla_minutes=sla_minutes,
                )
                _, raw, delivery_times, fingerprint = _run_policy(
                    seed_config,
                    policy,
                    sla_minutes,
                )
                if fingerprint != baseline_fingerprint:
                    raise RuntimeError(
                        f"Horizon-selective scenario differs from baseline for "
                        f"development seed {seed} in {scenario_name}"
                    )
                candidate = development_candidates[parameters][scenario_name]
                candidate["raw"].append(raw)
                candidate["delivery_times"].append(delivery_times)
                candidate["accepted_decisions"] += sum(
                    decision.accepted_network_candidate
                    for decision in policy.horizon_decisions
                )
                candidate["decision_count"] += len(policy.horizon_decisions)

    development_sensitivity: list[dict[str, object]] = []
    for horizon, threshold in candidate_parameters:
        candidate_record: dict[str, object] = {
            "forecast_horizon_minutes": horizon,
            "minimum_net_benefit_order_minutes": threshold,
            "accepted_decisions": 0,
            "decision_count": 0,
            "scenarios": {},
        }
        for scenario_name, _ in scenarios:
            baseline = _aggregate_metrics(
                development_reference[scenario_name]["baseline"]["raw"],
                development_reference[scenario_name]["baseline"]["delivery_times"],
            )
            candidate_data = development_candidates[(horizon, threshold)][scenario_name]
            selected = _aggregate_metrics(
                candidate_data["raw"],
                candidate_data["delivery_times"],
            )
            candidate_record["accepted_decisions"] += candidate_data[
                "accepted_decisions"
            ]
            candidate_record["decision_count"] += candidate_data["decision_count"]
            candidate_record["scenarios"][scenario_name] = {
                "metrics": selected,
                "difference_vs_baseline": _signed_differences(baseline, selected),
                "accepted_decisions": candidate_data["accepted_decisions"],
                "decision_count": candidate_data["decision_count"],
                "acceptance_rate": (
                    candidate_data["accepted_decisions"]
                    / candidate_data["decision_count"]
                    if candidate_data["decision_count"]
                    else 0.0
                ),
            }
        development_sensitivity.append(candidate_record)

    selected_development_config = min(
        development_sensitivity,
        key=_candidate_key,
    )
    selected_horizon = selected_development_config["forecast_horizon_minutes"]
    selected_threshold = selected_development_config[
        "minimum_net_benefit_order_minutes"
    ]

    holdout_report: dict[str, dict[str, object]] = {}
    holdout_fingerprints_verified = True
    policy_names = (
        "baseline",
        "adaptive",
        "network_response",
        "horizon_selective",
    )
    for scenario_name, arrival_rate in scenarios:
        per_seed: list[dict[str, object]] = []
        raw_by_policy = {name: [] for name in policy_names}
        times_by_policy = {name: [] for name in policy_names}
        paired_by_policy = {
            "adaptive_minus_baseline": [],
            "network_response_minus_baseline": [],
            "horizon_selective_minus_baseline": [],
            "horizon_selective_minus_adaptive": [],
            "horizon_selective_minus_network_response": [],
        }
        for seed in holdout_seed_values:
            seed_config = SimulationConfig(
                duration_minutes=base_config.duration_minutes,
                seed=seed,
                arrival_rate_per_hour=arrival_rate,
                pickers_per_store=base_config.pickers_per_store,
                rider_speed_kmph=base_config.rider_speed_kmph,
            )
            factories = {
                "baseline": BaselineDispatcher,
                "adaptive": lambda: AdaptiveDispatcher(sla_minutes=sla_minutes),
                "network_response": NetworkResponseDispatcher,
                "horizon_selective": lambda: HorizonSelectiveDispatcher(
                    forecast_horizon_minutes=selected_horizon,
                    minimum_net_benefit_order_minutes=selected_threshold,
                    history_window_minutes=history_window_minutes,
                    sla_minutes=sla_minutes,
                ),
            }
            runs: dict[str, tuple[dict, dict, tuple[float, ...], str]] = {}
            for policy_name, factory in factories.items():
                runs[policy_name] = _run_policy(
                    seed_config,
                    factory(),
                    sla_minutes,
                )
            fingerprints = {run[3] for run in runs.values()}
            if len(fingerprints) != 1:
                holdout_fingerprints_verified = False
                raise RuntimeError(
                    f"Policy scenarios differ for holdout seed {seed} "
                    f"in {scenario_name}"
                )
            metrics_by_policy = {name: runs[name][0] for name in policy_names}
            for name in policy_names:
                raw_by_policy[name].append(runs[name][1])
                times_by_policy[name].append(runs[name][2])
            paired = {
                "adaptive_minus_baseline": _signed_differences(
                    metrics_by_policy["baseline"],
                    metrics_by_policy["adaptive"],
                ),
                "network_response_minus_baseline": _signed_differences(
                    metrics_by_policy["baseline"],
                    metrics_by_policy["network_response"],
                ),
                "horizon_selective_minus_baseline": _signed_differences(
                    metrics_by_policy["baseline"],
                    metrics_by_policy["horizon_selective"],
                ),
                "horizon_selective_minus_adaptive": _signed_differences(
                    metrics_by_policy["adaptive"],
                    metrics_by_policy["horizon_selective"],
                ),
                "horizon_selective_minus_network_response": _signed_differences(
                    metrics_by_policy["network_response"],
                    metrics_by_policy["horizon_selective"],
                ),
            }
            for pair_name, differences in paired.items():
                paired_by_policy[pair_name].append(differences)
            per_seed.append(
                {
                    "seed": seed,
                    "scenario_fingerprint": next(iter(fingerprints)),
                    "metrics_by_policy": metrics_by_policy,
                    "paired_differences": paired,
                }
            )
        aggregates = {
            name: _aggregate_metrics(raw_by_policy[name], times_by_policy[name])
            for name in policy_names
        }
        holdout_report[scenario_name] = {
            "arrival_rate_per_hour": arrival_rate,
            "per_seed": per_seed,
            "aggregate": {
                "metrics_by_policy": aggregates,
                "paired_differences": {
                    "adaptive_minus_baseline": _signed_differences(
                        aggregates["baseline"],
                        aggregates["adaptive"],
                    ),
                    "network_response_minus_baseline": _signed_differences(
                        aggregates["baseline"],
                        aggregates["network_response"],
                    ),
                    "horizon_selective_minus_baseline": _signed_differences(
                        aggregates["baseline"],
                        aggregates["horizon_selective"],
                    ),
                    "horizon_selective_minus_adaptive": _signed_differences(
                        aggregates["adaptive"],
                        aggregates["horizon_selective"],
                    ),
                    "horizon_selective_minus_network_response": _signed_differences(
                        aggregates["network_response"],
                        aggregates["horizon_selective"],
                    ),
                },
                "paired_difference_summary": {
                    pair_name: _difference_summary(differences)
                    for pair_name, differences in paired_by_policy.items()
                },
            },
        }

    return {
        "configuration": {
            "duration_minutes": base_config.duration_minutes,
            "normal_arrival_rate_per_hour": base_config.arrival_rate_per_hour,
            "higher_load_arrival_rate_per_hour": higher_load_arrival_rate_per_hour,
            "sla_minutes": sla_minutes,
            "history_window_minutes": history_window_minutes,
            "development_seeds": list(development_seed_values),
            "holdout_seeds": list(holdout_seed_values),
            "forecast_horizons_minutes": list(horizons),
            "minimum_net_benefit_thresholds_order_minutes": list(thresholds),
        },
        "formula": (
            "B_H = sum_z(expected_future_orders_z * "
            "(response_nearest_z - response_network_z)); "
            "net_benefit = B_H - extra_pickup_time. Select the network rider "
            "only when net_benefit >= configured threshold; otherwise use nearest."
        ),
        "demand_estimation": (
            "Observed arrivals strictly before dispatch time, excluding the current "
            "order, are counted by the existing nearest-store zone mapping. "
            "Expected future orders are count_in_history_window * "
            "forecast_horizon / history_window. Future order locations are never read."
        ),
        "development_selection_rule": (
            "Among tested horizon/threshold pairs, lexicographically minimize the "
            "worst-scenario average-delivery-time delta versus baseline, then the "
            "mean delta across scenarios, worst-scenario P95 delta, negative of "
            "the worst-scenario SLA delta, mean distance delta, and finally prefer "
            "more accepted decisions, shorter horizon, then lower threshold. "
            "Selection uses development results only."
        ),
        "scenario_fairness": {
            "development_fingerprints_match_all_policies": (
                development_fingerprints_verified
            ),
            "holdout_fingerprints_match_all_policies": (
                holdout_fingerprints_verified
            ),
            "holdout_run_count_per_policy_scenario_seed": 1,
        },
        "development": {
            "reference_metrics_by_scenario": {
                scenario_name: {
                    policy_name: _aggregate_metrics(
                        development_reference[scenario_name][policy_name]["raw"],
                        development_reference[scenario_name][policy_name][
                            "delivery_times"
                        ],
                    )
                    for policy_name in ("baseline", "adaptive", "network_response")
                }
                for scenario_name, _ in scenarios
            },
            "sensitivity": development_sensitivity,
            "selected_configuration": {
                "forecast_horizon_minutes": selected_horizon,
                "minimum_net_benefit_order_minutes": selected_threshold,
                "accepted_decisions": selected_development_config[
                    "accepted_decisions"
                ],
                "decision_count": selected_development_config["decision_count"],
                "scenarios": selected_development_config["scenarios"],
            },
        },
        "holdout": holdout_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate horizon-based selective dispatch without changing production policies."
    )
    parser.add_argument("--duration-minutes", type=float, default=240.0)
    parser.add_argument("--normal-arrival-rate-per-hour", type=float, default=24.0)
    parser.add_argument("--higher-load-arrival-rate-per-hour", type=float, default=48.0)
    parser.add_argument("--sla-minutes", type=float, default=30.0)
    parser.add_argument("--history-window-minutes", type=float, default=60.0)
    parser.add_argument(
        "--development-seeds",
        default=",".join(str(seed) for seed in DEFAULT_DEVELOPMENT_SEEDS),
    )
    parser.add_argument(
        "--holdout-seeds",
        default=",".join(str(seed) for seed in DEFAULT_HOLDOUT_SEEDS),
    )
    parser.add_argument(
        "--horizons-minutes",
        default=",".join(str(value) for value in DEFAULT_HORIZONS_MINUTES),
    )
    parser.add_argument(
        "--thresholds-order-minutes",
        default=",".join(
            str(value) for value in DEFAULT_THRESHOLDS_ORDER_MINUTES
        ),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    try:
        development_seeds = tuple(
            int(value.strip())
            for value in args.development_seeds.split(",")
            if value.strip()
        )
        holdout_seeds = tuple(
            int(value.strip())
            for value in args.holdout_seeds.split(",")
            if value.strip()
        )
        horizons = tuple(
            float(value.strip())
            for value in args.horizons_minutes.split(",")
            if value.strip()
        )
        thresholds = tuple(
            float(value.strip())
            for value in args.thresholds_order_minutes.split(",")
            if value.strip()
        )
    except ValueError as error:
        parser.error(f"Invalid list value: {error}")

    report = run_horizon_selective_experiment(
        config=SimulationConfig(
            duration_minutes=args.duration_minutes,
            arrival_rate_per_hour=args.normal_arrival_rate_per_hour,
        ),
        development_seeds=development_seeds,
        holdout_seeds=holdout_seeds,
        higher_load_arrival_rate_per_hour=args.higher_load_arrival_rate_per_hour,
        sla_minutes=args.sla_minutes,
        history_window_minutes=args.history_window_minutes,
        forecast_horizons_minutes=horizons,
        minimum_net_benefit_thresholds=thresholds,
    )
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.output is None:
        print(output)
    else:
        args.output.write_text(f"{output}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
