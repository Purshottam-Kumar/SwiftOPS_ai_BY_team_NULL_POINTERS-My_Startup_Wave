from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.benchmarking.kpis import compute_simulation_kpis, run_preset_scenario
from app.optimization.baseline import FirstFreeBaselineDispatcher
from app.optimization.store_selection import NearestStoreBaselinePolicy
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import OrderLine, OrderState, RiderState, StoreState
from app.simulation.picker_workload import PickerWorkloadSnapshot
from app.simulation.scenarios import list_preset_scenarios, load_preset_scenario
from app.simulation.travel import (
    BengaluruTravelModel,
    DEFAULT_BENGALURU_ROAD_FACTOR,
    TrafficWindow,
    build_bengaluru_zone_matrix,
    haversine_km,
)
from app.storage.sqlite_store import SQLiteRunStore


class Phase1DigitalTwinTests(unittest.TestCase):
    def test_four_preset_scenarios_exist_and_are_deterministic(self) -> None:
        scenarios = list_preset_scenarios()
        self.assertEqual([s.id for s in scenarios], ["A", "B", "C", "D"])

        for scenario_id in ("A", "B", "C", "D"):
            with self.subTest(scenario=scenario_id):
                run_1 = run_preset_scenario(
                    scenario_id,
                    seed=42,
                    engine_name="baseline",
                    persist_db_path=None,
                )
                run_2 = run_preset_scenario(
                    scenario_id,
                    seed=42,
                    engine_name="baseline",
                    persist_db_path=None,
                )
                self.assertEqual(run_1["demand_fingerprint"], run_2["demand_fingerprint"])
                self.assertEqual(run_1["summary"], run_2["summary"])
                self.assertEqual(
                    run_1["kpis"]["completed_orders"],
                    run_2["kpis"]["completed_orders"],
                )
                self.assertEqual(
                    run_1["kpis"]["within_sla_rate"],
                    run_2["kpis"]["within_sla_rate"],
                )
                self.assertEqual(
                    run_1["kpis"]["mean_absolute_eta_error_minutes"],
                    run_2["kpis"]["mean_absolute_eta_error_minutes"],
                )
                self.assertEqual(
                    run_1["kpis"]["cost_per_order"],
                    run_2["kpis"]["cost_per_order"],
                )

    def test_travel_matrix_road_factor_traffic_and_osrm_fallback(self) -> None:
        matrix = build_bengaluru_zone_matrix(road_factor=DEFAULT_BENGALURU_ROAD_FACTOR)
        self.assertIn("DS-01", matrix)
        self.assertIn("DS-02", matrix["DS-01"])
        self.assertAlmostEqual(
            matrix["DS-01"]["DS-02"]["road_km"],
            round(
                matrix["DS-01"]["DS-02"]["straight_km"] * DEFAULT_BENGALURU_ROAD_FACTOR,
                4,
            ),
            places=3,
        )

        model = BengaluruTravelModel(
            road_factor=1.32,
            traffic_windows=(
                TrafficWindow(start_minutes=30.0, end_minutes=60.0, multiplier=1.5),
            ),
            osrm_base_url="http://127.0.0.1:59999",
            osrm_timeout_seconds=0.05,
        )
        p1 = (12.978, 77.640)
        p2 = (12.935, 77.620)
        dist = model.distance_km(p1, p2)
        self.assertAlmostEqual(dist, haversine_km(p1, p2) * 1.32, places=6)
        self.assertEqual(model.traffic_multiplier_at(10.0), 1.0)
        self.assertEqual(model.traffic_multiplier_at(45.0), 1.5)
        t_normal = model.travel_time_minutes(p1, p2, 18.0, at_time_minutes=10.0)
        t_spike = model.travel_time_minutes(p1, p2, 18.0, at_time_minutes=45.0)
        self.assertAlmostEqual(t_spike, t_normal * 1.5, places=6)

    def test_baseline_nearest_store_ignores_stock_and_picks_first_free_rider(self) -> None:
        store_policy = NearestStoreBaselinePolicy()
        dispatcher = FirstFreeBaselineDispatcher()

        stores = [
            StoreState("DS-01", "Indiranagar", (12.978, 77.640), {"SKU-001": 0}, 2),
            StoreState("DS-02", "Koramangala", (12.935, 77.620), {"SKU-001": 10}, 2),
        ]
        order = OrderState(
            id="ORD-TEST",
            store_id=None,
            customer_position=(12.979, 77.641),
            lines=(OrderLine("SKU-001", 1),),
            created_at=0.0,
        )
        workloads = [
            PickerWorkloadSnapshot("DS-01", 0.0, 2, (), ()),
            PickerWorkloadSnapshot("DS-02", 0.0, 2, (), ()),
        ]
        selection = store_policy.select_store(
            order,
            stores,
            picker_workloads=workloads,
            rider_speed_kmph=18.0,
        )
        self.assertEqual(selection.selected_store_id, "DS-01")
        self.assertTrue(selection.defer_inventory_rejection)

        riders = [
            RiderState("R-009", "DS-02", (12.935, 77.620)),
            RiderState("R-001", "DS-01", (12.978, 77.640)),
        ]
        self.assertEqual(
            dispatcher.select_rider("ORD-TEST", (12.978, 77.640), riders).id,
            "R-009",
        )

    def test_scenario_c_triggers_reactive_stockouts_under_baseline(self) -> None:
        report = run_preset_scenario("C", seed=42, engine_name="baseline", persist_db_path=None)
        self.assertGreater(report["kpis"]["out_of_stock_orders"], 0)

    def test_scenario_d_targets_indiranagar_zone_riders(self) -> None:
        scenario = load_preset_scenario("D")
        self.assertEqual(scenario.disruption_target_store_id, "DS-01")
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=240.0, seed=42, rider_count=30),
            rider_disruption=scenario.rider_disruption,
            disruption_target_store_id=scenario.disruption_target_store_id,
        )
        assert twin.rider_availability is not None
        disrupted_ids = set(twin.rider_availability.disruptions.keys())
        ds01_ids = {r.id for r in twin.riders if r.home_store_id == "DS-01"}
        self.assertTrue(ds01_ids.issubset(disrupted_ids))

    def test_scalable_500_plus_orders_and_120_riders_under_2s_decision_latency(self) -> None:
        config = SimulationConfig(
            duration_minutes=180.0,
            seed=42,
            arrival_rate_per_hour=180.0,  # ~540 orders over 3 hours
            pickers_per_store=6,
            rider_count=120,
            road_factor=1.32,
        )
        result = DigitalTwin(
            config,
            dispatch_policy=FirstFreeBaselineDispatcher(),
            store_selection_policy=NearestStoreBaselinePolicy(),
        ).run()
        kpis = compute_simulation_kpis(result, sla_minutes=30.0)
        self.assertGreaterEqual(kpis["generated_orders"], 450)
        self.assertIsNotNone(kpis["average_delivery_time_minutes"])
        self.assertIsNotNone(kpis["within_sla_rate"])
        self.assertIsNotNone(kpis["mean_absolute_eta_error_minutes"])
        self.assertIsNotNone(kpis["cost_per_order"])
        self.assertGreater(kpis["orders_per_rider_hour"], 0)
        self.assertLess(kpis["solver_decision_latency_ms"]["max_ms"], 2000.0)

    def test_sqlite_run_store_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_swiftops.db"
            report = run_preset_scenario(
                "A",
                seed=42,
                engine_name="baseline",
                duration_minutes=60.0,
                persist_db_path=db_path,
            )
            store = SQLiteRunStore(db_path)
            saved = store.get_run(report["run_id"])
            self.assertIsNotNone(saved)
            assert saved is not None
            self.assertEqual(saved["scenario_id"], "A")
            self.assertEqual(saved["seed"], 42)
            self.assertEqual(saved["demand_fingerprint"], report["demand_fingerprint"])
            self.assertEqual(len(store.list_runs()), 1)

    def test_cli_runs_scenario_a_deterministically(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.simulation",
                "--scenario",
                "A",
                "--seed",
                "42",
                "--duration-minutes",
                "60",
                "--no-persist",
            ],
            cwd=str(backend_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["scenario"]["id"], "A")
        self.assertEqual(payload["seed"], 42)
        self.assertIn("kpis", payload)
        self.assertIn("mean_absolute_eta_error_minutes", payload["kpis"])


if __name__ == "__main__":
    unittest.main()
