import unittest

from app.benchmarking.dynamic_rider_disruption_experiment import (
    _ManagedRiderPool,
    _RiderDisruption,
    run_dynamic_rider_disruption_experiment,
)
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import RiderStatus


class DynamicRiderDisruptionTests(unittest.TestCase):
    def test_disruption_window_must_end_before_simulation_cutoff(self) -> None:
        with self.assertRaisesRegex(ValueError, "before the simulation cutoff"):
            run_dynamic_rider_disruption_experiment(
                config=SimulationConfig(duration_minutes=60),
                seeds=(1,),
                start_times_minutes=(30.0,),
                disruption_duration_minutes=30.0,
            )

    def test_busy_rider_returns_only_after_safe_disruption_boundary(self) -> None:
        for duration, delivery_end, expected_return in (
            (2.0, 2.5, 3.0),
            (1.0, 2.5, 2.5),
        ):
            with self.subTest(duration=duration):
                twin = DigitalTwin(SimulationConfig(duration_minutes=5))
                rider = twin.riders[0]
                disruption = _RiderDisruption(
                    rider_id=rider.id,
                    requested_start_minutes=1.0,
                    duration_minutes=duration,
                    affected_fraction=0.2,
                )
                pool = _ManagedRiderPool(
                    twin,
                    twin.riders,
                    (disruption,),
                )
                twin._available_riders = pool
                pool.remove(rider)
                rider.status = RiderStatus.DELIVERING
                rider.active_order_id = "ORD-ACTIVE"

                def complete_existing_delivery():
                    yield twin.env.timeout(delivery_end)
                    rider.active_order_id = None
                    rider.status = RiderStatus.AVAILABLE
                    pool.append(rider)

                twin.env.process(complete_existing_delivery())
                twin.env.run(until=4.0)

                transitions = [
                    item
                    for item in pool.transitions
                    if item.get("rider_id") == rider.id
                ]
                start = next(
                    item
                    for item in transitions
                    if item["event"] == "disruption_started_while_busy"
                )
                returned = next(
                    item
                    for item in transitions
                    if item["event"]
                    in {
                        "returned_to_available_fleet",
                        "returned_after_active_delivery",
                    }
                )
                self.assertEqual(start["time_minutes"], 1.0)
                self.assertEqual(start["active_order_id"], "ORD-ACTIVE")
                self.assertEqual(returned["time_minutes"], expected_return)
                self.assertIn(rider, pool)

    def test_paired_runs_enforce_schedule_and_record_dispatch_availability(self) -> None:
        report = run_dynamic_rider_disruption_experiment(
            config=SimulationConfig(
                duration_minutes=240,
                seed=1,
                arrival_rate_per_hour=24,
                pickers_per_store=2,
                rider_speed_kmph=18,
            ),
            seeds=(11, 12),
            start_times_minutes=(30.0,),
        )

        scenario = report["scenarios"]["higher_load"]
        condition = scenario["start_times"]["30.0"]["fractions"]["20%"]
        self.assertEqual(len(condition["per_seed"]), 2)
        for seed_result in condition["per_seed"]:
            self.assertEqual(
                seed_result["baseline"]["scenario_fingerprint"],
                seed_result["fairness_aware"]["scenario_fingerprint"],
            )
            self.assertEqual(
                seed_result["baseline"]["disruption_fingerprint"],
                seed_result["fairness_aware"]["disruption_fingerprint"],
            )
            self.assertEqual(
                len(seed_result["baseline"]["disruption_schedule"]),
                6,
            )

            for policy in ("baseline", "fairness_aware"):
                result = seed_result[policy]
                disruptions = {
                    item["rider_id"]: item
                    for item in result["disruption_schedule"]
                }
                self.assertTrue(result["availability_transitions"])
                self.assertTrue(result["dispatch_decisions"])
                self.assertEqual(
                    len(result["dispatch_decisions"]),
                    result["metrics"]["dispatch_decision_count"],
                )
                for decision in result["dispatch_decisions"]:
                    disruption = disruptions.get(decision["selected_rider_id"])
                    if disruption is not None:
                        self.assertFalse(
                            disruption["requested_start_minutes"]
                            <= decision["time_minutes"]
                            < disruption["scheduled_end_minutes"]
                        )


if __name__ == "__main__":
    unittest.main()
