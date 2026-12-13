import unittest

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import (
    DispatchContext,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)
from app.optimization.network_response import (
    calculate_assignment_response_impact,
    calculate_projected_network_response,
    zone_for_location,
)


class ProjectedNetworkResponseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store_a = StoreLocation("DS-A", "A", (0.0, 0.0))
        self.store_b = StoreLocation("DS-B", "B", (0.0, 0.2))
        self.customer_position = self.store_b.position
        self.rider = RiderSnapshot(
            id="R-001",
            position=self.store_a.position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=10,
            projected_ending_position=self.store_a.position,
        )
        self.context = DispatchContext(
            current_time_minutes=10,
            ready_order=ReadyOrderSnapshot(
                id="ORD-001",
                created_at=5,
                store=self.store_a,
                customer_position=self.customer_position,
                lines=(OrderLineSnapshot("SKU-001", 1),),
                status="ready",
            ),
            available_riders=(self.rider,),
            riders=(self.rider,),
            stores=(self.store_a, self.store_b),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

    def test_calculates_first_projected_response_time_for_each_zone(self) -> None:
        potential = calculate_projected_network_response(self.context)
        responses = {
            response.zone_id: response for response in potential.zone_responses
        }

        self.assertEqual(
            zone_for_location(self.context, self.customer_position),
            "DS-B",
        )
        self.assertAlmostEqual(
            responses["DS-A"].response_time_minutes,
            0,
        )
        self.assertEqual(responses["DS-A"].rider_id, self.rider.id)
        self.assertAlmostEqual(
            responses["DS-B"].response_time_minutes,
            haversine_distance_km(self.store_a.position, self.store_b.position),
        )
        self.assertAlmostEqual(
            potential.mean_response_time_minutes,
            sum(response.response_time_minutes for response in responses.values()) / 2,
        )

    def test_busy_rider_response_uses_projected_availability_and_position(self) -> None:
        busy_rider = RiderSnapshot(
            id="R-002",
            position=self.store_a.position,
            status="delivering",
            active_order_id="ORD-ACTIVE",
            cumulative_busy_minutes=12,
            active_busy_minutes=4,
            projected_available_at_minutes=15,
            projected_ending_position=self.store_b.position,
        )
        context = DispatchContext(
            current_time_minutes=self.context.current_time_minutes,
            ready_order=self.context.ready_order,
            available_riders=(self.rider,),
            riders=(self.rider, busy_rider),
            stores=self.context.stores,
            rider_speed_kmph=self.context.rider_speed_kmph,
            sla_minutes=self.context.sla_minutes,
        )

        potential = calculate_projected_network_response(context)
        response_b = next(
            response
            for response in potential.zone_responses
            if response.zone_id == "DS-B"
        )

        self.assertEqual(response_b.rider_id, busy_rider.id)
        self.assertEqual(response_b.response_time_minutes, 5)

    def test_assignment_accounts_for_rider_ending_in_customer_zone(self) -> None:
        impact = calculate_assignment_response_impact(self.context, self.rider.id)
        before = {
            item.zone_id: item.response_time_minutes
            for item in impact.before.zone_responses
        }
        after = {
            item.zone_id: item.response_time_minutes
            for item in impact.after.zone_responses
        }
        changes = {item.zone_id: item.change_minutes for item in impact.zone_changes}
        trip_minutes = haversine_distance_km(
            self.store_a.position,
            self.customer_position,
        )

        self.assertAlmostEqual(after["DS-B"], trip_minutes)
        self.assertGreater(after["DS-A"], before["DS-A"])
        self.assertAlmostEqual(changes["DS-B"], 0)
        self.assertAlmostEqual(
            after["DS-A"],
            trip_minutes
            + haversine_distance_km(
                self.customer_position,
                self.store_a.position,
            ),
        )


if __name__ == "__main__":
    unittest.main()
