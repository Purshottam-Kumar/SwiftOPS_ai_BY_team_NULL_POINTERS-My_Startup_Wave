import unittest
from dataclasses import dataclass

from app.optimization.dispatch_context import (
    DispatchContext,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)
from app.optimization.demand_by_zone import estimate_demand_by_zone


@dataclass(frozen=True)
class ObservedOrderSample:
    created_at: float
    customer_position: tuple[float, float]


class DemandByZoneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store_a = StoreLocation("DS-A", "A", (0.0, 0.0))
        self.store_b = StoreLocation("DS-B", "B", (0.0, 0.2))
        rider = RiderSnapshot(
            id="R-001",
            position=self.store_a.position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=100,
            projected_ending_position=self.store_a.position,
        )
        self.context = DispatchContext(
            current_time_minutes=100,
            ready_order=ReadyOrderSnapshot(
                id="ORD-CURRENT",
                created_at=95,
                store=self.store_a,
                customer_position=self.store_a.position,
                lines=(OrderLineSnapshot("SKU-001", 1),),
                status="ready",
            ),
            available_riders=(rider,),
            riders=(rider,),
            stores=(self.store_a, self.store_b),
            rider_speed_kmph=18,
            sla_minutes=30,
        )

    def test_counts_recent_orders_in_their_nearest_store_zones(self) -> None:
        estimate = estimate_demand_by_zone(
            self.context,
            (
                ObservedOrderSample(80, self.store_a.position),
                ObservedOrderSample(90, self.store_a.position),
                ObservedOrderSample(95, self.store_b.position),
            ),
            window_minutes=30,
            smoothing=1,
        )

        self.assertEqual(estimate.zones[0].recent_order_count, 2)
        self.assertEqual(estimate.zones[1].recent_order_count, 1)
        self.assertAlmostEqual(estimate.weights["DS-A"], 3 / 5)
        self.assertAlmostEqual(estimate.weights["DS-B"], 2 / 5)

    def test_ignores_orders_older_than_the_rolling_window(self) -> None:
        estimate = estimate_demand_by_zone(
            self.context,
            (
                ObservedOrderSample(79, self.store_b.position),
                ObservedOrderSample(80, self.store_a.position),
            ),
            window_minutes=20,
        )

        self.assertEqual(estimate.zones[0].recent_order_count, 1)
        self.assertEqual(estimate.zones[1].recent_order_count, 0)

    def test_empty_history_produces_equal_zone_weights(self) -> None:
        estimate = estimate_demand_by_zone(self.context, ())

        self.assertEqual(
            [zone.recent_order_count for zone in estimate.zones],
            [0, 0],
        )
        self.assertEqual(estimate.weights, {"DS-A": 0.5, "DS-B": 0.5})

    def test_smoothing_keeps_zero_demand_zones_positive(self) -> None:
        estimate = estimate_demand_by_zone(
            self.context,
            (
                ObservedOrderSample(90, self.store_a.position),
                ObservedOrderSample(95, self.store_a.position),
            ),
            smoothing=1,
        )

        self.assertGreater(estimate.weights["DS-B"], 0)
        self.assertAlmostEqual(estimate.weights["DS-A"], 3 / 4)
        self.assertAlmostEqual(estimate.weights["DS-B"], 1 / 4)

    def test_zone_weights_sum_to_one(self) -> None:
        estimate = estimate_demand_by_zone(
            self.context,
            (
                ObservedOrderSample(85, self.store_a.position),
                ObservedOrderSample(90, self.store_b.position),
                ObservedOrderSample(95, self.store_b.position),
            ),
            window_minutes=30,
            smoothing=0.25,
        )

        self.assertAlmostEqual(sum(estimate.weights.values()), 1)

    def test_future_timestamp_is_excluded_before_location_is_read(self) -> None:
        class FutureOrder:
            created_at = 101

            @property
            def customer_position(self):
                raise AssertionError("Future order location must not be inspected")

        estimate = estimate_demand_by_zone(
            self.context,
            (
                ObservedOrderSample(95, self.store_a.position),
                FutureOrder(),
            ),
        )

        self.assertEqual(estimate.zones[0].recent_order_count, 1)
        self.assertEqual(estimate.zones[1].recent_order_count, 0)


if __name__ == "__main__":
    unittest.main()
