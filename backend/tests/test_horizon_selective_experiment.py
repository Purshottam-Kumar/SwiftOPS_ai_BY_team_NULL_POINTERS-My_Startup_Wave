import json
import unittest
from unittest.mock import patch

import app.benchmarking.horizon_selective_experiment as horizon_experiment
from app.benchmarking.horizon_selective_experiment import (
    HorizonSelectiveDispatcher,
    calculate_horizon_network_benefit,
    estimate_expected_future_orders_by_zone,
    run_horizon_selective_experiment,
)
from app.optimization.dispatch_context import (
    DispatchContext,
    ObservedOrderSnapshot,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)
from app.simulation import DigitalTwin, SimulationConfig


class HorizonSelectiveExperimentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store_a = StoreLocation("DS-A", "A", (0.0, 0.0))
        self.store_b = StoreLocation("DS-B", "B", (0.0, 0.2))
        self.rider_a = self._rider("R-A", self.store_a.position)
        self.rider_b = self._rider("R-B", self.store_b.position)
        self.context = DispatchContext(
            current_time_minutes=100,
            ready_order=ReadyOrderSnapshot(
                id="ORD-CURRENT",
                created_at=95,
                store=self.store_a,
                customer_position=self.store_b.position,
                lines=(OrderLineSnapshot("SKU-001", 1),),
                status="ready",
            ),
            available_riders=(self.rider_a, self.rider_b),
            riders=(self.rider_a, self.rider_b),
            stores=(self.store_a, self.store_b),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

    def _rider(
        self,
        rider_id: str,
        position: tuple[float, float],
    ) -> RiderSnapshot:
        return RiderSnapshot(
            id=rider_id,
            position=position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=100,
            projected_ending_position=position,
        )

    def test_future_order_forecast_excludes_current_future_and_out_of_window(self) -> None:
        class FutureOrder:
            id = "ORD-FUTURE"
            created_at = 101

            @property
            def customer_position(self):
                raise AssertionError("Future location must not be inspected")

        observed = (
            ObservedOrderSnapshot("ORD-OLD", 39, self.store_b.position),
            ObservedOrderSnapshot("ORD-RECENT", 80, self.store_a.position),
            ObservedOrderSnapshot(
                "ORD-CURRENT",
                self.context.ready_order.created_at,
                self.store_b.position,
            ),
            FutureOrder(),  # type: ignore[arg-type]
        )

        forecast = estimate_expected_future_orders_by_zone(
            self.context,
            observed,
            forecast_horizon_minutes=30,
            history_window_minutes=60,
        )

        self.assertEqual(
            forecast,
            (("DS-A", 1, 0.5), ("DS-B", 0, 0.0)),
        )

    def test_horizon_benefit_preserves_negative_zone_contributions(self) -> None:
        observed = (
            ObservedOrderSnapshot("ORD-A", 90, self.store_a.position),
            ObservedOrderSnapshot("ORD-B", 90, self.store_b.position),
        )

        benefit = calculate_horizon_network_benefit(
            self.context,
            observed,
            nearest_rider_id=self.rider_a.id,
            network_rider_id=self.rider_b.id,
            forecast_horizon_minutes=60,
            history_window_minutes=60,
        )
        contributions = {
            zone.zone_id: zone.contribution_order_minutes
            for zone in benefit.zones
        }

        self.assertGreater(contributions["DS-A"], 0)
        self.assertLess(contributions["DS-B"], 0)
        self.assertAlmostEqual(
            benefit.total_coverage_benefit_order_minutes,
            sum(contributions.values()),
        )
        self.assertAlmostEqual(
            benefit.net_benefit_order_minutes,
            benefit.total_coverage_benefit_order_minutes
            - benefit.extra_pickup_time_minutes,
        )

    def test_dispatcher_selects_network_only_above_configured_net_threshold(self) -> None:
        observed = tuple(
            ObservedOrderSnapshot(
                f"ORD-HISTORY-{index}",
                98 + index,
                self.store_a.position,
            )
            for index in range(2)
        )
        accepting = HorizonSelectiveDispatcher(
            forecast_horizon_minutes=60,
            minimum_net_benefit_order_minutes=1,
        )
        rejecting = HorizonSelectiveDispatcher(
            forecast_horizon_minutes=60,
            minimum_net_benefit_order_minutes=100,
        )

        selected_with_benefit = accepting.select_rider_from_context_with_history(
            self.context,
            observed,
        )
        selected_without_threshold = rejecting.select_rider_from_context_with_history(
            self.context,
            observed,
        )

        self.assertEqual(selected_with_benefit.id, self.rider_b.id)
        self.assertTrue(accepting.horizon_decisions[0].accepted_network_candidate)
        self.assertGreater(
            accepting.horizon_decisions[0].net_benefit_order_minutes,
            1,
        )
        self.assertEqual(selected_without_threshold.id, self.rider_a.id)
        self.assertFalse(rejecting.horizon_decisions[0].accepted_network_candidate)

    def test_seeded_simulation_and_decision_trace_are_deterministic(self) -> None:
        config = SimulationConfig(
            duration_minutes=45,
            seed=13,
            arrival_rate_per_hour=48,
        )
        first_policy = HorizonSelectiveDispatcher(
            forecast_horizon_minutes=30,
            minimum_net_benefit_order_minutes=0.25,
        )
        second_policy = HorizonSelectiveDispatcher(
            forecast_horizon_minutes=30,
            minimum_net_benefit_order_minutes=0.25,
        )

        first = DigitalTwin(config, first_policy).run().to_dict()
        second = DigitalTwin(config, second_policy).run().to_dict()

        self.assertEqual(first, second)
        self.assertEqual(first_policy.horizon_decisions, second_policy.horizon_decisions)

    def test_experiment_checks_pairing_and_exports_json(self) -> None:
        report = run_horizon_selective_experiment(
            config=SimulationConfig(
                duration_minutes=30,
                arrival_rate_per_hour=24,
            ),
            development_seeds=(7,),
            holdout_seeds=(8,),
            higher_load_arrival_rate_per_hour=48,
            forecast_horizons_minutes=(15,),
            minimum_net_benefit_thresholds=(0.0,),
        )

        self.assertTrue(
            report["scenario_fairness"][
                "development_fingerprints_match_all_policies"
            ]
        )
        self.assertTrue(
            report["scenario_fairness"][
                "holdout_fingerprints_match_all_policies"
            ]
        )
        self.assertEqual(
            set(report["holdout"]),
            {"normal", "higher_load"},
        )
        json.dumps(report)

    def test_experiment_stops_on_development_fingerprint_mismatch(self) -> None:
        with patch.object(
            horizon_experiment,
            "_run_policy",
            side_effect=[
                ({}, {}, (), "baseline-fingerprint"),
                ({}, {}, (), "different-fingerprint"),
            ],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Policy scenarios differ for development seed 7 in normal",
            ):
                run_horizon_selective_experiment(
                    config=SimulationConfig(
                        duration_minutes=30,
                        arrival_rate_per_hour=24,
                    ),
                    development_seeds=(7,),
                    holdout_seeds=(8,),
                    higher_load_arrival_rate_per_hour=48,
                    forecast_horizons_minutes=(15,),
                    minimum_net_benefit_thresholds=(0.0,),
                )


if __name__ == "__main__":
    unittest.main()
