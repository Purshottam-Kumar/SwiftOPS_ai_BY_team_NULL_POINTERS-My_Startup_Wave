import unittest
from dataclasses import dataclass

from app.optimization.demand_weighted_impact import (
    calculate_demand_weighted_network_impact,
    compare_demand_weighted_assignments,
)
from app.optimization.dispatch_context import (
    DispatchContext,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)


@dataclass(frozen=True)
class ObservedOrderSample:
    created_at: float
    customer_position: tuple[float, float]


class DemandWeightedNetworkImpactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store_a = StoreLocation("DS-A", "A", (0.0, 0.0))
        self.store_b = StoreLocation("DS-B", "B", (0.0, 0.2))
        self.customer_position = (0.0, 0.15)
        self.rider_a = RiderSnapshot(
            id="R-A",
            position=self.store_a.position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=10,
            projected_ending_position=self.store_a.position,
        )
        self.rider_b = RiderSnapshot(
            id="R-B",
            position=self.store_b.position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=10,
            projected_ending_position=self.store_b.position,
        )
        self.context = DispatchContext(
            current_time_minutes=10,
            ready_order=ReadyOrderSnapshot(
                id="ORD-CURRENT",
                created_at=5,
                store=self.store_a,
                customer_position=self.customer_position,
                lines=(OrderLineSnapshot("SKU-001", 1),),
                status="ready",
            ),
            available_riders=(self.rider_a, self.rider_b),
            riders=(self.rider_a, self.rider_b),
            stores=(self.store_a, self.store_b),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

    def test_equal_demand_weights_each_zone_equally(self) -> None:
        impact = calculate_demand_weighted_network_impact(
            self.context,
            (
                ObservedOrderSample(8, self.store_a.position),
                ObservedOrderSample(9, self.store_b.position),
            ),
            self.rider_a.id,
            window_minutes=5,
        )

        self.assertEqual(impact.demand_estimate.weights, {"DS-A": 0.5, "DS-B": 0.5})
        self.assertAlmostEqual(
            impact.before.total_cost_minutes,
            sum(zone.weighted_cost_minutes for zone in impact.before.zone_costs),
        )
        self.assertAlmostEqual(
            impact.total_cost_change_minutes,
            impact.after.total_cost_minutes - impact.before.total_cost_minutes,
        )

    def test_concentrated_demand_weights_that_zone_more_heavily(self) -> None:
        impact = calculate_demand_weighted_network_impact(
            self.context,
            tuple(
                ObservedOrderSample(9, self.store_b.position)
                for _ in range(4)
            ),
            self.rider_a.id,
            window_minutes=5,
            smoothing=1,
        )

        self.assertAlmostEqual(impact.demand_estimate.weights["DS-A"], 1 / 6)
        self.assertAlmostEqual(impact.demand_estimate.weights["DS-B"], 5 / 6)
        self.assertAlmostEqual(sum(impact.demand_estimate.weights.values()), 1)

    def test_zero_observed_demand_uses_smoothed_equal_weights(self) -> None:
        impact = calculate_demand_weighted_network_impact(
            self.context,
            (),
            self.rider_a.id,
        )

        self.assertEqual(impact.demand_estimate.weights, {"DS-A": 0.5, "DS-B": 0.5})
        self.assertTrue(
            all(zone.demand_weight > 0 for zone in impact.after.zone_costs)
        )

    def test_candidate_comparison_can_improve_one_zone_and_worsen_another(self) -> None:
        comparison = compare_demand_weighted_assignments(
            self.context,
            (),
            candidate_rider_id=self.rider_a.id,
            alternative_rider_id=self.rider_b.id,
        )
        zone_differences = {
            zone.zone_id: zone.cost_difference_minutes
            for zone in comparison.zone_comparisons
        }

        self.assertGreater(zone_differences["DS-A"], 0)
        self.assertLess(zone_differences["DS-B"], 0)
        self.assertAlmostEqual(
            comparison.total_cost_difference_minutes,
            sum(zone_differences.values()),
        )


if __name__ == "__main__":
    unittest.main()
