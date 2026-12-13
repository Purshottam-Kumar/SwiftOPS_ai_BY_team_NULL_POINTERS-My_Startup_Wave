import json
import unittest

from app.benchmarking.rider_availability_stress_test import (
    AVAILABILITY_FRACTIONS,
    _deterministic_eligible_rider_ids,
    run_rider_availability_stress_test,
)
from app.simulation import SimulationConfig


class RiderAvailabilityStressTestTests(unittest.TestCase):
    def test_availability_schedule_is_repeatable_and_nested(self) -> None:
        rider_ids = tuple(f"R-{index:03d}" for index in range(1, 31))
        available_100 = set(
            _deterministic_eligible_rider_ids(rider_ids, 17, 1.0)
        )
        available_80 = set(
            _deterministic_eligible_rider_ids(rider_ids, 17, 0.8)
        )
        available_60 = set(
            _deterministic_eligible_rider_ids(rider_ids, 17, 0.6)
        )
        available_80_repeat = set(
            _deterministic_eligible_rider_ids(rider_ids, 17, 0.8)
        )

        self.assertEqual(available_80, available_80_repeat)
        self.assertEqual(len(available_100), 30)
        self.assertEqual(len(available_80), 24)
        self.assertEqual(len(available_60), 18)
        self.assertLessEqual(available_60, available_80)
        self.assertLessEqual(available_80, available_100)

    def test_paired_conditions_exclude_unavailable_riders_and_record_availability(self) -> None:
        report = run_rider_availability_stress_test(
            config=SimulationConfig(
                duration_minutes=60,
                seed=1,
                arrival_rate_per_hour=24,
                pickers_per_store=2,
                rider_speed_kmph=18,
            ),
            seeds=(7,),
        )

        self.assertEqual(
            report["configuration"]["availability_fractions"],
            list(AVAILABILITY_FRACTIONS),
        )
        self.assertEqual(
            report["scenario_fairness"]["paired_fingerprint_checks"],
            2 * len(AVAILABILITY_FRACTIONS),
        )
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])

        for scenario in report["scenarios"].values():
            conditions = scenario["availability_conditions"]
            for fraction in AVAILABILITY_FRACTIONS:
                condition = conditions[f"{fraction:.0%}"]
                expected_eligible = round(30 * fraction)
                self.assertEqual(condition["eligible_rider_count"], expected_eligible)
                seed_result = condition["per_seed"][0]
                baseline = seed_result["baseline"]
                fairness = seed_result["fairness_aware"]
                self.assertEqual(
                    baseline["eligible_rider_ids"],
                    fairness["eligible_rider_ids"],
                )
                self.assertEqual(
                    baseline["paired_scenario_fingerprint"],
                    fairness["paired_scenario_fingerprint"],
                )
                for result in (baseline, fairness):
                    self.assertEqual(result["unavailable_rider_assignment_count"], 0)
                    self.assertTrue(
                        set(result["assigned_rider_ids"])
                        <= set(result["eligible_rider_ids"])
                    )
                    timeline = result["available_rider_count_over_time"]
                    self.assertEqual(timeline[0]["available_rider_count"], expected_eligible)
                    self.assertTrue(
                        all(
                            0
                            <= point["available_rider_count"]
                            <= expected_eligible
                            for point in timeline
                        )
                    )
                    self.assertGreaterEqual(
                        result["metrics"]["available_rider_time_weighted_mean"],
                        0,
                    )
                for counts in condition["aggregate"]["per_seed_win_tie_loss"].values():
                    self.assertEqual(
                        counts["baseline_wins"]
                        + counts["fairness_aware_wins"]
                        + counts["ties"]
                        + counts["not_comparable"],
                        1,
                    )
        json.dumps(report)

    def test_rejects_duplicate_seeds(self) -> None:
        with self.assertRaises(ValueError):
            run_rider_availability_stress_test(
                config=SimulationConfig(duration_minutes=30),
                seeds=(4, 4),
            )


if __name__ == "__main__":
    unittest.main()
