import json
import unittest

from app.benchmarking.fairness_aware_dispatcher_benchmark import (
    METRIC_DIRECTIONS,
    POLICY_NAMES,
    run_fairness_aware_dispatcher_benchmark,
    _ObservedDispatchPolicy,
)
from app.optimization.baseline import BaselineDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation import DigitalTwin, SimulationConfig


class FairnessAwareDispatcherBenchmarkTests(unittest.TestCase):
    def test_paired_runs_verify_scenarios_and_report_required_metrics(self) -> None:
        report = run_fairness_aware_dispatcher_benchmark(
            config=SimulationConfig(
                duration_minutes=45,
                seed=1,
                arrival_rate_per_hour=24,
                pickers_per_store=2,
                rider_speed_kmph=18,
            ),
            seeds=(3, 5),
            higher_load_arrival_rate_per_hour=48,
        )

        self.assertEqual(report["scenario_fairness"]["matched_seed_pairs"], 4)
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])
        self.assertEqual(set(report["scenarios"]), {"normal", "higher_load"})
        for scenario in report["scenarios"].values():
            self.assertEqual(len(scenario["per_seed"]), 2)
            self.assertEqual(
                set(scenario["aggregate"]["policies"]),
                set(POLICY_NAMES),
            )
            for result in scenario["per_seed"]:
                self.assertEqual(
                    result["baseline"]["completed_orders"]
                    + result["baseline"]["unfinished_orders"],
                    result["baseline"]["generated_orders"],
                )
                self.assertTrue(result["scenario_fingerprint"])
                self.assertIsNotNone(
                    result["baseline"]["average_pickup_eta_minutes"]
                )
                self.assertGreaterEqual(
                    result["fairness_aware"]["rider_busy_time_stddev_minutes"],
                    0,
                )
            for metric, counts in scenario["aggregate"][
                "win_tie_loss_by_seed"
            ].items():
                self.assertEqual(
                    counts["baseline_wins"]
                    + counts["fairness_aware_wins"]
                    + counts["ties"]
                    + counts["not_comparable"],
                    2,
                    metric,
                )
        self.assertIn(
            "rider_busy_time_coefficient_of_variation",
            report["metric_groups"]["workload_fairness"],
        )
        self.assertIn(
            "average_delivery_time_minutes",
            report["metric_groups"]["delivery_performance"],
        )
        self.assertEqual(set(METRIC_DIRECTIONS), set(report["scenarios"]["normal"]["per_seed"][0]["fairness_aware_minus_baseline"]))
        json.dumps(report)

    def test_observation_wrapper_preserves_baseline_simulation_output(self) -> None:
        config = SimulationConfig(
            duration_minutes=45,
            seed=23,
            arrival_rate_per_hour=48,
        )
        baseline_result = DigitalTwin(
            config,
            dispatch_policy=BaselineDispatcher(),
            store_selection_policy=BaselineRandomStorePolicy(),
        ).run()
        observed_result = DigitalTwin(
            config,
            dispatch_policy=_ObservedDispatchPolicy(BaselineDispatcher()),
            store_selection_policy=BaselineRandomStorePolicy(),
        ).run()

        self.assertEqual(baseline_result.to_dict(), observed_result.to_dict())


if __name__ == "__main__":
    unittest.main()
