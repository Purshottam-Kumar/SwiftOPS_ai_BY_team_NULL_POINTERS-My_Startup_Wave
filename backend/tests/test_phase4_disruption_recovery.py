from __future__ import annotations

import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from app.api.routes import (
    get_simulation_results,
    get_simulation_snapshots,
    get_simulation_status,
    inject_simulation_disruption,
    submit_simulation,
)
from app.benchmarking.kpis import compare_baseline_vs_swiftops
from app.main import app
from app.optimization.disruption_recovery import (
    DisruptionInjectionSpec,
    DisruptionRecoveryEngine,
)
from app.optimization.eta_model import CustomerMLETAEngine
from app.optimization.rider_safety import RiderSafetyGuard
from app.optimization.store_selection import InventoryAwareStoreSelectionPolicy
from app.optimization.vrptw_dispatcher import RollingHorizonVRPTWDispatcher
from app.schemas.simulations import (
    DisruptionInjectionRequest,
    SimulationConfigRequest,
    SimulationSnapshotResponse,
    SimulationSubmissionRequest,
)
from app.simulation.engine import (
    DigitalTwin,
    OrderLine,
    OrderState,
    OrderStatus,
    RiderState,
    SimulationConfig,
    StoreState,
)
from app.simulation_jobs import SimulationJobManager


class Phase4DisruptionRecoveryTests(unittest.TestCase):
    def test_hysteresis_prevents_plan_churn_and_stockout_reroutes_cleanly(self) -> None:
        recovery = DisruptionRecoveryEngine(
            sla_minutes=30.0,
            min_net_eta_gain_minutes=2.0,
            road_factor=1.32,
        )
        s1 = StoreState(
            id="DS-01",
            name="Indiranagar",
            position=(12.978, 77.640),
            inventory={"SKU-001": 10},
            picker_capacity=2,
        )
        s2 = StoreState(
            id="DS-02",
            name="Koramangala",
            position=(12.935, 77.620),
            inventory={"SKU-001": 0},  # depleted!
            picker_capacity=2,
        )
        s3 = StoreState(
            id="DS-03",
            name="CBD",
            position=(12.972, 77.594),
            inventory={"SKU-001": 12},
            picker_capacity=2,
        )
        # Order o1 is un-started at stocked DS-01 right next to customer -> hysteresis keeps stable
        o_stable = OrderState(
            id="ORD-00001",
            store_id="DS-01",
            customer_position=(12.979, 77.641),
            lines=(OrderLine("SKU-001", 1),),
            created_at=10.0,
            status=OrderStatus.QUEUED,
            promised_eta_minutes=14.0,
        )
        # Order o_oos is queued at stocked-out DS-02 -> stockout rescue switches it to DS-01/DS-03
        o_oos = OrderState(
            id="ORD-00002",
            store_id="DS-02",
            customer_position=(12.952, 77.615),
            lines=(OrderLine("SKU-001", 1),),
            created_at=10.0,
            status=OrderStatus.QUEUED,
            promised_eta_minutes=16.0,
        )
        # Delivered order must remain completely untouched
        o_done = OrderState(
            id="ORD-00003",
            store_id="DS-02",
            customer_position=(12.936, 77.621),
            lines=(OrderLine("SKU-001", 1),),
            created_at=1.0,
            status=OrderStatus.DELIVERED,
            delivered_at=11.0,
            promised_eta_minutes=11.0,
        )
        riders = [
            RiderState(id="R-01", home_store_id="DS-01", position=(12.978, 77.640)),
            RiderState(id="R-02", home_store_id="DS-03", position=(12.972, 77.594)),
        ]
        eta_engine = CustomerMLETAEngine(seed=42)

        # Mild rain shock near DS-01 with nearby customer -> net gain < 2.0m -> hysteresis prevents churn
        mild_entry = recovery.recover_from_disruption(
            spec=DisruptionInjectionSpec(
                event_type="rain",
                zone_id="DS-01",
                traffic_multiplier=1.15,
            ),
            current_time_minutes=12.0,
            stores=[s1, s2, s3],
            orders=[o_stable, o_done],
            available_riders=riders,
            speed_kmph=20.0,
            traffic_multiplier=1.15,
            is_rain=True,
            eta_engine=eta_engine,
            picker_wait_by_store={"DS-01": 0.5, "DS-02": 0.5, "DS-03": 0.5},
        )
        self.assertEqual(mild_entry.affected_orders, 1)
        self.assertEqual(mild_entry.replanned_orders, 0)
        self.assertEqual(mild_entry.skipped_hysteresis_orders, 1)
        self.assertEqual(o_stable.store_id, "DS-01")
        self.assertIn("hysteresis kept 1 stable", mild_entry.banner)

        # Stockout at DS-02 -> rescues o_oos by moving it to stocked store
        stock_entry = recovery.recover_from_disruption(
            spec=DisruptionInjectionSpec(event_type="stockout", zone_id="DS-02"),
            current_time_minutes=12.5,
            stores=[s1, s2, s3],
            orders=[o_stable, o_oos, o_done],
            available_riders=riders,
            speed_kmph=24.0,
            traffic_multiplier=1.0,
            is_rain=False,
            eta_engine=eta_engine,
            picker_wait_by_store={"DS-01": 0.5, "DS-02": 0.5, "DS-03": 0.5},
        )
        self.assertEqual(stock_entry.replanned_orders, 1)
        self.assertIn(o_oos.store_id, {"DS-01", "DS-03"})
        self.assertEqual(o_done.status, OrderStatus.DELIVERED)
        self.assertIn("SKU Stockout", stock_entry.banner)

    def test_authentic_customer_eta_mae_in_half_to_two_minute_band(self) -> None:
        for scenario_id in ("A", "B", "C", "D"):
            with self.subTest(scenario=scenario_id):
                comp = compare_baseline_vs_swiftops(
                    scenario_id,
                    seed=42,
                    engine_name="swiftops",
                    persist_db_path=None,
                )
                mae = float(comp["swiftops"]["mean_absolute_eta_error_minutes"])
                self.assertGreaterEqual(
                    mae,
                    0.35,
                    f"Scenario {scenario_id} ETA MAE unexpectedly too exact ({mae})",
                )
                self.assertLess(
                    mae,
                    2.0,
                    f"Scenario {scenario_id} ETA MAE exceeded 2 min target ({mae})",
                )

    def test_live_mid_run_injection_and_snapshot_ui_fields(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=90.0,
                seed=42,
                arrival_rate_per_hour=70.0,
                rider_count=24,
            ),
            store_selection_policy=InventoryAwareStoreSelectionPolicy(),
            vrptw_dispatcher=RollingHorizonVRPTWDispatcher(sla_minutes=30.0),
            rider_safety=RiderSafetyGuard(shift_duration_minutes=90.0),
            eta_engine=CustomerMLETAEngine(seed=42),
            disruption_recovery=DisruptionRecoveryEngine(sla_minutes=30.0),
            sync_picking_with_dispatch=True,
        )
        frames: list[dict[str, object]] = []
        injected_live = False

        def on_snapshot(raw_payload: str) -> None:
            nonlocal injected_live
            parsed = json.loads(raw_payload)
            validated = SimulationSnapshotResponse.model_validate(parsed)
            frames.append(validated.model_dump())
            if not injected_live and validated.simulation_time_minutes >= 25.0:
                injected_live = True
                twin.inject_disruption(
                    DisruptionInjectionSpec(
                        event_type="rain",
                        zone_id="DS-01",
                        duration_minutes=30.0,
                        traffic_multiplier=1.5,
                    )
                )

        result = twin.run(snapshot_observer=on_snapshot, snapshot_interval_minutes=5.0)
        self.assertTrue(injected_live)
        self.assertGreaterEqual(len(result.decision_log), 1)
        last_frame = frames[-1]
        self.assertTrue(len(last_frame["decision_log"]) >= 1)  # type: ignore[arg-type]
        self.assertIn("store_loads", last_frame)
        self.assertEqual(len(last_frame["store_loads"]), 3)  # type: ignore[arg-type]
        for store_load in last_frame["store_loads"]:  # type: ignore[attr-defined]
            self.assertIn("store_label", store_load)
            self.assertIn("utilization_pct", store_load)
        # Verify at least one mid-run frame captured SLA risk orders
        has_risk_orders = any(len(frame["sla_risk_orders"]) > 0 for frame in frames)  # type: ignore[arg-type]
        self.assertTrue(has_risk_orders)

    def test_post_inject_endpoint_on_fastapi_app(self) -> None:
        # Verify route is registered at POST /api/simulations/{job_id}/inject
        openapi_paths = app.openapi()["paths"]
        self.assertIn("/api/simulations/{job_id}/inject", openapi_paths)
        self.assertIn("post", openapi_paths["/api/simulations/{job_id}/inject"])

        manager = SimulationJobManager(executor=ThreadPoolExecutor(max_workers=1))
        try:
            submit_req = SimulationSubmissionRequest(
                config=SimulationConfigRequest(
                    duration_minutes=120,
                    seed=42,
                    arrival_rate_per_hour=60,
                ),
                preset_scenario="A",
                engine_mode="swiftops",
                snapshot_interval_minutes=10,
            )
            accepted = submit_simulation(submit_req, manager=manager)
            job_id = accepted.job_id

            deadline = time.monotonic() + 15.0
            status_val = "queued"
            while time.monotonic() < deadline:
                st = get_simulation_status(job_id, manager=manager)
                status_val = st.status
                if status_val == "completed":
                    break
                time.sleep(0.05)
            self.assertEqual(status_val, "completed")

            rain_resp = inject_simulation_disruption(
                job_id,
                DisruptionInjectionRequest(
                    event_type="rain",
                    zone_id="DS-01",
                    at_time_minutes=95.0,
                    duration_minutes=30.0,
                    traffic_multiplier=1.5,
                ),
                manager=manager,
            )
            self.assertEqual(rain_resp.job_id, job_id)
            self.assertEqual(rain_resp.status, "applied")
            self.assertIn("Rain", rain_resp.banner)
            self.assertIsNotNone(rain_resp.decision_log_entry)

            stock_resp = inject_simulation_disruption(
                job_id,
                DisruptionInjectionRequest(
                    event_type="stockout",
                    zone_id="DS-02",
                    at_time_minutes=100.0,
                ),
                manager=manager,
            )
            self.assertIn("SKU Stockout", stock_resp.banner)

            snaps = get_simulation_snapshots(job_id, after_sequence=0, manager=manager)
            self.assertGreater(len(snaps.snapshots), 0)
            final_snap = snaps.snapshots[-1]
            self.assertGreaterEqual(len(final_snap.decision_log), 2)
            self.assertEqual(len(final_snap.store_loads), 3)
            self.assertTrue(hasattr(final_snap, "h3_zones"))

            results = get_simulation_results(job_id, manager=manager)
            self.assertEqual(results.status, "completed")
            self.assertGreaterEqual(len(results.result["decision_log"]), 2)
            mae = float(results.result["kpis"]["mean_absolute_eta_error_minutes"])
            self.assertGreater(mae, 0.2)
            self.assertLess(mae, 2.0)

            with self.assertRaises(HTTPException) as ctx:
                inject_simulation_disruption(
                    "nonexistent-job",
                    DisruptionInjectionRequest(event_type="traffic"),
                    manager=manager,
                )
            self.assertEqual(ctx.exception.status_code, 404)
        finally:
            manager.shutdown()


if __name__ == "__main__":
    unittest.main()
