import unittest

from app.benchmarking.policy_comparison import compare_dispatch_policies
from app.benchmarking.policy_comparison_scenarios import (
    DEFAULT_DISRUPTION,
    DEFAULT_SCENARIOS,
    run_multi_scenario_policy_comparison,
)
from app.simulation.engine import SimulationConfig
from app.simulation.rider_availability import RiderDisruptionConfig


class PolicyComparisonScenariosTests(unittest.TestCase):
    def test_default_scenarios_match_expected_operating_conditions(self) -> None:
        by_name = {item.name: item for item in DEFAULT_SCENARIOS}
        self.assertEqual(
            list(by_name.keys()),
            ["normal_load", "high_load", "rider_disruption", "combined_stress"],
        )
        self.assertEqual(by_name["normal_load"].arrival_rate_per_hour, 24.0)
        self.assertIsNone(by_name["normal_load"].rider_disruption)
        self.assertEqual(by_name["high_load"].arrival_rate_per_hour, 36.0)
        self.assertIsNone(by_name["high_load"].rider_disruption)
        self.assertEqual(by_name["rider_disruption"].arrival_rate_per_hour, 24.0)
        self.assertEqual(by_name["rider_disruption"].rider_disruption, DEFAULT_DISRUPTION)
        self.assertEqual(by_name["combined_stress"].arrival_rate_per_hour, 36.0)
        self.assertEqual(by_name["combined_stress"].rider_disruption, DEFAULT_DISRUPTION)

    def test_reproducibility_paired_fingerprints_and_aggregation(self) -> None:
        base_config = SimulationConfig(duration_minutes=120, seed=1)
        disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=30.0,
            duration_minutes=20.0,
        )
        scenarios = tuple(
            type(item)(
                name=item.name,
                arrival_rate_per_hour=item.arrival_rate_per_hour,
                rider_disruption=disruption if item.rider_disruption else None,
            )
            for item in DEFAULT_SCENARIOS
        )

        first = run_multi_scenario_policy_comparison(
            base_config=base_config,
            scenarios=scenarios,
            seeds=(1, 2),
        )
        second = run_multi_scenario_policy_comparison(
            base_config=base_config,
            scenarios=scenarios,
            seeds=(1, 2),
        )

        for name in first["scenario_order"]:
            self.assertEqual(
                first["scenarios"][name]["aggregate"],
                second["scenarios"][name]["aggregate"],
            )
            self.assertEqual(
                first["scenarios"][name]["win_tie_loss_vs_baseline"],
                second["scenarios"][name]["win_tie_loss_vs_baseline"],
            )
            for seed_entry in first["scenarios"][name]["per_seed"]:
                fps = {
                    seed_entry["results"][policy]["demand_fingerprint"]
                    for policy in first["policies"]
                }
                self.assertEqual(fps, {seed_entry["demand_fingerprint"]})

        # Normal load and rider disruption share the exact same demand fingerprints per seed.
        self.assertEqual(
            [e["demand_fingerprint"] for e in first["scenarios"]["normal_load"]["per_seed"]],
            [e["demand_fingerprint"] for e in first["scenarios"]["rider_disruption"]["per_seed"]],
        )

    def test_disruption_cohort_and_invalid_window_handling(self) -> None:
        config = SimulationConfig(duration_minutes=60, seed=7, arrival_rate_per_hour=24)
        valid_disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=10.0,
            duration_minutes=20.0,
        )
        result = compare_dispatch_policies(
            config,
            rider_disruption=valid_disruption,
        )
        self.assertEqual(len(result["results"]), 4)

        invalid_disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=45.0,
            duration_minutes=15.0,
        )
        with self.assertRaises(ValueError):
            compare_dispatch_policies(config, rider_disruption=invalid_disruption)
