from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.simulation.engine import DemandSurgeConfig, SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig
from app.simulation.travel import BengaluruTravelModel, TrafficWindow

SCENARIOS_DIR = Path(__file__).resolve().parent / "scenarios"
PRESET_SCENARIO_FILES: dict[str, str] = {
    "A": "scenario_a.json",
    "B": "scenario_b.json",
    "C": "scenario_c.json",
    "D": "scenario_d.json",
}


@dataclass(frozen=True)
class PresetScenario:
    id: str
    name: str
    description: str
    duration_minutes: float
    arrival_rate_per_hour: float
    pickers_per_store: int
    rider_speed_kmph: float
    rider_count: int
    sla_minutes: float
    road_factor: float
    weather_condition: str
    initial_inventory_multiplier: float
    demand_surge: DemandSurgeConfig | None
    traffic_windows: tuple[TrafficWindow, ...]
    store_inventory_overrides: dict[str, dict[str, int]]
    rider_disruption: RiderDisruptionConfig | None
    disruption_target_store_id: str | None


def _parse_scenario(raw: dict[str, Any]) -> PresetScenario:
    raw_surge = raw.get("demand_surge")
    demand_surge = (
        DemandSurgeConfig(
            enabled=bool(raw_surge.get("enabled", True)),
            target_store_id=str(raw_surge["target_store_id"]),
            start_minutes=float(raw_surge["start_minutes"]),
            end_minutes=float(raw_surge["end_minutes"]),
            target_store_probability=float(raw_surge["target_store_probability"]),
        )
        if isinstance(raw_surge, dict)
        else None
    )

    traffic_windows = tuple(
        TrafficWindow(
            start_minutes=float(item["start_minutes"]),
            end_minutes=float(item["end_minutes"]),
            multiplier=float(item["multiplier"]),
            condition=str(item.get("condition", "traffic")),
        )
        for item in raw.get("traffic_windows", ())
    )

    raw_disruption = raw.get("rider_disruption")
    rider_disruption: RiderDisruptionConfig | None = None
    target_store_id: str | None = None
    if isinstance(raw_disruption, dict):
        rider_disruption = RiderDisruptionConfig(
            affected_fraction=float(raw_disruption["affected_fraction"]),
            start_minutes=float(raw_disruption["start_minutes"]),
            duration_minutes=float(raw_disruption["duration_minutes"]),
        )
        raw_target = raw_disruption.get("target_store_id")
        target_store_id = str(raw_target) if raw_target else None

    overrides: dict[str, dict[str, int]] = {}
    for store_id, sku_map in dict(raw.get("store_inventory_overrides", {})).items():
        overrides[str(store_id)] = {
            str(sku): int(qty) for sku, qty in dict(sku_map).items()
        }

    return PresetScenario(
        id=str(raw["id"]).upper(),
        name=str(raw["name"]),
        description=str(raw["description"]),
        duration_minutes=float(raw["duration_minutes"]),
        arrival_rate_per_hour=float(raw["arrival_rate_per_hour"]),
        pickers_per_store=int(raw["pickers_per_store"]),
        rider_speed_kmph=float(raw["rider_speed_kmph"]),
        rider_count=int(raw["rider_count"]),
        sla_minutes=float(raw.get("sla_minutes", 30.0)),
        road_factor=float(raw.get("road_factor", 1.32)),
        weather_condition=str(raw.get("weather_condition", "clear")),
        initial_inventory_multiplier=float(raw.get("initial_inventory_multiplier", 1.0)),
        demand_surge=demand_surge,
        traffic_windows=traffic_windows,
        store_inventory_overrides=overrides,
        rider_disruption=rider_disruption,
        disruption_target_store_id=target_store_id,
    )


def load_preset_scenario(scenario_id: str) -> PresetScenario:
    key = scenario_id.strip().upper()
    if key not in PRESET_SCENARIO_FILES:
        supported = ", ".join(sorted(PRESET_SCENARIO_FILES))
        raise ValueError(f"Unknown scenario '{scenario_id}'. Expected one of: {supported}")
    path = SCENARIOS_DIR / PRESET_SCENARIO_FILES[key]
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _parse_scenario(raw)


def list_preset_scenarios() -> tuple[PresetScenario, ...]:
    return tuple(load_preset_scenario(key) for key in sorted(PRESET_SCENARIO_FILES))


def build_simulation_inputs_from_scenario(
    scenario: PresetScenario,
    *,
    seed: int = 42,
    duration_minutes: float | None = None,
    arrival_rate_per_hour: float | None = None,
    rider_count: int | None = None,
) -> tuple[
    SimulationConfig,
    BengaluruTravelModel,
    DemandSurgeConfig | None,
    RiderDisruptionConfig | None,
    dict[str, dict[str, int]],
    str | None,
]:
    resolved_duration = (
        float(duration_minutes)
        if duration_minutes is not None
        else scenario.duration_minutes
    )
    config = SimulationConfig(
        duration_minutes=resolved_duration,
        seed=seed,
        arrival_rate_per_hour=(
            float(arrival_rate_per_hour)
            if arrival_rate_per_hour is not None
            else scenario.arrival_rate_per_hour
        ),
        pickers_per_store=scenario.pickers_per_store,
        rider_speed_kmph=scenario.rider_speed_kmph,
        rider_count=int(rider_count) if rider_count is not None else scenario.rider_count,
        road_factor=scenario.road_factor,
        weather_condition=scenario.weather_condition,
    )
    travel_model = BengaluruTravelModel(
        road_factor=scenario.road_factor,
        traffic_windows=scenario.traffic_windows,
    )
    return (
        config,
        travel_model,
        scenario.demand_surge,
        scenario.rider_disruption,
        scenario.store_inventory_overrides,
        scenario.disruption_target_store_id,
    )
