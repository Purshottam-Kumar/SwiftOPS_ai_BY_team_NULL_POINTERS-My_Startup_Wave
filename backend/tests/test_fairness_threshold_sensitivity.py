import json
import unittest

from app.benchmarking.fairness_threshold_sensitivity import (
    DEFAULT_THRESHOLDS_MINUTES,
    run_fairness_threshold_sensitivity,
)
from app.simulation import SimulationConfig


class FairnessThresholdSensitivityTests(unittest.TestCase):
    def test_paired_results_include_workload_distributions_and_fingerprints(self) -> None:
        report = run_fairness_threshold_sensitivity(
            config=SimulationConfig(
                duration_minutes=45,
                seed=1,
                arrival_rate_per_hour=24,
                pickers_per_store=2,
                rider_speed_kmph=18,
            ),
            seeds=(3,),
        )

        self.assertEqual(
            report["configuration"]["pickup_eta_eligibility_bounds_minutes"],
            list(DEFAULT_THRESHOLDS_MINUTES),
        )
        self.assertEqual(
            report["scenario_fairness"]["matched_fingerprint_checks"],
            2 * len(DEFAULT_THRESHOLDS_MINUTES),
        )
        self.assertEqual(
            report["scenario_fairness"]["zero_bound_baseline_assignment_checks"],
            2,
        )
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])

        for scenario in report["scenarios"].values():
            seed_result = scenario["per_seed"][0]
            baseline_fingerprint = seed_result["baseline"]["scenario_fingerprint"]
            self.assertEqual(
                seed_result["scenario_fingerprint"],
                baseline_fingerprint,
            )
            for threshold in DEFAULT_THRESHOLDS_MINUTES:
                threshold_result = seed_result["thresholds"][str(threshold)]
                self.assertEqual(
                    threshold_result["scenario_fingerprint"],
                    baseline_fingerprint,
                )
                self.assertEqual(
                    set(threshold_result["metrics"]["rider_busy_time_distribution"]),
                    {"minimum", "median", "maximum"},
                )
                self.assertTrue(threshold_result["rider_busy_minutes_by_rider"])
            zero_bound = seed_result["thresholds"]["0.0"]
            self.assertTrue(zero_bound["assignment_trace_matches_baseline"])
            self.assertEqual(
                zero_bound["metrics_minus_baseline"][
                    "average_delivery_time_minutes"
                ],
                0,
            )
        json.dumps(report)

    def test_requires_zero_bound_for_baseline_equivalent_reference(self) -> None:
        with self.assertRaises(ValueError):
            run_fairness_threshold_sensitivity(
                config=SimulationConfig(duration_minutes=10),
                seeds=(1,),
                thresholds_minutes=(0.25, 1.0),
            )


if __name__ == "__main__":
    unittest.main()
