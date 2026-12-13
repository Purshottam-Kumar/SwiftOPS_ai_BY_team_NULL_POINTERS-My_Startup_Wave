import unittest

from app.optimization.adaptive import (
    AdaptiveDispatcher,
    AdaptiveDispatchScales,
    AdaptiveDispatchWeights,
)
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import RiderState


class AdaptiveDispatcherTests(unittest.TestCase):
    def test_candidate_score_sums_configured_weighted_components(self) -> None:
        weights = AdaptiveDispatchWeights(
            pickup_time=2,
            delivery_time=3,
            sla_violation=4,
            rider_workload=5,
            travel_distance=6,
        )
        dispatcher = AdaptiveDispatcher(weights=weights, sla_minutes=20)
        rider = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            deliveries_completed=2,
            cumulative_busy_minutes=240,
        )

        score = dispatcher.score_candidate(
            order_created_at=0,
            current_time_minutes=0,
            pickup_position=(12.01, 77.0),
            customer_position=(12.02, 77.0),
            rider=rider,
            rider_speed_kmph=30,
        )

        self.assertAlmostEqual(
            score.total_cost,
            sum(score.weighted_components.values()),
        )
        self.assertEqual(score.weighted_components["rider_workload"], 10)
        self.assertEqual(score.rider_workload, 240)
        self.assertGreater(score.pickup_distance_km, 0)
        self.assertGreater(score.delivery_distance_km, 0)
        self.assertAlmostEqual(
            score.travel_distance_km,
            score.pickup_distance_km + score.delivery_distance_km,
        )

    def test_predicted_sla_violation_adds_configured_penalty(self) -> None:
        dispatcher = AdaptiveDispatcher(
            weights=AdaptiveDispatchWeights(
                pickup_time=0,
                delivery_time=0,
                sla_violation=7,
                rider_workload=0,
                travel_distance=0,
            ),
            sla_minutes=10,
        )
        rider = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.0, 77.0),
        )

        score = dispatcher.score_candidate(
            order_created_at=0,
            current_time_minutes=20,
            pickup_position=(12.0, 77.0),
            customer_position=(12.01, 77.0),
            rider=rider,
            rider_speed_kmph=18,
        )

        self.assertGreater(score.sla_violation_minutes, 0)
        self.assertAlmostEqual(
            score.predicted_completion_time_minutes,
            20 + score.predicted_delivery_minutes,
        )
        self.assertAlmostEqual(
            score.sla_violation_minutes,
            max(0, score.predicted_completion_time_minutes - 10),
        )
        self.assertAlmostEqual(
            score.weighted_components["sla_violation"],
            7 * score.sla_violation_minutes / 10,
        )

    def test_rider_workload_increases_candidate_cost(self) -> None:
        dispatcher = AdaptiveDispatcher(
            weights=AdaptiveDispatchWeights(
                pickup_time=0,
                delivery_time=0,
                sla_violation=0,
                rider_workload=2,
                travel_distance=0,
            )
        )
        lightly_loaded = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            cumulative_busy_minutes=60,
        )
        heavily_loaded = RiderState(
            id="R-002",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            cumulative_busy_minutes=240,
        )

        light_score = dispatcher.score_candidate(
            0, 0, (12.0, 77.0), (12.0, 77.0), lightly_loaded, 18
        )
        heavy_score = dispatcher.score_candidate(
            0, 0, (12.0, 77.0), (12.0, 77.0), heavily_loaded, 18
        )

        self.assertEqual(light_score.total_cost, 1)
        self.assertEqual(heavy_score.total_cost, 4)
        self.assertGreater(heavy_score.total_cost, light_score.total_cost)

    def test_normalized_components_apply_configured_scales(self) -> None:
        dispatcher = AdaptiveDispatcher(
            weights=AdaptiveDispatchWeights(
                pickup_time=2,
                delivery_time=3,
                sla_violation=4,
                rider_workload=5,
                travel_distance=6,
            ),
            scales=AdaptiveDispatchScales(
                pickup_time_minutes=10,
                delivery_time_minutes=20,
                workload_minutes=100,
                travel_distance_km=2,
            ),
            sla_minutes=10,
        )
        rider = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            cumulative_busy_minutes=50,
        )

        score = dispatcher.score_candidate(
            order_created_at=0,
            current_time_minutes=20,
            pickup_position=(12.01, 77.0),
            customer_position=(12.02, 77.0),
            rider=rider,
            rider_speed_kmph=30,
        )

        self.assertAlmostEqual(
            score.weighted_components["pickup_time"],
            2 * score.pickup_time_minutes / 10,
        )
        self.assertAlmostEqual(
            score.weighted_components["delivery_time"],
            3 * score.predicted_delivery_minutes / 20,
        )
        self.assertAlmostEqual(
            score.weighted_components["sla_violation"],
            4 * score.sla_violation_minutes / 10,
        )
        self.assertEqual(score.weighted_components["rider_workload"], 2.5)
        self.assertAlmostEqual(
            score.weighted_components["travel_distance"],
            6 * score.travel_distance_km / 2,
        )
        self.assertAlmostEqual(
            score.total_cost,
            sum(score.weighted_components.values()),
        )

    def test_workload_fairness_prefers_rider_with_less_cumulative_busy_time(self) -> None:
        dispatcher = AdaptiveDispatcher(
            weights=AdaptiveDispatchWeights(
                pickup_time=0,
                delivery_time=0,
                sla_violation=0,
                rider_workload=1,
                travel_distance=0,
            )
        )
        less_busy = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            cumulative_busy_minutes=0,
        )
        more_busy = RiderState(
            id="R-002",
            home_store_id="DS-01",
            position=(12.0, 77.0),
            cumulative_busy_minutes=120,
        )

        selected = dispatcher.select_rider_with_context(
            order_id="ORD-FAIR",
            pickup_position=(12.0, 77.0),
            customer_position=(12.0, 77.0),
            available_riders=[more_busy, less_busy],
            order_created_at=0,
            current_time_minutes=0,
            rider_speed_kmph=18,
        )

        self.assertIs(selected, less_busy)

    def test_selects_lowest_cost_from_available_candidates_only(self) -> None:
        dispatcher = AdaptiveDispatcher(
            weights=AdaptiveDispatchWeights(
                pickup_time=1,
                delivery_time=0,
                sla_violation=0,
                rider_workload=0,
                travel_distance=0,
            )
        )
        farther = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.02, 77.0),
        )
        nearest = RiderState(
            id="R-002",
            home_store_id="DS-01",
            position=(12.001, 77.0),
        )

        selected = dispatcher.select_rider_with_context(
            order_id="ORD-001",
            pickup_position=(12.0, 77.0),
            customer_position=(12.01, 77.0),
            available_riders=[farther, nearest],
            order_created_at=0,
            current_time_minutes=0,
            rider_speed_kmph=18,
        )

        self.assertIs(selected, nearest)
        self.assertEqual(
            {score.rider_id for score in dispatcher.decisions[0].candidate_scores},
            {"R-001", "R-002"},
        )
        self.assertEqual(dispatcher.decisions[0].selected_rider_id, "R-002")

    def test_policy_is_injectable_and_records_explainable_decisions(self) -> None:
        dispatcher = AdaptiveDispatcher()
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=60,
                seed=42,
                arrival_rate_per_hour=60,
            ),
            dispatch_policy=dispatcher,
        )

        result = twin.run()
        assignment_by_order = {
            assignment["order_id"]: assignment
            for assignment in result.summary()["dispatch"]["assignment_decisions"]
        }

        self.assertTrue(dispatcher.decisions)
        for decision in dispatcher.decisions:
            self.assertTrue(decision.candidate_scores)
            self.assertEqual(
                decision.selected_rider_id,
                assignment_by_order[decision.order_id]["rider_id"],
            )
            self.assertAlmostEqual(
                decision.time_minutes,
                assignment_by_order[decision.order_id]["time_minutes"],
                places=6,
            )
            self.assertTrue(
                all(
                    score.total_cost
                    == sum(score.weighted_components.values())
                    for score in decision.candidate_scores
                )
            )


if __name__ == "__main__":
    unittest.main()
