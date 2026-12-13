from __future__ import annotations

import math
import random
import time
import unittest

from app.benchmarking.kpis import compare_baseline_vs_swiftops, run_preset_scenario
from app.optimization.dispatch_context import Position
from app.optimization.eta_model import CustomerMLETAEngine, ETAFeatures
from app.optimization.rider_safety import RiderSafetyConfig, RiderSafetyGuard
from app.optimization.vrptw_dispatcher import (
    RollingHorizonVRPTWDispatcher,
    VRPTWOrderCandidate,
)
from app.simulation.engine import DigitalTwin, RiderState, SimulationConfig


class Phase3VRPTWAndETATests(unittest.TestCase):
    def test_rider_safety_caps_breaks_and_fairness(self) -> None:
        config = RiderSafetyConfig(
            max_shift_busy_ratio=0.80,
            continuous_work_limit_minutes=40.0,
            mandatory_break_minutes=4.0,
            urban_speed_cap_clear_kmph=26.0,
            urban_speed_cap_rain_kmph=20.0,
            fairness_max_lead_minutes=30.0,
        )
        guard = RiderSafetyGuard(config, shift_duration_minutes=100.0)

        self.assertEqual(guard.effective_speed_kmph(35.0, "clear"), 26.0)
        self.assertEqual(guard.effective_speed_kmph(35.0, "rain"), 20.0)

        r1 = RiderState(
            id="r1",
            home_store_id="store-1",
            position=(12.97, 77.64),
            cumulative_busy_minutes=10.0,
        )
        r2 = RiderState(
            id="r2",
            home_store_id="store-1",
            position=(12.97, 77.64),
            cumulative_busy_minutes=55.0,
        )
        r3 = RiderState(
            id="r3",
            home_store_id="store-1",
            position=(12.97, 77.64),
            cumulative_busy_minutes=85.0,  # exceeds max_shift_busy_minutes (80.0)
        )

        eligible = guard.filter_eligible_riders(
            [r1, r2, r3], current_time_minutes=60.0
        )
        eligible_ids = [r.id for r in eligible]
        self.assertEqual(eligible_ids, ["r1"])

        break_min = guard.record_completed_trip("r1", 42.0, current_time_minutes=65.0)
        self.assertEqual(break_min, 4.0)
        self.assertTrue(guard.tracker_for("r1").on_break)
        eligible_during_break = guard.filter_eligible_riders(
            [r1, r2], current_time_minutes=66.0
        )
        self.assertEqual([r.id for r in eligible_during_break], ["r2"])

        guard.finish_break("r1")
        self.assertFalse(guard.tracker_for("r1").on_break)
        self.assertEqual(guard.summary()["breaks_taken"], 1)

    def test_ml_eta_engine_lightgbm_and_live_updates(self) -> None:
        lgb_engine = CustomerMLETAEngine(seed=42)
        lin_engine = CustomerMLETAEngine(seed=42, use_linear_fallback=True)
        self.assertEqual(lin_engine.backend_name, "linear_fallback")
        self.assertEqual(lgb_engine.backend_name, "lightgbm")

        base_feat = ETAFeatures(
            pick_duration_minutes=3.0,
            store_picker_queue_wait_minutes=0.5,
            rider_queue_pressure=0.3,
            pickup_travel_minutes=2.0,
            delivery_travel_minutes=6.5,
            traffic_multiplier=1.0,
            is_rain=False,
            batch_size=1,
            stop_index=0,
        )
        base_eta = lgb_engine.predict_checkout_eta(base_feat)
        self.assertGreater(base_eta, 7.0)
        self.assertLess(base_eta, 25.0)

        live_eta = lgb_engine.compute_live_eta_from_plan(
            order_created_at=10.0,
            current_time_minutes=12.0,
            estimated_pick_ready_at=13.5,
            rider_arrival_at_store_minutes=14.0,
            route_leg_minutes_to_customer=10.0,
            traffic_multiplier=1.0,
        )
        self.assertAlmostEqual(live_eta, 14.0, places=3)
        self.assertEqual(lgb_engine.eta_update_count, 1)

    def test_vrptw_dispatcher_batches_and_splits_on_sla_risk(self) -> None:
        dispatcher = RollingHorizonVRPTWDispatcher(
            sla_minutes=25.0,
            max_batch_size=3,
            max_ready_spread_minutes=4.0,
            road_factor=1.32,
            use_ortools=True,
        )
        store_pos = (12.9784, 77.6408)
        riders = [
            RiderState(id="r1", home_store_id="s1", position=(12.9785, 77.6410)),
            RiderState(id="r2", home_store_id="s1", position=(12.9790, 77.6415)),
        ]
        # Two nearby co-directional orders ready around same minute -> should batch
        o1 = VRPTWOrderCandidate(
            id="o1",
            store_id="s1",
            store_position=store_pos,
            customer_position=(12.9860, 77.6480),
            created_at=0.0,
            estimated_ready_at_minutes=3.0,
        )
        o2 = VRPTWOrderCandidate(
            id="o2",
            store_id="s1",
            store_position=store_pos,
            customer_position=(12.9900, 77.6510),
            created_at=0.5,
            estimated_ready_at_minutes=3.5,
        )
        plan = dispatcher.plan_dispatch_batch(
            anchor_order=o1,
            store_pool_candidates=[o1, o2],
            available_riders=riders,
            current_time_minutes=1.0,
            speed_kmph=24.0,
        )
        self.assertIsNotNone(plan)
        assert plan is not None
        self.assertEqual(len(plan.ordered_orders), 2)
        self.assertLess(plan.solver_latency_ms, 2000.0)
        self.assertTrue(plan.sla_validated)

        # Now test SLA validation split when anchor already approaches SLA boundary
        urgent_o1 = VRPTWOrderCandidate(
            id="urgent-o1",
            store_id="s1",
            store_position=store_pos,
            customer_position=(12.9990, 77.6590),
            created_at=0.0,
            estimated_ready_at_minutes=16.0,
        )
        far_o2 = VRPTWOrderCandidate(
            id="far-o2",
            store_id="s1",
            store_position=store_pos,
            customer_position=(13.0050, 77.6650),
            created_at=13.0,
            estimated_ready_at_minutes=16.5,
        )
        urgent_plan = dispatcher.plan_dispatch_batch(
            anchor_order=urgent_o1,
            store_pool_candidates=[urgent_o1, far_o2],
            available_riders=riders,
            current_time_minutes=14.0,
            speed_kmph=20.0,
        )
        self.assertIsNotNone(urgent_plan)
        assert urgent_plan is not None
        # Combined two-stop route breaches urgent_o1's 25-min SLA so solver splits back to solo
        self.assertEqual(len(urgent_plan.ordered_orders), 1)
        self.assertTrue(urgent_plan.sla_split_applied)

    def test_500_plus_concurrent_active_orders_solver_under_2s(self) -> None:
        rng = random.Random(2026)
        dispatcher = RollingHorizonVRPTWDispatcher(
            sla_minutes=30.0,
            max_batch_size=3,
            time_budget_ms=1500.0,
            road_factor=1.32,
        )
        stores: list[tuple[str, Position]] = [
            ("store-1", (12.9784, 77.6408)),
            ("store-2", (12.9352, 77.6245)),
            ("store-3", (12.9716, 77.5946)),
        ]
        # Build 540 concurrent active orders across 3 stores and 120 riders
        active_orders: list[VRPTWOrderCandidate] = []
        for idx in range(540):
            store_id, s_pos = stores[idx % len(stores)]
            c_lat = s_pos[0] + rng.uniform(-0.025, 0.025)
            c_lng = s_pos[1] + rng.uniform(-0.025, 0.025)
            created = rng.uniform(0.0, 12.0)
            active_orders.append(
                VRPTWOrderCandidate(
                    id=f"conc-{idx}",
                    store_id=store_id,
                    store_position=s_pos,
                    customer_position=(c_lat, c_lng),
                    created_at=created,
                    estimated_ready_at_minutes=created + rng.uniform(2.0, 5.0),
                )
            )
        riders = [
            RiderState(
                id=f"rider-{i}",
                home_store_id=stores[i % len(stores)][0],
                position=(
                    stores[i % len(stores)][1][0] + rng.uniform(-0.01, 0.01),
                    stores[i % len(stores)][1][1] + rng.uniform(-0.01, 0.01),
                ),
                cumulative_busy_minutes=rng.uniform(0.0, 45.0),
            )
            for i in range(120)
        ]

        safety_guard = RiderSafetyGuard(shift_duration_minutes=240.0)
        single_decision_started = time.perf_counter()
        plan = dispatcher.plan_dispatch_batch(
            anchor_order=active_orders[0],
            store_pool_candidates=active_orders,
            available_riders=riders,
            current_time_minutes=12.5,
            speed_kmph=24.0,
            safety_guard=safety_guard,
        )
        single_decision_ms = (time.perf_counter() - single_decision_started) * 1000.0
        self.assertIsNotNone(plan)
        assert plan is not None
        self.assertLess(single_decision_ms, 2000.0)
        self.assertLess(plan.solver_latency_ms, 2000.0)

        # Also run a high-concurrency full digital twin wave (>= 500 generated orders in 60 min)
        high_load_twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=90.0,
                seed=77,
                arrival_rate_per_hour=520.0,
                rider_count=120,
            ),
            vrptw_dispatcher=RollingHorizonVRPTWDispatcher(
                sla_minutes=30.0, max_batch_size=3, time_budget_ms=1500.0
            ),
            rider_safety=RiderSafetyGuard(shift_duration_minutes=90.0),
            eta_engine=CustomerMLETAEngine(seed=77),
            sync_picking_with_dispatch=True,
        )
        result = high_load_twin.run()
        self.assertGreaterEqual(len(result.orders), 500)
        self.assertTrue(len(result.vrptw_latencies_ms) > 0)
        self.assertLess(max(result.vrptw_latencies_ms), 2000.0)

    def test_scenarios_a_through_d_swiftops_p3_targets_and_determinism(self) -> None:
        for scenario_id in ("A", "B", "C", "D"):
            with self.subTest(scenario=scenario_id):
                comp = compare_baseline_vs_swiftops(
                    scenario_id,
                    seed=42,
                    engine_name="swiftops_p3",
                    persist_db_path=None,
                )
                targets = comp["targets"]
                self.assertTrue(
                    targets["delivery_or_sla_target_met"],
                    f"Scenario {scenario_id} failed speed/SLA target: {targets}",
                )
                self.assertTrue(
                    targets["decision_latency_under_2s"],
                    f"Scenario {scenario_id} exceeded 2s latency: {targets}",
                )
                self.assertTrue(
                    targets["eta_mae_under_2_min"],
                    f"Scenario {scenario_id} exceeded 2 min ETA MAE: {targets}",
                )
                self.assertTrue(
                    targets["cost_per_order_le_baseline"],
                    f"Scenario {scenario_id} cost exceeded baseline: {targets}",
                )
                why = comp["why_it_improved"]
                self.assertEqual(
                    set(why.keys()),
                    {
                        "Positioning",
                        "Batching/VRPTW",
                        "Stock-Aware Selection",
                        "Disruption Recovery",
                    },
                )
                self.assertEqual(comp["swiftops"]["out_of_stock_orders"], 0)
                self.assertGreater(
                    comp["swiftops"]["batching_summary"]["batched_trips"], 0
                )

                # Verify determinism for swiftops_p3 on the same scenario + seed
                repeat = run_preset_scenario(
                    scenario_id,
                    seed=42,
                    engine_name="swiftops_p3",
                    persist_db_path=None,
                )
                k1 = dict(comp["swiftops"])
                k2 = dict(repeat["kpis"])
                lat1 = k1.pop("solver_decision_latency_ms")
                lat2 = k2.pop("solver_decision_latency_ms")
                self.assertEqual(k1, k2)
                self.assertEqual(lat1["decision_count"], lat2["decision_count"])


if __name__ == "__main__":
    unittest.main()
