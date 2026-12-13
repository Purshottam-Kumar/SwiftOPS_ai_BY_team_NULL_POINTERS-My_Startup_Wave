import hashlib
import json
import unittest

from app.optimization.baseline import BaselineDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation import (
    DigitalTwin,
    ManagedRiderPool,
    RiderDisruption,
    RiderDisruptionConfig,
    SimulationConfig,
    create_rider_disruptions,
    run_simulation,
    select_disrupted_rider_ids,
)
from app.simulation.engine import OrderLine, OrderState, OrderStatus, RiderStatus


class _ObservedPool(ManagedRiderPool):
    def _record_transition(self, rider, event, **details):
        details["rider_status"] = rider.status.value
        super()._record_transition(rider, event, **details)


class RiderAvailabilityTests(unittest.TestCase):
    def test_cohort_selection_is_deterministic_for_seed_and_rider_ids(self) -> None:
        rider_ids = tuple(f"R-{index + 1:03d}" for index in range(30))

        first = select_disrupted_rider_ids(rider_ids, 23, 0.2)
        second = select_disrupted_rider_ids(rider_ids, 23, 0.2)
        another_seed = select_disrupted_rider_ids(rider_ids, 24, 0.2)

        self.assertEqual(first, second)
        self.assertEqual(len(first), 6)
        self.assertNotEqual(first, another_seed)

        twin = DigitalTwin(SimulationConfig(seed=23))
        schedule = create_rider_disruptions(
            twin.riders,
            23,
            RiderDisruptionConfig(
                affected_fraction=0.2,
                start_minutes=10,
                duration_minutes=5,
            ),
        )
        self.assertEqual(tuple(item.rider_id for item in schedule), first)

    def test_idle_riders_leave_and_return_to_the_available_pool(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=10, arrival_rate_per_hour=0),
            rider_disruption=RiderDisruptionConfig(
                affected_fraction=0.2,
                start_minutes=2,
                duration_minutes=2,
            ),
        )
        pool = twin.rider_availability
        self.assertIsNotNone(pool)
        assert pool is not None
        disrupted_ids = set(pool.disruptions)

        twin.run()

        self.assertTrue(disrupted_ids.isdisjoint(pool.unavailable_rider_ids))
        self.assertTrue(disrupted_ids.isdisjoint(pool.return_pending_rider_ids))
        self.assertEqual(len(pool), len(twin.riders))
        for rider_id in disrupted_ids:
            transitions = [
                item for item in pool.transitions
                if item.get("rider_id") == rider_id
            ]
            self.assertEqual(
                [item["event"] for item in transitions],
                ["became_unavailable", "returned_to_available_fleet"],
            )
            self.assertEqual(
                [item["time_minutes"] for item in transitions],
                [2, 4],
            )

    def test_active_pickup_and_customer_travel_return_only_after_delivery(self) -> None:
        for state in (RiderStatus.TO_PICKUP, RiderStatus.DELIVERING):
            with self.subTest(state=state):
                twin = DigitalTwin(SimulationConfig(duration_minutes=6))
                rider = twin.riders[0]
                disruption = RiderDisruption(
                    rider_id=rider.id,
                    requested_start_minutes=1,
                    duration_minutes=1,
                    affected_fraction=0.2,
                )
                pool = _ObservedPool(
                    twin,
                    twin.riders,
                    (disruption,),
                )
                twin._available_riders = pool
                pool.remove(rider)
                rider.status = state
                rider.active_order_id = "ORD-ACTIVE"

                def complete_delivery():
                    yield twin.env.timeout(3)
                    self.assertEqual(rider.status, state)
                    self.assertEqual(rider.active_order_id, "ORD-ACTIVE")
                    rider.active_order_id = None
                    rider.status = RiderStatus.AVAILABLE
                    pool.append(rider)

                twin.env.process(complete_delivery())
                twin.env.run(until=5)

                transitions = [
                    item for item in pool.transitions
                    if item.get("rider_id") == rider.id
                ]
                start = next(
                    item for item in transitions
                    if item["event"] == "disruption_started_while_busy"
                )
                end = next(
                    item for item in transitions
                    if item["event"] == "disruption_window_ended_while_busy"
                )
                returns = [
                    item for item in transitions
                    if item["event"] == "returned_after_active_delivery"
                ]
                self.assertEqual(start["rider_status"], state.value)
                self.assertEqual(end["rider_status"], state.value)
                self.assertEqual(start["active_order_id"], "ORD-ACTIVE")
                self.assertEqual(end["active_order_id"], "ORD-ACTIVE")
                self.assertEqual(len(returns), 1)
                self.assertEqual(returns[0]["time_minutes"], 3)
                self.assertIn(rider, pool)
                self.assertEqual(pool.count(rider), 1)
                self.assertFalse(pool.unavailable_rider_ids)
                self.assertFalse(pool.return_pending_rider_ids)

    def test_waiting_order_is_assigned_only_after_fleet_returns(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=20,
                seed=31,
                arrival_rate_per_hour=0,
            ),
            dispatch_policy=BaselineDispatcher(),
            store_selection_policy=BaselineRandomStorePolicy(),
            rider_disruption=RiderDisruptionConfig(
                affected_fraction=1,
                start_minutes=1,
                duration_minutes=2,
            ),
        )
        store = twin.stores[0]
        store.inventory["SKU-001"] = 10
        order = OrderState(
            id="ORD-WAITING",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))

        result = twin.run()

        assignments = result.dispatch_metrics.assignments
        self.assertEqual(len(assignments), 1)
        self.assertGreaterEqual(assignments[0].time_minutes, 3)
        self.assertEqual(
            [
                event.time_minutes
                for event in result.events
                if event.entity_type == "rider_availability"
                and event.event_type == "became_unavailable"
            ],
            [1] * len(twin.riders),
        )
        self.assertTrue(
            all(
                assignment.time_minutes >= 3
                for assignment in assignments
            )
        )
        self.assertEqual(
            order.assigned_rider_id,
            assignments[0].rider_id,
        )

    def test_snapshot_distinguishes_active_outage_from_deferred_return(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=6, arrival_rate_per_hour=0),
            rider_disruption=RiderDisruptionConfig(
                affected_fraction=0.2,
                start_minutes=1,
                duration_minutes=1,
            ),
        )
        pool = twin.rider_availability
        self.assertIsNotNone(pool)
        assert pool is not None
        rider = next(
            candidate for candidate in twin.riders
            if candidate.id in pool.disruptions
        )
        disruption = pool.disruptions[rider.id]
        destination = (
            rider.position[0] + 0.01,
            rider.position[1] + 0.01,
        )
        rider.status = RiderStatus.DELIVERING
        rider.active_order_id = "ORD-ACTIVE"
        rider.travel_leg_origin = rider.position
        rider.travel_leg_destination = destination
        rider.travel_leg_started_at_minutes = 0
        pool.remove(rider)
        snapshots: list[dict[str, object]] = []

        def finish_active_delivery():
            yield twin.env.timeout(4)
            rider.position = destination
            rider.active_order_id = None
            rider.status = RiderStatus.AVAILABLE
            rider.travel_leg_origin = None
            rider.travel_leg_destination = None
            rider.travel_leg_started_at_minutes = None
            pool.append(rider)

        twin.env.process(finish_active_delivery())
        twin.run(
            snapshot_observer=snapshots.append,
            snapshot_interval_minutes=1,
        )

        frames = [json.loads(snapshot) for snapshot in snapshots]
        at_start = next(frame for frame in frames if frame["simulation_time_minutes"] == 1)
        at_scheduled_end = next(
            frame for frame in frames
            if frame["simulation_time_minutes"] == disruption.scheduled_end_minutes
        )
        at_cutoff = frames[-1]
        riders_at_start = {rider_data["id"]: rider_data for rider_data in at_start["riders"]}
        riders_at_end = {
            rider_data["id"]: rider_data
            for rider_data in at_scheduled_end["riders"]
        }
        riders_at_cutoff = {rider_data["id"]: rider_data for rider_data in at_cutoff["riders"]}

        self.assertTrue(riders_at_start[rider.id]["outage_active"])
        self.assertFalse(riders_at_start[rider.id]["return_pending"])
        self.assertEqual(riders_at_start[rider.id]["state"], "delivering")
        self.assertEqual(
            riders_at_start[rider.id]["scheduled_return_time_minutes"],
            disruption.scheduled_end_minutes,
        )
        self.assertFalse(riders_at_end[rider.id]["outage_active"])
        self.assertTrue(riders_at_end[rider.id]["return_pending"])
        self.assertEqual(riders_at_end[rider.id]["state"], "delivering")
        self.assertTrue(riders_at_cutoff[rider.id]["available"])
        self.assertFalse(riders_at_cutoff[rider.id]["return_pending"])
        self.assertIsNone(
            riders_at_cutoff[rider.id]["scheduled_return_time_minutes"]
        )

    def test_no_disruption_preserves_seeded_simulation_result(self) -> None:
        config = SimulationConfig(
            duration_minutes=60,
            seed=19,
            arrival_rate_per_hour=48,
        )
        expected_fingerprint = (
            "422485e25d8028c4e0c64a039aeb058a6f3bddbd1940b0355d077bf79d66c795"
        )

        default_result = run_simulation(config).to_dict()
        explicit_none_result = DigitalTwin(
            config,
            rider_disruption=None,
        ).run().to_dict()
        fingerprint = hashlib.sha256(
            json.dumps(
                default_result,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        self.assertEqual(fingerprint, expected_fingerprint)
        self.assertEqual(default_result, explicit_none_result)


if __name__ == "__main__":
    unittest.main()
