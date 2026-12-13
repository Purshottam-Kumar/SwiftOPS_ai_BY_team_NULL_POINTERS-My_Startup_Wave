from __future__ import annotations

import json
import unittest

from app.benchmarking.kpis import run_preset_scenario
from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.demand_forecasting import (
    LightGBMDemandForecaster,
    generate_bengaluru_hex_cells,
    hex_to_boundary,
    latlng_to_hex,
)
from app.optimization.store_selection import InventoryAwareStoreSelectionPolicy
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import OrderStatus, STORE_DEFINITIONS
from app.simulation.repositioning import build_calibrated_repositioning_config


class Phase2ForecastingRepositioningTests(unittest.TestCase):
    def test_lightgbm_forecaster_and_heuristic_fallback(self) -> None:
        lgb_forecaster = LightGBMDemandForecaster(seed=42)
        self.assertEqual(lgb_forecaster.backend_name, "lightgbm")
        pred_lgb = lgb_forecaster.predict_hex_demand(
            current_time_minutes=90.0,
            duration_minutes=240.0,
            count_15m=8,
            count_30m=12,
            count_60m=18,
            pending_orders=3,
            nearest_store_distance_km=0.8,
            weather_condition="rain",
        )
        self.assertGreater(pred_lgb, 0.0)

        heuristic = LightGBMDemandForecaster(seed=42, use_heuristic_only=True)
        self.assertEqual(heuristic.backend_name, "heuristic_fallback")
        pred_heur = heuristic.predict_hex_demand(
            current_time_minutes=90.0,
            duration_minutes=240.0,
            count_15m=8,
            count_30m=12,
            count_60m=18,
            pending_orders=3,
            nearest_store_distance_km=0.8,
            weather_condition="rain",
        )
        self.assertGreater(pred_heur, 0.0)

    def test_h3_heatmap_payload_includes_polygon_boundary_and_pressure(self) -> None:
        store_positions = [pos for _, _, pos in STORE_DEFINITIONS]
        cells = generate_bengaluru_hex_cells(store_positions, ring_steps=2)
        self.assertGreaterEqual(len(cells), 15)
        sample_hex = latlng_to_hex(store_positions[0])
        boundary = hex_to_boundary(sample_hex)
        self.assertEqual(len(boundary), 6)
        for vertex in boundary:
            self.assertEqual(len(vertex), 2)
            self.assertTrue(12.0 <= vertex[0] <= 14.0)
            self.assertTrue(77.0 <= vertex[1] <= 78.5)

        snapshots_raw: list[str] = []
        result = DigitalTwin(
            SimulationConfig(duration_minutes=30.0, seed=42, arrival_rate_per_hour=36.0),
            dispatch_policy=AdaptiveDispatcher(sla_minutes=30.0),
            store_selection_policy=InventoryAwareStoreSelectionPolicy(),
            repositioning=build_calibrated_repositioning_config("predictive_h3"),
            demand_forecaster=LightGBMDemandForecaster(seed=42),
            sync_picking_with_dispatch=True,
        ).run(snapshot_observer=snapshots_raw.append, snapshot_interval_minutes=10.0)

        self.assertGreater(len(snapshots_raw), 1)
        mid_snapshot = json.loads(snapshots_raw[1])
        self.assertIn("h3_zones", mid_snapshot)
        zones = mid_snapshot["h3_zones"]
        self.assertGreater(len(zones), 0)
        sample = zones[0]
        self.assertIn("hex_id", sample)
        self.assertIn("center", sample)
        self.assertIn("boundary", sample)
        self.assertEqual(len(sample["boundary"]), 6)
        self.assertIn("expected_demand", sample)
        self.assertIn("rider_supply", sample)
        self.assertIn("zone_pressure", sample)
        self.assertAlmostEqual(
            sample["zone_pressure"],
            round(sample["expected_demand"] - sample["rider_supply"], 3),
            places=2,
        )
        self.assertGreater(len(result.h3_zones), 0)
        self.assertIn("h3_zones", result.to_dict())

    def test_pick_time_sync_preserves_legal_order_transitions(self) -> None:
        result = DigitalTwin(
            SimulationConfig(duration_minutes=90.0, seed=11, arrival_rate_per_hour=48.0),
            dispatch_policy=AdaptiveDispatcher(sla_minutes=30.0),
            store_selection_policy=InventoryAwareStoreSelectionPolicy(),
            demand_forecaster=LightGBMDemandForecaster(seed=11),
            sync_picking_with_dispatch=True,
        ).run()
        delivered = [o for o in result.orders if o.status is OrderStatus.DELIVERED]
        self.assertGreater(len(delivered), 10)
        self.assertTrue(all(o.delivered_at is not None for o in delivered))

    def test_swiftops_p2_beats_baseline_across_scenarios_a_through_d(self) -> None:
        # Scenario C: Stockout elimination
        base_c = run_preset_scenario("C", seed=42, engine_name="baseline", persist_db_path=None)
        swift_c = run_preset_scenario("C", seed=42, engine_name="swiftops_p2", persist_db_path=None)
        self.assertGreater(base_c["kpis"]["out_of_stock_orders"], 0)
        self.assertEqual(swift_c["kpis"]["out_of_stock_orders"], 0)
        self.assertGreater(swift_c["kpis"]["within_sla_rate"], base_c["kpis"]["within_sla_rate"])

        # Scenarios A, B, D: SLA and average delivery time improvements
        for scenario_id in ("A", "B", "D"):
            with self.subTest(scenario=scenario_id):
                base = run_preset_scenario(
                    scenario_id, seed=42, engine_name="baseline", persist_db_path=None
                )
                swift = run_preset_scenario(
                    scenario_id, seed=42, engine_name="swiftops_p2", persist_db_path=None
                )
                self.assertEqual(base["demand_fingerprint"], swift["demand_fingerprint"])
                self.assertLess(
                    swift["kpis"]["average_delivery_time_minutes"],
                    base["kpis"]["average_delivery_time_minutes"],
                )
                self.assertGreater(
                    swift["kpis"]["within_sla_rate"],
                    base["kpis"]["within_sla_rate"],
                )
                self.assertGreater(len(swift["h3_zones"]), 0)


if __name__ == "__main__":
    unittest.main()
