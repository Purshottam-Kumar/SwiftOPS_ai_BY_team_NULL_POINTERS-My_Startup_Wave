import json
import unittest

from app.benchmarking.network_response_experiment import (
    run_network_response_experiment,
)
from app.simulation import SimulationConfig


class NetworkResponseExperimentTests(unittest.TestCase):
    def test_paired_scenarios_are_fair_and_include_seed_level_differences(self) -> None:
        report = run_network_response_experiment(
            config=SimulationConfig(
                duration_minutes=40,
                arrival_rate_per_hour=24,
            ),
            seeds=(3, 19),
            higher_load_arrival_rate_per_hour=48,
        )

        self.assertTrue(
            report["scenario_fairness"][
                "scenario_fingerprint_verified_for_every_policy_run"
            ]
        )
        for scenario in report["scenarios"].values():
            self.assertEqual(len(scenario["per_seed"]), 2)
            for run in scenario["per_seed"]:
                self.assertEqual(len(run["scenario_fingerprint"]), 64)
                self.assertEqual(
                    set(run["metrics_by_policy"]),
                    {"baseline", "adaptive", "network_response"},
                )
                self.assertEqual(
                    set(run["paired_differences"]),
                    {
                        "adaptive_minus_baseline",
                        "network_response_minus_baseline",
                        "network_response_minus_adaptive",
                    },
                )
            self.assertEqual(
                set(scenario["aggregate"]["metrics_by_policy"]),
                {"baseline", "adaptive", "network_response"},
            )

        self.assertEqual(
            report["scenarios"]["normal"]["arrival_rate_per_hour"],
            24,
        )
        self.assertEqual(
            report["scenarios"]["higher_load"]["arrival_rate_per_hour"],
            48,
        )
        json.dumps(report)

    def test_rejects_non_higher_load_scenario(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be finite and exceed normal"):
            run_network_response_experiment(
                config=SimulationConfig(arrival_rate_per_hour=48),
                seeds=(1,),
                higher_load_arrival_rate_per_hour=48,
            )


if __name__ == "__main__":
    unittest.main()
