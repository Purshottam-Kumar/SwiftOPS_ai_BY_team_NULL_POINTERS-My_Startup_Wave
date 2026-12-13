import json
import unittest
from dataclasses import replace

from app.benchmarking.fairness_aware_dispatcher_benchmark import DEFAULT_CONFIG
from app.benchmarking.fairness_threshold_holdout import (
    DEFAULT_DEVELOPMENT_ARTIFACT,
    HOLDOUT_THRESHOLD_MINUTES,
    run_fairness_threshold_holdout_validation,
)


class FairnessThresholdHoldoutTests(unittest.TestCase):
    def test_holdout_pairs_results_and_compares_against_development_data(self) -> None:
        report = run_fairness_threshold_holdout_validation(seeds=(31,))

        self.assertEqual(report["experiment"], "holdout_validation")
        self.assertEqual(report["threshold_minutes"], HOLDOUT_THRESHOLD_MINUTES)
        self.assertEqual(
            report["threshold_selection_source"]["holdout_seeds_used_for_retuning"],
            False,
        )
        self.assertEqual(
            report["scenario_fairness"]["paired_fingerprint_checks"],
            2,
        )
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])
        self.assertEqual(
            report["development_reference"]["artifact"],
            DEFAULT_DEVELOPMENT_ARTIFACT.name,
        )

        for scenario in report["scenarios"].values():
            seed_result = scenario["per_seed"][0]
            self.assertEqual(seed_result["seed"], 31)
            self.assertEqual(
                seed_result["baseline"]["scenario_fingerprint"],
                seed_result["fairness_aware"]["scenario_fingerprint"],
            )
            for policy in ("baseline", "fairness_aware"):
                distribution = seed_result[policy]["metrics"][
                    "rider_busy_time_distribution"
                ]
                self.assertEqual(
                    set(distribution),
                    {"minimum", "median", "maximum"},
                )
                self.assertTrue(
                    seed_result[policy]["rider_busy_minutes_by_rider"]
                )
            for counts in scenario["aggregate"]["per_seed_win_tie_loss"].values():
                self.assertEqual(
                    counts["baseline_wins"]
                    + counts["fairness_aware_wins"]
                    + counts["ties"]
                    + counts["not_comparable"],
                    1,
                )
            self.assertIn(
                "fairness_effect",
                scenario["aggregate"]["development_comparison"],
            )
        json.dumps(report)

    def test_rejects_development_seed_in_holdout(self) -> None:
        with self.assertRaises(ValueError):
            run_fairness_threshold_holdout_validation(seeds=(30,))

    def test_rejects_development_artifact_with_different_configuration(self) -> None:
        with self.assertRaisesRegex(ValueError, "duration_minutes"):
            run_fairness_threshold_holdout_validation(
                config=replace(DEFAULT_CONFIG, duration_minutes=120),
                seeds=(31,),
            )


if __name__ == "__main__":
    unittest.main()
