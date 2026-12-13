import unittest

from app.benchmarking.policy_comparison import (
    COMPARED_NUMERIC_METRICS,
    SUPPORTED_COMPARISON_POLICIES,
    compare_dispatch_policies,
)
from app.simulation.engine import SimulationConfig


class PolicyComparisonTests(unittest.TestCase):
    def test_same_policy_and_seed_produce_identical_results(self) -> None:
        config = SimulationConfig(
            duration_minutes=60,
            seed=17,
            arrival_rate_per_hour=36,
        )
        first = compare_dispatch_policies(config, policies=("baseline", "adaptive"), sla_minutes=25)
        second = compare_dispatch_policies(config, policies=("baseline", "adaptive"), sla_minutes=25)

        self.assertEqual(first["demand_fingerprint"], second["demand_fingerprint"])
        for policy_name in ("baseline", "adaptive"):
            first_metrics = dict(first["results"][policy_name]["metrics"])
            second_metrics = dict(second["results"][policy_name]["metrics"])
            first_metrics.pop("dispatch_decision_latency_ms", None)
            second_metrics.pop("dispatch_decision_latency_ms", None)
            self.assertEqual(first_metrics, second_metrics)

    def test_all_policies_receive_identical_initial_conditions_and_fingerprints(self) -> None:
        config = SimulationConfig(
            duration_minutes=90,
            seed=42,
            arrival_rate_per_hour=40,
        )
        report = compare_dispatch_policies(config, policies=SUPPORTED_COMPARISON_POLICIES)

        self.assertEqual(report["policies"], list(SUPPORTED_COMPARISON_POLICIES))
        self.assertEqual(len(report["demand_fingerprint"]), 64)
        fingerprints = {
            report["results"][policy]["demand_fingerprint"]
            for policy in SUPPORTED_COMPARISON_POLICIES
        }
        self.assertEqual(fingerprints, {report["demand_fingerprint"]})

        generated_counts = {
            report["results"][policy]["metrics"]["generated_orders"]
            for policy in SUPPORTED_COMPARISON_POLICIES
        }
        self.assertEqual(len(generated_counts), 1)

    def test_policy_comparisons_return_correct_metric_differences(self) -> None:
        config = SimulationConfig(
            duration_minutes=90,
            seed=42,
            arrival_rate_per_hour=48,
        )
        report = compare_dispatch_policies(config, policies=SUPPORTED_COMPARISON_POLICIES)
        baseline_metrics = report["results"]["baseline"]["metrics"]
        diffs = report["differences_vs_baseline"]
        self.assertIsNotNone(diffs)

        for metric_name in COMPARED_NUMERIC_METRICS:
            self.assertEqual(diffs["baseline"][metric_name]["absolute_diff"], 0.0)

        for policy_name in ("fairness_aware", "adaptive", "joint_store_rider"):
            candidate_metrics = report["results"][policy_name]["metrics"]
            for metric_name in COMPARED_NUMERIC_METRICS:
                base_val = baseline_metrics[metric_name]
                cand_val = candidate_metrics[metric_name]
                entry = diffs[policy_name][metric_name]
                if base_val is None or cand_val is None:
                    self.assertIsNone(entry["absolute_diff"])
                    self.assertIsNone(entry["percentage_diff"])
                else:
                    expected_abs = round(float(cand_val - base_val), 6)
                    self.assertAlmostEqual(entry["absolute_diff"], expected_abs, places=5)
                    if base_val == 0:
                        self.assertIsNone(entry["percentage_diff"])
                    else:
                        expected_pct = round((cand_val - base_val) / abs(base_val) * 100, 4)
                        self.assertAlmostEqual(entry["percentage_diff"], expected_pct, places=4)

    def test_zero_completion_and_empty_delivery_cases_are_handled_safely(self) -> None:
        empty_config = SimulationConfig(
            duration_minutes=30,
            seed=7,
            arrival_rate_per_hour=0,
        )
        report = compare_dispatch_policies(empty_config, policies=SUPPORTED_COMPARISON_POLICIES)
        for policy_name in SUPPORTED_COMPARISON_POLICIES:
            metrics = report["results"][policy_name]["metrics"]
            self.assertEqual(metrics["generated_orders"], 0)
            self.assertEqual(metrics["completed_orders"], 0)
            self.assertEqual(metrics["unfinished_orders"], 0)
            self.assertIsNone(metrics["average_delivery_time_minutes"])
            self.assertIsNone(metrics["p95_delivery_time_minutes"])
            self.assertIsNone(metrics["sla_achievement_rate"])
            self.assertEqual(metrics["total_delivery_distance_km"], 0.0)
            self.assertEqual(metrics["rider_utilization"], 0.0)
            self.assertEqual(metrics["rider_busy_time_stddev_minutes"], 0.0)
            self.assertIsNone(metrics["rider_busy_time_coefficient_of_variation"])

            diff_entry = report["differences_vs_baseline"][policy_name]
            self.assertIsNone(diff_entry["average_delivery_time_minutes"]["absolute_diff"])
            self.assertIsNone(diff_entry["completed_orders"]["percentage_diff"])

    def test_validation_rejects_invalid_policies_and_sla(self) -> None:
        config = SimulationConfig(duration_minutes=30, seed=1)
        with self.assertRaises(ValueError):
            compare_dispatch_policies(config, policies=())
        with self.assertRaises(ValueError):
            compare_dispatch_policies(config, policies=("baseline", "baseline"))
        with self.assertRaises(ValueError):
            compare_dispatch_policies(config, policies=("unknown",))
        with self.assertRaises(ValueError):
            compare_dispatch_policies(config, policies=("baseline",), sla_minutes=0)
