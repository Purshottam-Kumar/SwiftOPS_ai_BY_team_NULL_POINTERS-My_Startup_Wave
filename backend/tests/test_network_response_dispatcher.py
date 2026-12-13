import unittest
from typing import Sequence

from app.optimization.demand_by_zone import ObservedOrder
from app.optimization.dispatch_context import (
    DispatchContext,
    ObservedOrderSnapshot,
    ObservedOrderSnapshot,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)
from app.optimization.network_response_dispatcher import NetworkResponseDispatcher
from app.simulation import DigitalTwin, SimulationConfig


class NetworkResponseDispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store_a = StoreLocation("DS-A", "A", (0.0, 0.0))
        self.store_b = StoreLocation("DS-B", "B", (0.0, 0.2))
        self.ready_order = ReadyOrderSnapshot(
            id="ORD-CURRENT",
            created_at=95,
            store=self.store_a,
            customer_position=(0.0, 0.01),
            lines=(OrderLineSnapshot("SKU-001", 1),),
            status="ready",
        )
        self.nearest = self._rider("R-NEAR", self.store_a.position)
        self.farther = self._rider("R-FAR", (0.0, 0.001))
        self.rider_b = self._rider("R-B", self.store_b.position)
        self.context = self._context(
            (self.nearest, self.farther, self.rider_b)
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

    def _context(
        self,
        riders: tuple[RiderSnapshot, ...],
        *,
        available_riders: tuple[RiderSnapshot, ...] | None = None,
    ) -> DispatchContext:
        return DispatchContext(
            current_time_minutes=100,
            ready_order=self.ready_order,
            available_riders=(
                riders if available_riders is None else available_riders
            ),
            riders=riders,
            stores=(self.store_a, self.store_b),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

    def test_selects_lowest_demand_weighted_cost_among_available_riders(self) -> None:
        dispatcher = NetworkResponseDispatcher()
        observed_orders = tuple(
            ObservedOrderSnapshot(
                id=f"ORD-{index}",
                created_at=98,
                customer_position=self.store_b.position,
            )
            for index in range(4)
        )

        selected = dispatcher.select_rider_from_context_with_history(
            self.context,
            observed_orders,
        )
        decision = dispatcher.decisions[0]
        scores = {
            score.rider_id: score.network_response_cost_minutes
            for score in decision.candidate_scores
        }

        self.assertIsNotNone(selected)
        self.assertEqual(selected.id, self.farther.id)
        self.assertEqual(
            {score.rider_id for score in decision.candidate_scores},
            {rider.id for rider in self.context.available_riders},
        )
        self.assertLess(scores[self.farther.id], scores[self.nearest.id])
        self.assertEqual(
            dict(decision.recent_order_counts),
            {"DS-A": 0, "DS-B": 4},
        )
        self.assertEqual(
            dict(decision.demand_weights),
            {"DS-A": 1 / 6, "DS-B": 5 / 6},
        )

    def test_nearest_pickup_breaks_equal_network_costs(self) -> None:
        far_with_first_id = self._rider("A-FAR", (0.0, 0.001))
        nearest_with_last_id = self._rider("Z-NEAR", self.store_a.position)
        coverage_rider = self._rider("ZZ-COVER", self.store_a.position)
        riders = (
            far_with_first_id,
            nearest_with_last_id,
            coverage_rider,
            self.rider_b,
        )
        context = self._context(riders)
        dispatcher = NetworkResponseDispatcher()

        selected = dispatcher.select_rider_from_context_with_history(context, ())
        scores = {
            score.rider_id: score.network_response_cost_minutes
            for score in dispatcher.decisions[0].candidate_scores
        }

        self.assertAlmostEqual(scores[far_with_first_id.id], scores[nearest_with_last_id.id])
        self.assertIsNotNone(selected)
        self.assertEqual(selected.id, nearest_with_last_id.id)

    def test_future_order_location_is_not_read_or_counted(self) -> None:
        class FutureOrder:
            created_at = 101

            @property
            def customer_position(self):
                raise AssertionError("Future order location must not be inspected")

        class RecentOrder:
            created_at = 99
            customer_position = (0.0, 0.0)

        dispatcher = NetworkResponseDispatcher()
        dispatcher.select_rider_from_context_with_history(
            self.context,
            (RecentOrder(), FutureOrder()),  # type: ignore[arg-type]
        )

        self.assertEqual(
            dict(dispatcher.decisions[0].recent_order_counts),
            {"DS-A": 1, "DS-B": 0},
        )

    def test_empty_available_set_assigns_no_rider(self) -> None:
        context = self._context(
            (self.nearest, self.farther, self.rider_b),
            available_riders=(),
        )
        dispatcher = NetworkResponseDispatcher()

        selected = dispatcher.select_rider_from_context_with_history(context, ())

        self.assertIsNone(selected)
        self.assertIsNone(dispatcher.decisions[0].selected_rider_id)
        self.assertEqual(dispatcher.decisions[0].candidate_scores, ())

    def test_policy_is_deterministic_and_receives_only_observed_history(self) -> None:
        class CapturingDispatcher(NetworkResponseDispatcher):
            def __init__(self) -> None:
                super().__init__()
                self.received_history: list[
                    tuple[float, str, tuple[ObservedOrderSnapshot, ...]]
                ] = []

            def select_rider_from_context_with_history(
                self,
                context: DispatchContext,
                observed_orders: Sequence[ObservedOrder],
            ):
                self.received_history.append(
                    (
                        context.current_time_minutes,
                        context.ready_order.id,
                        tuple(observed_orders),
                    )
                )
                return super().select_rider_from_context_with_history(
                    context,
                    observed_orders,
                )

        config = SimulationConfig(
            duration_minutes=45,
            seed=13,
            arrival_rate_per_hour=48,
        )
        first_policy = CapturingDispatcher()
        second_policy = CapturingDispatcher()
        first_result = DigitalTwin(config, first_policy).run().to_dict()
        second_result = DigitalTwin(config, second_policy).run().to_dict()

        self.assertEqual(first_result, second_result)
        self.assertEqual(first_policy.decisions, second_policy.decisions)
        self.assertEqual(first_policy.received_history, second_policy.received_history)
        self.assertTrue(first_policy.received_history)
        for current_time, _, history in first_policy.received_history:
            self.assertTrue(all(order.created_at <= current_time for order in history))
        for decision, (_, ready_order_id, history) in zip(
            first_policy.decisions,
            first_policy.received_history,
        ):
            self.assertEqual(decision.order_id, ready_order_id)
            self.assertTrue(
                any(order.id == ready_order_id for order in history)
            )


if __name__ == "__main__":
    unittest.main()
