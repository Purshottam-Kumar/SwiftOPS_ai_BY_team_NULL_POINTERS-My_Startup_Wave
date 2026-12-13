import json
import re
import unittest

from app.benchmarking.store_selection_benchmark import _scenario_fingerprint
from app.schemas.simulations import SimulationRiderSnapshot
from app.simulation.engine import (
    DigitalTwin,
    OrderLine,
    OrderState,
    OrderStatus,
    RiderStatus,
    SimulationConfig,
    run_simulation,
)
from app.simulation.repositioning import (
    RepositioningConfig,
    score_store_repositioning_needs,
)
from app.simulation.rider_availability import RiderDisruptionConfig


class RepositioningTests(unittest.TestCase):
    def test_01_disabled_repositioning_preserves_seeded_results_exactly(self) -> None:
        config = SimulationConfig(duration_minutes=60, seed=19, arrival_rate_per_hour=48)
        baseline = run_simulation(config).to_dict()
        disabled = DigitalTwin(
            config,
            repositioning=RepositioningConfig(enabled=False),
        ).run().to_dict()
        self.assertEqual(baseline, disabled)

    def test_02_demand_surge_detection_and_deterministic_scoring(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=42, arrival_rate_per_hour=0),
        )
        ds01, ds02, ds03 = twin.stores
        # Create 6 recent orders at DS-01 in [10, 20] and 1 at DS-02.
        orders = [
            OrderState(
                id=f"ORD-S-{idx}",
                store_id="DS-01",
                customer_position=ds01.position,
                lines=(OrderLine("SKU-001", 1),),
                created_at=10.0 + idx,
                status=OrderStatus.QUEUED,
            )
            for idx in range(6)
        ] + [
            OrderState(
                id="ORD-S-99",
                store_id="DS-02",
                customer_position=ds02.position,
                lines=(OrderLine("SKU-001", 1),),
                created_at=15.0,
                status=OrderStatus.DELIVERED,
            )
        ]
        cfg = RepositioningConfig(enabled=True, min_observations=3)
        first = score_store_repositioning_needs(
            current_time_minutes=20.0,
            stores=(ds01, ds02, ds03),
            orders=orders,
            store_positions={s.id: s.position for s in twin.stores},
            available_idle_positions=[ds02.position, ds03.position],
            in_flight_by_store={},
            to_pickup_by_store={},
            config=cfg,
        )
        second = score_store_repositioning_needs(
            current_time_minutes=20.0,
            stores=(ds01, ds02, ds03),
            orders=orders,
            store_positions={s.id: s.position for s in twin.stores},
            available_idle_positions=[ds02.position, ds03.position],
            in_flight_by_store={},
            to_pickup_by_store={},
            config=cfg,
        )
        self.assertEqual(first, second)
        by_id = {item.store_id: item for item in first}
        self.assertGreater(by_id["DS-01"].demand_score, by_id["DS-02"].demand_score)
        self.assertGreater(by_id["DS-01"].deficit, 0.0)

    def test_03_busy_riders_never_reposition(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            check_interval_minutes=5.0,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, seed=5, arrival_rate_per_hour=0, rider_count=3),
            repositioning=cfg,
        )
        ds01 = twin.stores[0]
        for idx in range(4):
            twin.orders.append(
                OrderState(
                    id=f"ORD-B-{idx}",
                    store_id=ds01.id,
                    customer_position=ds01.position,
                    lines=(OrderLine("SKU-001", 1),),
                    created_at=1.0,
                    status=OrderStatus.QUEUED,
                )
            )
        # Mark all 3 riders busy so none are eligible to reposition.
        for rider in twin.riders:
            rider.status = RiderStatus.DELIVERING
            rider.active_order_id = "ORD-B-0"
            twin._available_riders.remove(rider)

        twin._schedule_repositioning_step(cfg)
        self.assertTrue(all(r.repositioning_count == 0 for r in twin.riders))
        self.assertTrue(all(r.status is RiderStatus.DELIVERING for r in twin.riders))

    def test_04_outage_and_return_pending_riders_never_reposition(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            check_interval_minutes=5.0,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
        )
        disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=2.0,
            duration_minutes=10.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, seed=7, arrival_rate_per_hour=0),
            rider_disruption=disruption,
            repositioning=cfg,
        )
        twin.env.run(until=5.0)
        assert twin.rider_availability is not None
        outage_ids = set(twin.rider_availability.unavailable_rider_ids)
        self.assertEqual(len(outage_ids), 6)

        # Also mark one non-outage rider as return_pending.
        rp_rider = next(r for r in twin.riders if r.id not in outage_ids)
        twin.rider_availability.return_pending_rider_ids.add(rp_rider.id)
        if rp_rider in twin._available_riders:
            twin._available_riders.remove(rp_rider)

        ds01 = twin.stores[0]
        for idx in range(4):
            twin.orders.append(
                OrderState(
                    id=f"ORD-O-{idx}",
                    store_id=ds01.id,
                    customer_position=ds01.position,
                    lines=(OrderLine("SKU-001", 1),),
                    created_at=3.0,
                    status=OrderStatus.QUEUED,
                )
            )
        twin._schedule_repositioning_step(cfg)
        for rider in twin.riders:
            if rider.id in outage_ids or rider.id == rp_rider.id:
                self.assertNotEqual(rider.status, RiderStatus.REPOSITIONING)

    def test_05_outage_beginning_during_repositioning_is_handled_safely(self) -> None:
        cfg = RepositioningConfig(enabled=True)
        disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=5.0,
            duration_minutes=15.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=40, seed=7, arrival_rate_per_hour=0),
            rider_disruption=disruption,
            repositioning=cfg,
        )
        assert twin.rider_availability is not None
        outage_rider_id = next(iter(twin.rider_availability.disruptions))
        rider = next(r for r in twin.riders if r.id == outage_rider_id)
        # Choose a store away from rider's home store so travel crosses t=5.0.
        target_store = next(s for s in twin.stores if s.id != rider.home_store_id)

        twin.env.process(twin._reposition_rider(rider, target_store))
        twin.env.run(until=12.0)
        # Outage is active at t=12; rider must NOT be in _available_riders even after finishing leg.
        self.assertIn(rider.id, twin.rider_availability.unavailable_rider_ids)
        self.assertNotIn(rider, twin._available_riders)

        twin.env.run(until=25.0)
        # After outage ends at t=20, rider returns to available pool.
        self.assertNotIn(rider.id, twin.rider_availability.unavailable_rider_ids)
        self.assertIn(rider, twin._available_riders)

    def test_06_stocked_out_stores_receive_no_repositioning(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, seed=1, arrival_rate_per_hour=0),
            repositioning=cfg,
        )
        ds01 = twin.stores[0]
        for sku in ds01.inventory:
            ds01.inventory[sku] = 0
        for idx in range(5):
            twin.orders.append(
                OrderState(
                    id=f"ORD-SO-{idx}",
                    store_id=ds01.id,
                    customer_position=ds01.position,
                    lines=(OrderLine("SKU-001", 1),),
                    created_at=1.0,
                    status=OrderStatus.QUEUED,
                )
            )
        twin._schedule_repositioning_step(cfg)
        self.assertTrue(
            all(r.repositioning_target_store_id != ds01.id for r in twin.riders)
        )

    def test_07_herd_prevention_and_cooldown(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
            max_in_flight_per_store=1,
            cooldown_minutes=20.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=1, arrival_rate_per_hour=0),
            repositioning=cfg,
        )
        ds01 = twin.stores[0]
        for idx in range(8):
            twin.orders.append(
                OrderState(
                    id=f"ORD-H-{idx}",
                    store_id=ds01.id,
                    customer_position=ds01.position,
                    lines=(OrderLine("SKU-001", 1),),
                    created_at=1.0,
                    status=OrderStatus.QUEUED,
                )
            )
        twin._schedule_repositioning_step(cfg)
        in_flight = [
            r for r in twin.riders
            if r.status is RiderStatus.REPOSITIONING and r.repositioning_target_store_id == ds01.id
        ]
        self.assertLessEqual(len(in_flight), 1)

        # Cooldown check: a rider repositioned at t=10 cannot reposition again at t=15.
        twin.env.run(until=15.0)
        moved_rider = next((r for r in twin.riders if r.repositioning_count > 0), None)
        if moved_rider is not None:
            prior_count = moved_rider.repositioning_count
            twin._schedule_repositioning_step(cfg)
            self.assertEqual(moved_rider.repositioning_count, prior_count)

    def test_08_demand_fingerprint_identical_with_repositioning_enabled(self) -> None:
        config = SimulationConfig(duration_minutes=90, seed=42, arrival_rate_per_hour=36)
        twin_off = DigitalTwin(config)
        inv_off = {s.id: dict(s.inventory) for s in twin_off.stores}
        res_off = twin_off.run()

        twin_on = DigitalTwin(
            config,
            repositioning=RepositioningConfig(enabled=True),
        )
        inv_on = {s.id: dict(s.inventory) for s in twin_on.stores}
        res_on = twin_on.run()

        self.assertEqual(
            _scenario_fingerprint(res_off, inv_off),
            _scenario_fingerprint(res_on, inv_on),
        )

    def test_09_repositioning_distance_matches_events_and_separate_from_delivery(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            check_interval_minutes=2.0,
            min_observations=1,
            min_eta_improvement_minutes=0.5,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=42, arrival_rate_per_hour=36),
            repositioning=cfg,
        )
        snapshots: list[dict] = []
        result = twin.run(
            snapshot_observer=lambda payload: snapshots.append(json.loads(payload)),
            snapshot_interval_minutes=2.0,
        )
        repositioned_events = [
            e for e in result.events
            if e.entity_type == "rider" and e.event_type == "repositioned"
        ]
        event_dist = sum(
            float(re.search(r"distance_km=([0-9.]+)", e.details).group(1))
            for e in repositioned_events
        )
        rider_repo_dist = sum(r.repositioning_distance_km for r in result.riders)
        self.assertAlmostEqual(rider_repo_dist, event_dist, places=3)
        self.assertEqual(
            sum(r.repositioning_count for r in result.riders),
            len(repositioned_events),
        )
        # Delivery distance and busy minutes remain separate.
        self.assertAlmostEqual(
            sum(r.distance_travelled_km for r in result.riders),
            result.dispatch_metrics.total_distance_km,
            places=3,
        )
        # Verify snapshot validation accepts REPOSITIONING state if captured.
        for snap in snapshots:
            for rider_payload in snap["riders"]:
                SimulationRiderSnapshot.model_validate(rider_payload)

    def test_10_order_counts_and_delivery_metrics_internally_consistent(self) -> None:
        result = DigitalTwin(
            SimulationConfig(duration_minutes=120, seed=42, arrival_rate_per_hour=36),
            repositioning=RepositioningConfig(enabled=True),
        ).run()
        summary = result.summary()
        self.assertEqual(sum(summary["order_counts"].values()), summary["generated_orders"])
        self.assertEqual(
            summary["deliveries_completed"],
            summary["order_counts"]["delivered"],
        )
        self.assertEqual(
            summary["dispatch"]["completed_orders"],
            summary["deliveries_completed"],
        )
        self.assertIn("repositioning", summary)
