import unittest

from app.benchmarking.deferred_return_integration import (
    TRAVEL_STATES,
    run_deferred_return_integration,
)


class DeferredReturnIntegrationTests(unittest.TestCase):
    def test_deferred_return_for_both_active_travel_states(self) -> None:
        report = run_deferred_return_integration()
        self.assertEqual(report["scenario_count"], 2)

        for travel_state in TRAVEL_STATES:
            with self.subTest(travel_state=travel_state):
                case = report["cases"][travel_state]
                self.assertEqual(
                    case["paired_fingerprint_checks"],
                    {
                        "scenario_match": True,
                        "disruption_match": True,
                        "schedule_match": True,
                    },
                )
                self.assertEqual(len(case["disruption_schedule"]), 1)

                for policy in ("baseline", "fairness_aware"):
                    result = case["policy_results"][policy]
                    schedule = result["schedule"]
                    active_order = result["active_order"]
                    followup_order = result["followup_order"]
                    transitions = result["availability_transitions"]

                    self.assertEqual(
                        active_order["status_at_outage_start"],
                        travel_state,
                    )
                    self.assertEqual(
                        active_order["status_at_scheduled_end"],
                        travel_state,
                    )
                    self.assertEqual(
                        active_order["active_order_id_at_outage_start"],
                        active_order["order_id"],
                    )
                    self.assertEqual(
                        active_order["active_order_id_at_scheduled_end"],
                        active_order["order_id"],
                    )
                    self.assertGreater(
                        active_order["delivered_at_minutes"],
                        schedule["scheduled_end_minutes"],
                    )
                    self.assertEqual(
                        result["actual_return_time_minutes"],
                        active_order["delivered_at_minutes"],
                    )
                    self.assertEqual(
                        followup_order["selected_rider_id"],
                        schedule["rider_id"],
                    )
                    self.assertEqual(
                        followup_order["assigned_at_minutes"],
                        result["actual_return_time_minutes"],
                    )
                    self.assertLess(
                        schedule["scheduled_end_minutes"],
                        followup_order["ready_at_minutes"],
                    )
                    self.assertEqual(
                        [
                            item["event"]
                            for item in transitions
                            if item["event"] == "returned_after_active_delivery"
                        ],
                        ["returned_after_active_delivery"],
                    )
                    self.assertEqual(
                        len(
                            [
                                decision
                                for decision in result["dispatch_decisions"]
                                if decision["time_minutes"]
                                < result["actual_return_time_minutes"]
                                and decision["order_id"]
                                == followup_order["order_id"]
                            ]
                        ),
                        0,
                    )
                    self.assertEqual(
                        active_order["travel_move_events"],
                        2,
                    )
                    self.assertEqual(
                        all(result["checks"].values()),
                        True,
                    )


if __name__ == "__main__":
    unittest.main()
