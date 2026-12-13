import json
import unittest

from app.benchmarking.joint_store_rider_benchmark import (
    METRICS_TO_COMPARE,
    POLICY_NAMES,
    run_joint_store_rider_benchmark,
)
from app.simulation.engine import SimulationConfig


class JointStoreRiderBenchmarkTests(unittest.TestCase):
    def test_paired_policy_runs_share_scenarios_and_report_required_metrics(self) -> None:
        report = run_joint_store_rider_benchmark(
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

        self.assertEqual(
            report["scenario_fairness"]["matched_seed_triplets"],
            4,
        )
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])
        self.assertEqual(set(report["scenarios"]), {"normal", "higher_load"})
        for scenario in report["scenarios"].values():
            self.assertEqual(len(scenario["per_seed"]), 2)
            for result in scenario["per_seed"]:
                self.assertEqual(set(result["policies"]), set(POLICY_NAMES))
                self.assertEqual(
                    len(set(result["scenario_fingerprints"].values())),
                    1,
                )
                self.assertEqual(
                    set(result["scenario_fingerprints"]),
                    set(POLICY_NAMES),
                )
                for policy_metrics in result["policies"].values():
                    self.assertTrue(
                        set(METRICS_TO_COMPARE).issubset(policy_metrics)
                    )
                    self.assertEqual(
                        policy_metrics["completed_orders"]
                        + policy_metrics["unfinished_orders"],
                        policy_metrics["generated_orders"],
                    )
                    self.assertGreaterEqual(
                        policy_metrics["dispatch_decision_latency_ms"],
                        0,
                    )
                    self.assertGreaterEqual(
                        policy_metrics["store_selection_decision_latency_ms"],
                        0,
                    )
                baseline = result["policies"]["baseline"]
                inventory_aware = result["policies"]["inventory_aware"]
                self.assertEqual(
                    result["pairwise_differences"][
                        "baseline_minus_inventory_aware"
                    ]["average_delivery_time_minutes"],
                    round(
                        baseline["average_delivery_time_minutes"]
                        - inventory_aware["average_delivery_time_minutes"],
                        6,
                    ),
                )
            for metric in (
                "average_delivery_time_minutes",
                "sla_achievement_rate",
                "average_delivery_distance_km",
            ):
                self.assertEqual(
                    scenario["aggregate"]["wins_by_seed"][metric][
                        "evaluated_seed_count"
                    ],
                    2,
                )
        json.dumps(report)


if __name__ == "__main__":
    unittest.main()
