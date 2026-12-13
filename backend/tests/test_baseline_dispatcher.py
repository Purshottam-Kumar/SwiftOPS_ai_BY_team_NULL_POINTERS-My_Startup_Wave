import math
import unittest

from app.optimization.baseline import BaselineDispatcher
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import OrderLine, OrderState, OrderStatus, RiderState


class LastAvailablePolicy:
    def select_rider(self, order_id, pickup_position, available_riders):
        return available_riders[-1] if available_riders else None


class BaselineDispatcherTests(unittest.TestCase):
    def test_selects_nearest_available_rider(self) -> None:
        dispatcher = BaselineDispatcher()
        pickup_position = (12.0, 77.0)
        farther_rider = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.02, 77.0),
        )
        nearest_rider = RiderState(
            id="R-002",
            home_store_id="DS-01",
            position=(12.001, 77.0),
        )

        selected = dispatcher.select_rider(
            "ORD-001",
            pickup_position,
            [farther_rider, nearest_rider],
        )

        self.assertIs(selected, nearest_rider)

    def test_equally_distant_riders_use_rider_id_tie_breaking(self) -> None:
        dispatcher = BaselineDispatcher()
        pickup_position = (12.0, 77.0)
        higher_id = RiderState(
            id="R-002",
            home_store_id="DS-01",
            position=(12.001, 77.001),
        )
        lower_id = RiderState(
            id="R-001",
            home_store_id="DS-01",
            position=(12.001, 77.001),
        )

        selected = dispatcher.select_rider(
            "ORD-TIE",
            pickup_position,
            [higher_id, lower_id],
        )

        self.assertIs(selected, lower_id)

    def test_delivery_time_is_creation_to_actual_delivery(self) -> None:
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=90,
                seed=42,
                arrival_rate_per_hour=60,
            )
        ).run()
        completed_orders = [
            order
            for order in result.orders
            if order.delivered_at is not None
        ]
        expected_delivery_times = sorted(
            round(order.delivered_at - order.created_at, 4)
            for order in completed_orders
        )
        reported_delivery_times = sorted(
            result.summary()["dispatch"]["delivery_times_minutes"]
        )

        self.assertTrue(completed_orders)
        self.assertEqual(reported_delivery_times, expected_delivery_times)

    def test_rider_utilization_matches_independent_busy_time_calculation(self) -> None:
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=90,
                seed=42,
                arrival_rate_per_hour=60,
            )
        ).run()
        dispatch = result.summary()["dispatch"]
        orders_by_id = {order.id: order for order in result.orders}
        busy_minutes = {rider.id: 0.0 for rider in result.riders}

        for assignment in dispatch["assignment_decisions"]:
            order = orders_by_id[assignment["order_id"]]
            end_time = (
                order.delivered_at
                if order.delivered_at is not None
                else result.config.duration_minutes
            )
            busy_minutes[assignment["rider_id"]] += max(
                0.0,
                end_time - assignment["time_minutes"],
            )

        expected_utilization = {
            rider_id: round(minutes / result.config.duration_minutes, 6)
            for rider_id, minutes in busy_minutes.items()
        }

        self.assertEqual(dispatch["rider_utilization"], expected_utilization)

    def test_total_distance_matches_known_pickup_and_delivery_route(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, arrival_rate_per_hour=0)
        )
        store = next(store for store in twin.stores if store.id == "DS-01")
        store.inventory["SKU-001"] = 10
        destination = (store.position[0] + 0.01, store.position[1] + 0.01)
        order = OrderState(
            id="ORD-KNOWN-ROUTE",
            store_id=store.id,
            customer_position=destination,
            lines=(OrderLine(product_id="SKU-001", quantity=1),),
            created_at=0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))

        result = twin.run()

        latitude_delta = math.radians(destination[0] - store.position[0])
        longitude_delta = math.radians(destination[1] - store.position[1])
        mean_latitude = math.radians((destination[0] + store.position[0]) / 2)
        expected_distance_km = 6371 * math.sqrt(
            latitude_delta**2 + (longitude_delta * math.cos(mean_latitude)) ** 2
        )

        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertAlmostEqual(
            result.summary()["dispatch"]["total_distance_km"],
            expected_distance_km,
            places=3,
        )

    def test_no_rider_is_assigned_when_all_riders_are_busy(self) -> None:
        dispatcher = BaselineDispatcher()
        self.assertIsNone(
            dispatcher.select_rider("ORD-WAITING", (12.0, 77.0), [])
        )

        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=3,
                arrival_rate_per_hour=0,
                pickers_per_store=31,
            )
        )
        store = next(store for store in twin.stores if store.id == "DS-01")
        store.inventory["SKU-001"] = 100
        destination = (store.position[0] + 0.01, store.position[1] + 0.01)
        orders = []
        for index in range(31):
            order = OrderState(
                id=f"ORD-BUSY-{index:02d}",
                store_id=store.id,
                customer_position=destination,
                lines=(OrderLine(product_id="SKU-001", quantity=1),),
                created_at=0,
            )
            twin.orders.append(order)
            twin._transition_order(order, OrderStatus.QUEUED)
            twin.env.process(twin._fulfil_order(order))
            orders.append(order)

        result = twin.run()
        assigned_orders = [order for order in orders if order.assigned_rider_id is not None]
        waiting_orders = [order for order in orders if order.status is OrderStatus.READY]

        self.assertEqual(len(assigned_orders), len(result.riders))
        self.assertEqual(len(waiting_orders), 1)
        self.assertIsNone(waiting_orders[0].assigned_rider_id)

    def test_simulation_records_dispatch_and_performance_metrics(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=90,
                seed=42,
                arrival_rate_per_hour=60,
            )
        )

        result = twin.run()
        dispatch = result.summary()["dispatch"]

        self.assertTrue(dispatch["assignment_decisions"])
        self.assertGreater(dispatch["completed_orders"], 0)
        self.assertGreater(dispatch["total_distance_km"], 0)
        self.assertGreater(dispatch["total_delivery_time_minutes"], 0)
        self.assertEqual(len(dispatch["rider_utilization"]), len(result.riders))
        self.assertTrue(
            all(0 <= utilization <= 1 for utilization in dispatch["rider_utilization"].values())
        )
        self.assertEqual(
            dispatch["completed_orders"],
            sum(order.status.value == "delivered" for order in result.orders),
        )
        self.assertAlmostEqual(
            dispatch["total_distance_km"],
            sum(rider.distance_travelled_km for rider in result.riders),
            places=3,
        )
        for decision in dispatch["assignment_decisions"]:
            self.assertIn("order_id", decision)
            self.assertIn("rider_id", decision)
            self.assertGreaterEqual(decision["time_minutes"], 0)
        assignment_events = [
            event for event in result.events if event.event_type == "assigned"
        ]
        self.assertEqual(
            len(assignment_events),
            len(dispatch["assignment_decisions"]),
        )
        events_by_order = {event.entity_id: event for event in assignment_events}
        for decision in dispatch["assignment_decisions"]:
            event = events_by_order[decision["order_id"]]
            self.assertEqual(event.time_minutes, decision["time_minutes"])
            self.assertIn(f"rider_id={decision['rider_id']}", event.details)

    def test_digital_twin_accepts_an_alternate_dispatch_policy(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=60,
                seed=42,
                arrival_rate_per_hour=60,
            ),
            dispatch_policy=LastAvailablePolicy(),
        )

        result = twin.run()
        decisions = result.summary()["dispatch"]["assignment_decisions"]

        self.assertTrue(decisions)
        self.assertEqual(decisions[0]["rider_id"], "R-030")


if __name__ == "__main__":
    unittest.main()
