import unittest
from statistics import mean, median, pstdev

from app.benchmarking.policy_comparison_experiment import (
    METRIC_DIRECTIONS,
    run_policy_comparison_experiment,
)
from app.simulation.engine import SimulationConfig


class PolicyComparisonExperimentTests(unittest.TestCase):
    def test_reproducibility_and_paired_fingerprints(self) -> None:
        config = SimulationConfig(
            duration_minutes=45,
            seed=1,
            arrival_rate_per_hour=36,
        )
        first = run_policy_comparison_experiment(config=config, seeds=(1, 2, 3), sla_minutes=30)
        second = run_policy_comparison_experiment(config=config, seeds=(1, 2, 3), sla_minutes=30)

        self.assertEqual(first["aggregate"], second["aggregate"])
        self.assertEqual(first["win_tie_loss_vs_baseline"], second["win_tie_loss_vs_baseline"])
        self.assertEqual([entry["seed"] for entry in first["per_seed"]], [1, 2, 3])
        for entry in first["per_seed"]:
            self.assertEqual(len(entry["demand_fingerprint"]), 64)
            fps = {
                entry["results"][policy]["demand_fingerprint"]
                for policy in first["policies"]
            }
            self.assertEqual(fps, {entry["demand_fingerprint"]})

    def test_aggregate_statistics_and_win_tie_loss_match_per_seed(self) -> None:
        config = SimulationConfig(
            duration_minutes=60,
            seed=1,
            arrival_rate_per_hour=36,
        )
        seeds = (5, 11, 17, 23)
        report = run_policy_comparison_experiment(config=config, seeds=seeds, sla_minutes=30)

        for policy_name in report["policies"]:
            for metric_name in METRIC_DIRECTIONS:
                values = [
                    entry["results"][policy_name]["metrics"][metric_name]
                    for entry in report["per_seed"]
                    if entry["results"][policy_name]["metrics"][metric_name] is not None
                ]
                agg = report["aggregate"][policy_name][metric_name]
                self.assertEqual(agg["count"], len(values))
                if values:
                    self.assertAlmostEqual(agg["mean"], mean(values), places=5)
                    self.assertAlmostEqual(agg["median"], median(values), places=5)
                    self.assertAlmostEqual(agg["stddev"], pstdev(values), places=5)

        for metric_name, direction in METRIC_DIRECTIONS.items():
            wtl_section = report["win_tie_loss_vs_baseline"][metric_name]
            self.assertEqual(wtl_section["direction"], direction)
            for policy_name in report["policies"]:
                stats = wtl_section["vs_baseline"][policy_name]
                if direction == "neutral":
                    self.assertIsNone(stats["wins"])
                    self.assertIsNone(stats["losses"])
                    self.assertEqual(
                        stats["higher_than_baseline"] + stats["ties"] + stats["lower_than_baseline"],
                        stats["evaluated_seeds"],
                    )
                else:
                    self.assertEqual(
                        stats["wins"] + stats["ties"] + stats["losses"],
                        stats["evaluated_seeds"],
                    )

    def test_empty_deliveries_and_zero_denominators_handled_safely(self) -> None:
        config = SimulationConfig(
            duration_minutes=20,
            seed=1,
            arrival_rate_per_hour=0,
        )
        report = run_policy_comparison_experiment(config=config, seeds=(1, 2), sla_minutes=30)
        for policy_name in report["policies"]:
            avg_deliv = report["aggregate"][policy_name]["average_delivery_time_minutes"]
            self.assertEqual(avg_deliv["count"], 0)
            self.assertIsNone(avg_deliv["mean"])
            self.assertIsNone(avg_deliv["median"])
            self.assertIsNone(avg_deliv["stddev"])

            cv = report["aggregate"][policy_name]["rider_busy_time_coefficient_of_variation"]
            self.assertEqual(cv["count"], 0)
            self.assertIsNone(cv["mean"])

        wtl = report["win_tie_loss_vs_baseline"]["average_delivery_time_minutes"]["vs_baseline"]["adaptive"]
        self.assertEqual(wtl["evaluated_seeds"], 0)
        self.assertEqual(wtl["wins"], 0)
        self.assertEqual(wtl["ties"], 0)
        self.assertEqual(wtl["losses"], 0)
