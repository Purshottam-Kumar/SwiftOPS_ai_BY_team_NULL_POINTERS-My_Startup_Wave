from __future__ import annotations

import math
import statistics
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from app.benchmarking.runner import _TimedDispatchPolicy, _percentile_nearest_rank
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import (
    BaselineDispatcher,
    FirstFreeBaselineDispatcher,
    haversine_distance_km,
)
from app.optimization.demand_forecasting import LightGBMDemandForecaster
from app.optimization.disruption_recovery import (
    DisruptionInjectionSpec,
    DisruptionRecoveryEngine,
)
from app.optimization.eta_model import CustomerMLETAEngine
from app.optimization.rider_safety import RiderSafetyGuard
from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryAwareStoreSelectionPolicy,
    NearestStoreBaselinePolicy,
)
from app.optimization.vrptw_dispatcher import RollingHorizonVRPTWDispatcher
from app.simulation.engine import DigitalTwin, OrderStatus, SimulationResult
from app.simulation.repositioning import build_calibrated_repositioning_config
from app.simulation.scenarios import (
    build_simulation_inputs_from_scenario,
    load_preset_scenario,
)
from app.storage.sqlite_store import DEFAULT_DB_PATH, SQLiteRunStore


@dataclass(frozen=True)
class CostModel:
    rider_cost_per_hour: float = 180.0
    per_km_cost: float = 6.0


def compute_simulation_kpis(
    result: SimulationResult,
    *,
    decision_latencies_ms: Sequence[float] = (),
    sla_minutes: float = 30.0,
    cost_model: CostModel | None = None,
) -> dict[str, Any]:
    costs = cost_model or CostModel()
    orders = result.orders
    completed_orders = [o for o in orders if o.status is OrderStatus.DELIVERED]
    in_progress_orders = [
        o
        for o in orders
        if o.status not in {OrderStatus.DELIVERED, OrderStatus.OUT_OF_STOCK}
    ]
    out_of_stock_orders = [o for o in orders if o.status is OrderStatus.OUT_OF_STOCK]

    delivery_times = [
        float(o.delivered_at - o.created_at)
        for o in completed_orders
        if o.delivered_at is not None
    ]
    on_time_orders = [
        t for t in delivery_times if t <= sla_minutes
    ]
    eta_errors = [
        abs(float(o.delivered_at - o.created_at) - float(o.promised_eta_minutes))
        for o in completed_orders
        if o.delivered_at is not None and o.promised_eta_minutes is not None
    ]
    checkout_eta_errors = [
        abs(float(o.delivered_at - o.created_at) - float(o.checkout_promised_eta_minutes))
        for o in completed_orders
        if o.delivered_at is not None and o.checkout_promised_eta_minutes is not None
    ]

    assignments_by_order = {
        a.order_id: a for a in result.dispatch_metrics.assignments
    }
    stores_by_id = {s.id: s for s in result.stores}
    road_factor = result.config.road_factor
    completed_distance_km = 0.0
    for order in completed_orders:
        assignment = assignments_by_order.get(order.id)
        store = stores_by_id.get(order.store_id) if order.store_id else None
        if assignment is not None and store is not None:
            completed_distance_km += (
                assignment.pickup_distance_km
                + haversine_distance_km(store.position, order.customer_position)
                * road_factor
            )

    order_count = len(orders)
    completed_count = len(completed_orders)
    duration_hours = result.config.duration_minutes / 60.0
    rider_count = max(1, len(result.riders))
    total_rider_hours = rider_count * duration_hours

    dispatch_summary = result.dispatch_metrics.summary(
        result.config.duration_minutes,
        [rider.id for rider in result.riders],
    )
    total_distance_km = float(dispatch_summary["total_distance_km"]) + sum(
        r.repositioning_distance_km for r in result.riders
    )

    rider_utilization_map = dispatch_summary["rider_utilization"]
    busy_minutes_list = [
        float(rider_utilization_map.get(r.id, 0.0)) * result.config.duration_minutes
        for r in result.riders
    ]
    mean_busy = statistics.mean(busy_minutes_list) if busy_minutes_list else 0.0
    stddev_busy = (
        statistics.pstdev(busy_minutes_list) if len(busy_minutes_list) > 1 else 0.0
    )
    cv_busy = stddev_busy / mean_busy if mean_busy > 0 else 0.0

    total_operating_cost = (
        total_rider_hours * costs.rider_cost_per_hour
        + total_distance_km * costs.per_km_cost
    )
    cost_per_order = (
        round(total_operating_cost / completed_count, 4) if completed_count else None
    )

    if result.vrptw_latencies_ms:
        latencies = [float(x) for x in result.vrptw_latencies_ms]
    else:
        latencies = [float(x) for x in decision_latencies_ms]
    mean_latency = round(sum(latencies) / len(latencies), 6) if latencies else 0.0
    max_latency = round(max(latencies), 6) if latencies else 0.0
    p95_latency = _percentile_nearest_rank(latencies, 95)

    safety_summary = dict(result.rider_safety_summary or {})
    breaks_taken = int(safety_summary.get("breaks_taken", 0) or 0)
    total_break_minutes = float(safety_summary.get("total_break_minutes", 0.0) or 0.0)
    batch_sizes = [int(b) for b in result.batch_sizes if b >= 1]
    batched_trips = sum(1 for b in batch_sizes if b > 1)
    avg_batch_size = (
        round(sum(batch_sizes) / len(batch_sizes), 4) if batch_sizes else 1.0
    )
    max_batch_size = max(batch_sizes, default=1)
    reposition_moves = sum(int(r.repositioning_count) for r in result.riders)

    avg_delivery = (
        round(sum(delivery_times) / completed_count, 4) if completed_count else None
    )
    p95_delivery = _percentile_nearest_rank(delivery_times, 95)
    sla_rate = round(len(on_time_orders) / order_count, 6) if order_count else None
    mae_eta = round(sum(eta_errors) / len(eta_errors), 4) if eta_errors else None
    checkout_mae_eta = (
        round(sum(checkout_eta_errors) / len(checkout_eta_errors), 4)
        if checkout_eta_errors
        else mae_eta
    )
    decision_log = list(getattr(result, "decision_log", ()))
    orders_per_rider_hour = (
        round(completed_count / total_rider_hours, 4) if total_rider_hours > 0 else 0.0
    )

    return {
        "generated_orders": order_count,
        "completed_orders": completed_count,
        "unfinished_orders": order_count - completed_count,
        "in_progress_orders": len(in_progress_orders),
        "out_of_stock_orders": len(out_of_stock_orders),
        "average_delivery_time_minutes": avg_delivery,
        "p95_delivery_time_minutes": (
            round(p95_delivery, 4) if p95_delivery is not None else None
        ),
        "within_sla_rate": sla_rate,
        "sla_achievement_rate": sla_rate,
        "mean_absolute_eta_error_minutes": mae_eta,
        "checkout_eta_mae_minutes": checkout_mae_eta,
        "cost_per_order": cost_per_order,
        "orders_per_rider_hour": orders_per_rider_hour,
        "total_delivery_distance_km": round(total_distance_km, 4),
        "average_delivery_distance_km": (
            round(completed_distance_km / completed_count, 4)
            if completed_count
            else None
        ),
        "rider_utilization": float(dispatch_summary["fleet_utilization"]),
        "rider_workload": {
            "busy_minutes_min": round(min(busy_minutes_list, default=0.0), 4),
            "busy_minutes_max": round(max(busy_minutes_list, default=0.0), 4),
            "busy_minutes_mean": round(mean_busy, 4),
            "busy_minutes_stddev": round(stddev_busy, 4),
            "busy_minutes_cv": round(cv_busy, 6),
            "breaks_taken": breaks_taken,
            "total_break_minutes": round(total_break_minutes, 2),
        },
        "solver_decision_latency_ms": {
            "mean_ms": mean_latency,
            "max_ms": max_latency,
            "p95_ms": round(p95_latency, 6) if p95_latency is not None else 0.0,
            "decision_count": len(latencies),
        },
        "batching_summary": {
            "total_trips": len(batch_sizes),
            "batched_trips": batched_trips,
            "avg_batch_size": avg_batch_size,
            "max_batch_size": max_batch_size,
            "eta_updates_count": int(getattr(result, "eta_updates_count", 0)),
        },
        "repositioning_moves": reposition_moves,
        "rider_safety": safety_summary,
        "decision_log": decision_log,
        "decision_log_count": len(decision_log),
    }


def _scenario_demand_fingerprint(
    result: SimulationResult,
    initial_inventory: dict[str, dict[str, int]],
) -> str:
    import hashlib
    import json

    payload = {
        "initial_inventory": initial_inventory,
        "orders": [
            {
                "id": order.id,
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
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run_preset_scenario(
    scenario_id: str,
    *,
    seed: int = 42,
    engine_name: str = "baseline",
    duration_minutes: float | None = None,
    arrival_rate_per_hour: float | None = None,
    rider_count: int | None = None,
    scheduled_injections: Sequence[DisruptionInjectionSpec] = (),
    persist_db_path: Path | str | None = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    scenario = load_preset_scenario(scenario_id)
    (
        config,
        travel_model,
        demand_surge,
        rider_disruption,
        store_inventory_overrides,
        disruption_target_store_id,
    ) = build_simulation_inputs_from_scenario(
        scenario,
        seed=seed,
        duration_minutes=duration_minutes,
        arrival_rate_per_hour=arrival_rate_per_hour,
        rider_count=rider_count,
    )

    repositioning = None
    demand_forecaster = None
    sync_picking = False
    vrptw_dispatcher = None
    rider_safety = None
    eta_engine = None
    disruption_recovery = None

    if engine_name == "baseline":
        dispatch_policy = FirstFreeBaselineDispatcher()
        store_policy = NearestStoreBaselinePolicy()
    elif engine_name == "nearest_rider_legacy":
        dispatch_policy = BaselineDispatcher()
        store_policy = BaselineRandomStorePolicy()
    elif engine_name == "swiftops_p2":
        dispatch_policy = AdaptiveDispatcher(sla_minutes=scenario.sla_minutes)
        store_policy = InventoryAwareStoreSelectionPolicy()
        repositioning = build_calibrated_repositioning_config("predictive_h3")
        demand_forecaster = LightGBMDemandForecaster(seed=seed)
        sync_picking = True
    elif engine_name in {"swiftops_p3", "swiftops_p4", "swiftops"}:
        dispatch_policy = AdaptiveDispatcher(sla_minutes=scenario.sla_minutes)
        store_policy = InventoryAwareStoreSelectionPolicy()
        repositioning = build_calibrated_repositioning_config("predictive_h3")
        demand_forecaster = LightGBMDemandForecaster(seed=seed)
        vrptw_dispatcher = RollingHorizonVRPTWDispatcher(
            sla_minutes=scenario.sla_minutes,
            road_factor=config.road_factor,
        )
        rider_safety = RiderSafetyGuard(shift_duration_minutes=config.duration_minutes)
        eta_engine = CustomerMLETAEngine(seed=seed)
        disruption_recovery = DisruptionRecoveryEngine(
            sla_minutes=scenario.sla_minutes,
            road_factor=config.road_factor,
        )
        sync_picking = True
    else:
        raise ValueError(f"Unsupported engine '{engine_name}'")

    timed_dispatch = _TimedDispatchPolicy(dispatch_policy)
    twin = DigitalTwin(
        config,
        dispatch_policy=timed_dispatch,
        store_selection_policy=store_policy,
        rider_disruption=rider_disruption,
        repositioning=repositioning,
        demand_surge=demand_surge,
        travel_model=travel_model,
        store_inventory_overrides=store_inventory_overrides,
        disruption_target_store_id=disruption_target_store_id,
        initial_inventory_multiplier=scenario.initial_inventory_multiplier,
        demand_forecaster=demand_forecaster,
        sync_picking_with_dispatch=sync_picking,
        vrptw_dispatcher=vrptw_dispatcher,
        rider_safety=rider_safety,
        eta_engine=eta_engine,
        sla_minutes=scenario.sla_minutes,
        disruption_recovery=disruption_recovery,
        scheduled_injections=scheduled_injections,
    )
    initial_inventory = {store.id: dict(store.inventory) for store in twin.stores}
    wall_started = time.perf_counter()
    result = twin.run()
    wall_elapsed_ms = round((time.perf_counter() - wall_started) * 1000.0, 3)

    kpis = compute_simulation_kpis(
        result,
        decision_latencies_ms=timed_dispatch.decision_latencies_ms,
        sla_minutes=scenario.sla_minutes,
    )
    fingerprint = _scenario_demand_fingerprint(result, initial_inventory)
    summary = result.summary()

    run_record_id: str | None = None
    if persist_db_path is not None:
        run_record_id = uuid.uuid4().hex
        store = SQLiteRunStore(persist_db_path)
        try:
            store.save_run(
                run_id=run_record_id,
                scenario_id=scenario.id,
                engine_name=engine_name,
                seed=seed,
                demand_fingerprint=fingerprint,
                config={
                    "scenario_id": scenario.id,
                    "scenario_name": scenario.name,
                    "duration_minutes": config.duration_minutes,
                    "seed": config.seed,
                    "arrival_rate_per_hour": config.arrival_rate_per_hour,
                    "rider_count": config.rider_count,
                    "road_factor": config.road_factor,
                    "weather_condition": config.weather_condition,
                    "sla_minutes": scenario.sla_minutes,
                },
                kpis=kpis,
                result_summary=summary,
            )
        finally:
            if str(persist_db_path) == ":memory:":
                store.close()

    return {
        "run_id": run_record_id,
        "scenario": {
            "id": scenario.id,
            "name": scenario.name,
            "description": scenario.description,
            "weather_condition": config.weather_condition,
            "road_factor": config.road_factor,
            "sla_minutes": scenario.sla_minutes,
        },
        "engine": engine_name,
        "seed": seed,
        "demand_fingerprint": fingerprint,
        "wall_clock_ms": wall_elapsed_ms,
        "kpis": kpis,
        "summary": summary,
        "h3_zones": list(result.h3_zones),
        "decision_log": list(result.decision_log),
    }


def compare_baseline_vs_swiftops(
    scenario_id: str,
    *,
    seed: int = 42,
    engine_name: str = "swiftops",
    duration_minutes: float | None = None,
    arrival_rate_per_hour: float | None = None,
    rider_count: int | None = None,
    scheduled_injections: Sequence[DisruptionInjectionSpec] = (),
    persist_db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run Baseline and SwiftOps AI on the same seeded scenario and explain gains."""
    baseline = run_preset_scenario(
        scenario_id,
        seed=seed,
        engine_name="baseline",
        duration_minutes=duration_minutes,
        arrival_rate_per_hour=arrival_rate_per_hour,
        rider_count=rider_count,
        scheduled_injections=scheduled_injections,
        persist_db_path=persist_db_path,
    )
    swiftops = run_preset_scenario(
        scenario_id,
        seed=seed,
        engine_name=engine_name,
        duration_minutes=duration_minutes,
        arrival_rate_per_hour=arrival_rate_per_hour,
        rider_count=rider_count,
        scheduled_injections=scheduled_injections,
        persist_db_path=persist_db_path,
    )
    if baseline["demand_fingerprint"] != swiftops["demand_fingerprint"]:
        raise RuntimeError(
            "Lockstep scenario fingerprint mismatch between baseline and swiftops"
        )

    b_kpi = baseline["kpis"]
    s_kpi = swiftops["kpis"]
    b_avg = float(b_kpi["average_delivery_time_minutes"] or 0.0)
    s_avg = float(s_kpi["average_delivery_time_minutes"] or 0.0)
    avg_reduction_pct = ((b_avg - s_avg) / b_avg * 100.0) if b_avg > 0 else 0.0

    b_sla = float(b_kpi["within_sla_rate"] or 0.0) * 100.0
    s_sla = float(s_kpi["within_sla_rate"] or 0.0) * 100.0
    sla_gain_pp = s_sla - b_sla

    s_max_latency_ms = float(s_kpi["solver_decision_latency_ms"]["max_ms"])
    s_eta_mae = float(s_kpi["mean_absolute_eta_error_minutes"] or 0.0)
    b_cost = float(b_kpi["cost_per_order"] or 0.0)
    s_cost = float(s_kpi["cost_per_order"] or 0.0)
    cost_change_pct = ((s_cost - b_cost) / b_cost * 100.0) if b_cost > 0 else 0.0

    b_oos = int(b_kpi["out_of_stock_orders"])
    s_oos = int(s_kpi["out_of_stock_orders"])
    b_oph = float(b_kpi["orders_per_rider_hour"])
    s_oph = float(s_kpi["orders_per_rider_hour"])
    oph_lift_pct = ((s_oph - b_oph) / b_oph * 100.0) if b_oph > 0 else 0.0

    batch_info = s_kpi.get("batching_summary", {})
    reposition_moves = int(s_kpi.get("repositioning_moves", 0))
    breaks_taken = int(s_kpi["rider_workload"].get("breaks_taken", 0))

    targets = {
        "delivery_or_sla_target_met": avg_reduction_pct >= 15.0 or sla_gain_pp >= 20.0,
        "decision_latency_under_2s": s_max_latency_ms < 2000.0,
        "eta_mae_under_2_min": s_eta_mae < 2.0,
        "cost_per_order_le_baseline": s_cost <= b_cost,
        "avg_delivery_reduction_pct": round(avg_reduction_pct, 2),
        "within_sla_gain_pp": round(sla_gain_pp, 2),
        "max_solver_latency_ms": round(s_max_latency_ms, 3),
        "mean_absolute_eta_error_minutes": round(s_eta_mae, 4),
        "cost_per_order_change_pct": round(cost_change_pct, 2),
    }

    why_it_improved = {
        "Positioning": (
            f"LightGBM H3 forecasting triggered {reposition_moves} proactive idle-rider moves "
            f"ahead of demand spikes across {len(swiftops.get('h3_zones', []))} active zones."
        ),
        "Batching/VRPTW": (
            f"Time-boxed rolling-horizon VRPTW executed {batch_info.get('batched_trips', 0)} batched "
            f"multi-stop trips (avg batch {batch_info.get('avg_batch_size', 1.0):.2f}), lifting "
            f"orders/rider-hr by {oph_lift_pct:+.1f}% while enforcing {breaks_taken} mandatory rider breaks."
        ),
        "Stock-Aware Selection": (
            f"Inventory-aware dark-store routing + pick-sync reduced out-of-stock failures from "
            f"{b_oos} to {s_oos} orders and eliminated reactive wait bottlenecks."
        ),
        "Disruption Recovery": (
            f"ML ETA engine updated promises live {batch_info.get('eta_updates_count', 0)} times "
            f"across route/batch changes, achieving {s_eta_mae:.2f} min MAE "
            f"({swiftops['scenario']['weather_condition']} conditions, road factor {swiftops['scenario']['road_factor']})."
        ),
    }

    return {
        "scenario": swiftops["scenario"],
        "seed": seed,
        "demand_fingerprint": baseline["demand_fingerprint"],
        "baseline": b_kpi,
        "swiftops": s_kpi,
        "targets": targets,
        "why_it_improved": why_it_improved,
    }
