from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, Sequence

from app.optimization.baseline import haversine_distance_km
from app.optimization.demand_forecasting import HexZoneForecast
from app.optimization.dispatch_context import Position


@dataclass(frozen=True)
class RepositioningConfig:
    enabled: bool = False
    check_interval_minutes: float = 5.0
    short_window_minutes: float = 15.0
    baseline_window_minutes: float = 60.0
    min_observations: int = 3
    smoothing: float = 1.0
    supply_radius_km: float = 1.0
    min_eta_improvement_minutes: float = 2.0
    max_in_flight_per_store: int = 2
    cooldown_minutes: float = 15.0
    min_surge_ratio: float = 0.0
    min_deficit: float = 0.0
    max_moves_per_interval: int | None = None
    cost_aware: bool = False
    repositioning_cost_weight: float = 0.0
    min_net_benefit_minutes: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a boolean")
        if not isinstance(self.cost_aware, bool):
            raise ValueError("cost_aware must be a boolean")
        for name in (
            "check_interval_minutes",
            "short_window_minutes",
            "baseline_window_minutes",
            "smoothing",
            "supply_radius_km",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and greater than zero")
        for name in (
            "min_eta_improvement_minutes",
            "cooldown_minutes",
            "min_surge_ratio",
            "min_deficit",
            "repositioning_cost_weight",
            "min_net_benefit_minutes",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if (
            not isinstance(self.min_observations, int)
            or isinstance(self.min_observations, bool)
            or self.min_observations < 0
        ):
            raise ValueError("min_observations must be a non-negative integer")
        if (
            not isinstance(self.max_in_flight_per_store, int)
            or isinstance(self.max_in_flight_per_store, bool)
            or self.max_in_flight_per_store < 1
        ):
            raise ValueError("max_in_flight_per_store must be a positive integer")
        if self.max_moves_per_interval is not None and (
            not isinstance(self.max_moves_per_interval, int)
            or isinstance(self.max_moves_per_interval, bool)
            or self.max_moves_per_interval < 1
        ):
            raise ValueError("max_moves_per_interval must be a positive integer or None")


CALIBRATED_REPOSITIONING_STRATEGIES: dict[str, RepositioningConfig] = {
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
    "predictive_h3": RepositioningConfig(
        enabled=True,
        check_interval_minutes=5.0,
        short_window_minutes=15.0,
        baseline_window_minutes=60.0,
        min_observations=3,
        supply_radius_km=1.2,
        min_eta_improvement_minutes=2.0,
        max_in_flight_per_store=2,
        cooldown_minutes=15.0,
        min_surge_ratio=1.05,
        min_deficit=0.5,
        max_moves_per_interval=2,
        cost_aware=True,
        repositioning_cost_weight=0.6,
        min_net_benefit_minutes=0.75,
    ),
}


def build_calibrated_repositioning_config(strategy: str) -> RepositioningConfig:
    if strategy not in CALIBRATED_REPOSITIONING_STRATEGIES:
        raise ValueError(f"Unsupported repositioning strategy: {strategy}")
    return CALIBRATED_REPOSITIONING_STRATEGIES[strategy]


class RepositioningStore(Protocol):
    id: str
    position: Position
    inventory: dict[str, int]


class RepositioningOrder(Protocol):
    store_id: str | None
    created_at: float
    status: object


@dataclass(frozen=True)
class StoreNeedAssessment:
    store_id: str
    short_window_orders: int
    baseline_window_orders: int
    short_rate_per_hour: float
    baseline_rate_per_hour: float
    surge_ratio: float
    pending_orders: int
    usable_sku_fraction: float
    demand_score: float
    current_supply: int
    in_flight_repositioning: int
    target_riders: float
    deficit: float


def score_store_repositioning_needs(
    *,
    current_time_minutes: float,
    stores: Sequence[RepositioningStore],
    orders: Sequence[RepositioningOrder],
    store_positions: dict[str, Position],
    available_idle_positions: Sequence[Position],
    in_flight_by_store: dict[str, int],
    to_pickup_by_store: dict[str, int],
    config: RepositioningConfig,
) -> tuple[StoreNeedAssessment, ...]:
    del store_positions
    if not stores:
        return ()

    short_start = max(0.0, current_time_minutes - config.short_window_minutes)
    baseline_start = max(0.0, current_time_minutes - config.baseline_window_minutes)
    short_span_hours = min(current_time_minutes, config.short_window_minutes) / 60.0
    baseline_span_hours = (
        min(current_time_minutes, config.baseline_window_minutes) / 60.0
    )

    short_counts = {store.id: 0 for store in stores}
    baseline_counts = {store.id: 0 for store in stores}
    pending_counts = {store.id: 0 for store in stores}
    total_baseline_orders = 0

    for order in orders:
        if order.created_at > current_time_minutes or order.store_id is None:
            continue
        if order.store_id not in short_counts:
            continue
        if order.created_at >= baseline_start:
            baseline_counts[order.store_id] += 1
            total_baseline_orders += 1
        if order.created_at >= short_start:
            short_counts[order.store_id] += 1
        status_val = getattr(order.status, "value", str(order.status))
        if status_val in {"queued", "picking", "ready"}:
            pending_counts[order.store_id] += 1

    if total_baseline_orders < config.min_observations:
        return ()

    raw_scores: dict[str, float] = {}
    usable_fractions: dict[str, float] = {}
    short_rates: dict[str, float] = {}
    baseline_rates: dict[str, float] = {}

    for store in stores:
        inv_values = list(store.inventory.values())
        usable_fraction = (
            sum(1 for qty in inv_values if qty > 0) / len(inv_values)
            if inv_values
            else 0.0
        )
        usable_fractions[store.id] = usable_fraction
        short_rate = (
            short_counts[store.id] / short_span_hours
            if short_span_hours > 0
            else 0.0
        )
        baseline_rate = (
            baseline_counts[store.id] / baseline_span_hours
            if baseline_span_hours > 0
            else 0.0
        )
        short_rates[store.id] = short_rate
        baseline_rates[store.id] = baseline_rate

        if usable_fraction <= 0:
            raw_scores[store.id] = 0.0
        else:
            surge_excess = max(0.0, short_rate - baseline_rate)
            raw_scores[store.id] = usable_fraction * (
                short_rate
                + config.smoothing
                + 0.5 * surge_excess
                + 2.0 * pending_counts[store.id]
            )

    total_score = sum(raw_scores.values())
    total_supply_pool = (
        len(available_idle_positions)
        + sum(in_flight_by_store.values())
        + sum(to_pickup_by_store.values())
    )

    assessments: list[StoreNeedAssessment] = []
    for store in sorted(stores, key=lambda item: item.id):
        nearby_idle = sum(
            1
            for pos in available_idle_positions
            if haversine_distance_km(pos, store.position) <= config.supply_radius_km
        )
        in_flight = in_flight_by_store.get(store.id, 0)
        to_pickup = to_pickup_by_store.get(store.id, 0)
        current_supply = nearby_idle + in_flight + to_pickup
        target = (
            total_supply_pool * (raw_scores[store.id] / total_score)
            if total_score > 0
            else 0.0
        )
        surge_ratio = (
            short_rates[store.id] / baseline_rates[store.id]
            if baseline_rates[store.id] > 0
            else (1.0 if short_rates[store.id] == 0 else 2.0)
        )
        assessments.append(
            StoreNeedAssessment(
                store_id=store.id,
                short_window_orders=short_counts[store.id],
                baseline_window_orders=baseline_counts[store.id],
                short_rate_per_hour=short_rates[store.id],
                baseline_rate_per_hour=baseline_rates[store.id],
                surge_ratio=surge_ratio,
                pending_orders=pending_counts[store.id],
                usable_sku_fraction=usable_fractions[store.id],
                demand_score=raw_scores[store.id],
                current_supply=current_supply,
                in_flight_repositioning=in_flight,
                target_riders=target,
                deficit=target - current_supply,
            )
        )
    return tuple(assessments)


def score_predictive_h3_repositioning_needs(
    *,
    current_time_minutes: float,
    stores: Sequence[RepositioningStore],
    orders: Sequence[RepositioningOrder],
    hex_forecasts: Sequence[HexZoneForecast],
    available_idle_positions: Sequence[Position],
    in_flight_by_store: dict[str, int],
    to_pickup_by_store: dict[str, int],
    config: RepositioningConfig,
) -> tuple[StoreNeedAssessment, ...]:
    """Combine LightGBM H3 zone pressure forecasts with store stock & supply constraints."""
    base_assessments = score_store_repositioning_needs(
        current_time_minutes=current_time_minutes,
        stores=stores,
        orders=orders,
        store_positions={s.id: s.position for s in stores},
        available_idle_positions=available_idle_positions,
        in_flight_by_store=in_flight_by_store,
        to_pickup_by_store=to_pickup_by_store,
        config=config,
    )
    if not base_assessments or not hex_forecasts:
        return base_assessments

    forecast_demand_by_store: dict[str, float] = {s.id: 0.0 for s in stores}
    positive_pressure_by_store: dict[str, float] = {s.id: 0.0 for s in stores}
    for cell in hex_forecasts:
        if cell.nearest_store_id in forecast_demand_by_store:
            forecast_demand_by_store[cell.nearest_store_id] += cell.expected_demand
            positive_pressure_by_store[cell.nearest_store_id] += max(
                0.0, cell.zone_pressure
            )

    stores_by_id = {s.id: s for s in stores}
    total_supply_pool = (
        len(available_idle_positions)
        + sum(in_flight_by_store.values())
        + sum(to_pickup_by_store.values())
    )

    predictive_scores: dict[str, float] = {}
    for item in base_assessments:
        store = stores_by_id[item.store_id]
        if item.usable_sku_fraction <= 0:
            predictive_scores[item.store_id] = 0.0
            continue
        ml_demand = forecast_demand_by_store.get(item.store_id, 0.0)
        pressure = positive_pressure_by_store.get(item.store_id, 0.0)
        predictive_scores[store.id] = item.usable_sku_fraction * (
            0.5 * item.demand_score + 0.65 * ml_demand + 0.45 * pressure + config.smoothing
        )

    total_pred = sum(predictive_scores.values())
    updated: list[StoreNeedAssessment] = []
    for item in base_assessments:
        target = (
            total_supply_pool * (predictive_scores[item.store_id] / total_pred)
            if total_pred > 0
            else item.target_riders
        )
        pressure = positive_pressure_by_store.get(item.store_id, 0.0)
        surge_ratio = max(
            item.surge_ratio,
            1.15 if pressure >= 1.5 and item.usable_sku_fraction > 0 else item.surge_ratio,
        )
        updated.append(
            StoreNeedAssessment(
                store_id=item.store_id,
                short_window_orders=item.short_window_orders,
                baseline_window_orders=item.baseline_window_orders,
                short_rate_per_hour=item.short_rate_per_hour,
                baseline_rate_per_hour=item.baseline_rate_per_hour,
                surge_ratio=surge_ratio,
                pending_orders=item.pending_orders,
                usable_sku_fraction=item.usable_sku_fraction,
                demand_score=predictive_scores[item.store_id],
                current_supply=item.current_supply,
                in_flight_repositioning=item.in_flight_repositioning,
                target_riders=target,
                deficit=target - item.current_supply,
            )
        )
    return tuple(updated)
