import unittest

from app.benchmarking.fleet_capacity_stress_experiment import (
    FleetStressScenario,
    run_fleet_capacity_stress_experiment,
)
from app.simulation.engine import DigitalTwin, SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig


class FleetCapacityStressTests(unittest.TestCase):
    def test_simulation_config_rider_count_validation_and_default(self) -> None:
        default_config = SimulationConfig()
        self.assertEqual(default_config.rider_count, 30)

        custom_config = SimulationConfig(rider_count=15)
        self.assertEqual(custom_config.rider_count, 15)

        for invalid in (0, -5, True, 15.5):
            with self.subTest(rider_count=invalid):
                with self.assertRaises(ValueError):
                    SimulationConfig(rider_count=invalid)  # type: ignore[arg-type]

    def test_deterministic_demand_is_preserved_across_fleet_sizes(self) -> None:
        orders_by_fleet = {}
        for count in (30, 20, 15):
            result = DigitalTwin(
                SimulationConfig(
                    duration_minutes=60,
                    seed=9,
                    arrival_rate_per_hour=36,
                    rider_count=count,
                )
            ).run()
            self.assertEqual(len(result.riders), count)
            orders_by_fleet[count] = [
                (o.id, o.created_at, o.customer_position, o.lines)
                for o in result.orders
            ]
        self.assertEqual(orders_by_fleet[30], orders_by_fleet[20])
        self.assertEqual(orders_by_fleet[30], orders_by_fleet[15])

    def test_utilization_denominator_uses_configured_rider_count(self) -> None:
        res_30 = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=42, arrival_rate_per_hour=24, rider_count=30)
        ).run()
        res_15 = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=42, arrival_rate_per_hour=24, rider_count=15)
        ).run()

        util_30 = res_30.dispatch_metrics.summary(
            60.0, [rider.id for rider in res_30.riders]
        )["fleet_utilization"]
        util_15 = res_15.dispatch_metrics.summary(
            60.0, [rider.id for rider in res_15.riders]
        )["fleet_utilization"]
        self.assertGreater(util_15, util_30)

    def test_reduced_fleet_disruption_and_paired_stress_runner(self) -> None:
        disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=15.0,
            duration_minutes=15.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=7, arrival_rate_per_hour=24, rider_count=15),
            rider_disruption=disruption,
        )
        self.assertIsNotNone(twin.rider_availability)
        self.assertEqual(len(twin.rider_availability.disruptions), 3)

        report = run_fleet_capacity_stress_experiment(
            scenarios=(
                FleetStressScenario("r15_rate36_out20", 15, 36.0, disruption),
            ),
            seeds=(1, 2),
            duration_minutes=60.0,
        )
        self.assertEqual(report["scenario_order"], ["r15_rate36_out20"])
        for entry in report["scenarios"]["r15_rate36_out20"]["per_seed"]:
            fps = {
                entry["results"][policy]["demand_fingerprint"]
                for policy in report["policies"]
            }
            self.assertEqual(fps, {entry["demand_fingerprint"]})
