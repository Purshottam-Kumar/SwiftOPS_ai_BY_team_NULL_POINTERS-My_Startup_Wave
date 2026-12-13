from dataclasses import FrozenInstanceError
import json
import unittest

from app.benchmarking.runner import _collect_metrics
from app.optimization.baseline import BaselineDispatcher
from app.optimization.store_selection import BaselineRandomStorePolicy
from app.simulation import DigitalTwin, SimulationConfig, run_simulation
from app.simulation.engine import OrderLine, OrderState, OrderStatus, RiderStatus


class ContextCapturingBaseline(BaselineDispatcher):
    def __init__(self, sla_minutes: float = 30.0) -> None:
        self.contexts = []
        self.sla_minutes = sla_minutes

    def select_rider_from_context(self, context):
        self.contexts.append(context)
        return super().select_rider_from_context(context)


class ContextCapturingStorePolicy(BaselineRandomStorePolicy):
    def __init__(self) -> None:
        self.contexts = []

    def select_store(
        self,
        order,
        stores,
        *,
        picker_workloads,
        rider_speed_kmph,
        context=None,
    ):
        self.contexts.append(context)
        return super().select_store(
            order,
            stores,
            picker_workloads=picker_workloads,
            rider_speed_kmph=rider_speed_kmph,
            context=context,
        )


class DigitalTwinTests(unittest.TestCase):
    def _schedule_orders(
        self,
        twin: DigitalTwin,
        store_id: str,
        count: int,
        customer_position: tuple[float, float] | None = None,
    ) -> list[OrderState]:
        store = next(store for store in twin.stores if store.id == store_id)
        store.inventory["SKU-001"] = count + 10
        destination = customer_position or store.position
        orders = []
        for index in range(count):
            order = OrderState(
                id=f"TEST-{index + 1:03d}",
                store_id=store.id,
                customer_position=destination,
                lines=(OrderLine(product_id="SKU-001", quantity=1),),
                created_at=0,
            )
            twin.orders.append(order)
            twin._transition_order(order, OrderStatus.QUEUED)
            twin.env.process(twin._fulfil_order(order))
            orders.append(order)
        return orders

    def test_default_scenario_has_three_stores_and_thirty_riders(self) -> None:
        result = run_simulation(
            SimulationConfig(duration_minutes=1, arrival_rate_per_hour=0)
        )

        self.assertEqual(len(result.stores), 3)
        self.assertEqual(len(result.riders), 30)
        self.assertTrue(all(store.picker_capacity == 2 for store in result.stores))
        self.assertTrue(all(rider.status is RiderStatus.AVAILABLE for rider in result.riders))

    def test_same_seed_and_configuration_produce_identical_results(self) -> None:
        config = SimulationConfig(
            duration_minutes=60,
            seed=19,
            arrival_rate_per_hour=48,
        )

        first = run_simulation(config).to_dict()
        second = run_simulation(config).to_dict()

        self.assertEqual(first, second)

    def test_orders_progress_through_pickup_and_delivery(self) -> None:
        result = run_simulation(
            SimulationConfig(
                duration_minutes=90,
                seed=7,
                arrival_rate_per_hour=48,
            )
        )
        order_transitions = {
            event.details
            for event in result.events
            if event.entity_type == "order" and event.event_type == "state_changed"
        }

        self.assertIn("created->queued", order_transitions)
        self.assertIn("queued->picking", order_transitions)
        self.assertIn("picking->ready", order_transitions)
        self.assertIn("ready->assigned", order_transitions)
        self.assertIn("assigned->in_transit", order_transitions)
        self.assertIn("in_transit->delivered", order_transitions)
        self.assertGreater(
            sum(order.status is OrderStatus.DELIVERED for order in result.orders),
            0,
        )

    def test_dispatch_context_contains_immutable_ready_order_and_fleet_state(self) -> None:
        policy = ContextCapturingBaseline(sla_minutes=17)
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=17,
                arrival_rate_per_hour=60,
            ),
            dispatch_policy=policy,
        ).run()

        self.assertTrue(policy.contexts)
        context = policy.contexts[0]
        ready_order = next(
            order for order in result.orders if order.id == context.ready_order.id
        )
        expected_pick_minutes = (
            1.5
            + 0.75 * len(ready_order.lines)
            + 0.25 * sum(line.quantity for line in ready_order.lines)
        )
        self.assertAlmostEqual(
            context.current_time_minutes,
            ready_order.created_at + expected_pick_minutes,
        )
        self.assertEqual(context.ready_order.status, OrderStatus.READY.value)
        self.assertEqual(context.ready_order.store.id, ready_order.store_id)
        self.assertEqual(
            context.ready_order.customer_position,
            ready_order.customer_position,
        )
        self.assertEqual(
            [
                (line.product_id, line.quantity)
                for line in context.ready_order.lines
            ],
            [(line.product_id, line.quantity) for line in ready_order.lines],
        )
        self.assertEqual(context.rider_speed_kmph, result.config.rider_speed_kmph)
        self.assertEqual(context.sla_minutes, 17)
        self.assertEqual(len(context.stores), 3)
        self.assertEqual(len(context.riders), 30)
        self.assertEqual(len(context.available_riders), 30)
        self.assertTrue(
            all(
                rider.status == RiderStatus.AVAILABLE.value
                for rider in context.riders
            )
        )
        stores_by_id = {store.id: store for store in context.stores}
        home_store_by_rider = {
            rider.id: stores_by_id[rider.home_store_id].position
            for rider in result.riders
        }
        for rider in context.available_riders:
            self.assertEqual(rider.position, home_store_by_rider[rider.id])
            self.assertEqual(
                rider.projected_available_at_minutes,
                context.current_time_minutes,
            )
            self.assertEqual(rider.projected_ending_position, rider.position)

        with self.assertRaises(FrozenInstanceError):
            context.current_time_minutes = -1
        with self.assertRaises(FrozenInstanceError):
            context.ready_order.store.position = (0, 0)

    def test_dispatch_context_projects_busy_rider_availability_and_workload(self) -> None:
        policy = ContextCapturingBaseline()
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=3,
                arrival_rate_per_hour=0,
                pickers_per_store=40,
            ),
            dispatch_policy=policy,
        )
        store = twin.stores[0]
        customer_position = (store.position[0] + 0.01, store.position[1])
        orders = self._schedule_orders(
            twin,
            store.id,
            count=31,
            customer_position=customer_position,
        )

        twin.env.run(until=twin.config.duration_minutes)

        context = next(
            context
            for context in policy.contexts
            if any(rider.status != RiderStatus.AVAILABLE.value for rider in context.riders)
        )
        busy_rider = next(
            rider
            for rider in context.riders
            if rider.status != RiderStatus.AVAILABLE.value
        )
        active_order = next(
            order for order in orders if order.id == busy_rider.active_order_id
        )
        assignment_started_at = twin.dispatch_metrics.active_assignment_start_time(
            busy_rider.id
        )

        self.assertIsNotNone(assignment_started_at)
        self.assertGreaterEqual(
            busy_rider.projected_available_at_minutes,
            context.current_time_minutes,
        )
        self.assertEqual(
            busy_rider.projected_ending_position,
            active_order.customer_position,
        )
        self.assertAlmostEqual(
            busy_rider.active_busy_minutes,
            context.current_time_minutes - assignment_started_at,
        )
        self.assertEqual(
            busy_rider.busy_minutes_to_date,
            busy_rider.cumulative_busy_minutes + busy_rider.active_busy_minutes,
        )
        self.assertLess(len(context.available_riders), len(context.riders))

    def _context_with_busy_rider_at_leg_progress(
        self,
        status: RiderStatus,
        progress: float,
    ):
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=60,
                arrival_rate_per_hour=0,
            )
        )
        store = twin.stores[0]
        customer_position = (store.position[0] + 0.01, store.position[1] + 0.01)
        if status is RiderStatus.TO_PICKUP:
            origin = (store.position[0] - 0.02, store.position[1])
            destination = store.position
        else:
            origin = store.position
            destination = customer_position
        rider = twin.riders[0]
        rider.position = origin
        rider.status = status
        rider.active_order_id = "ACTIVE-ORDER"
        leg_duration_minutes = (
            twin._distance_km(origin, destination)
            / twin.config.rider_speed_kmph
            * 60
        )
        rider.travel_leg_origin = origin
        rider.travel_leg_destination = destination
        rider.travel_leg_started_at_minutes = 0.0
        twin._available_riders.remove(rider)

        active_order = OrderState(
            id="ACTIVE-ORDER",
            store_id=store.id,
            customer_position=customer_position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
        )
        ready_order = OrderState(
            id="READY-ORDER",
            store_id=store.id,
            customer_position=customer_position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
            status=OrderStatus.READY,
        )
        twin.orders.extend((active_order, ready_order))
        twin.dispatch_metrics.record_assignment(
            active_order.id,
            rider.id,
            0.0,
            twin._distance_km(origin, destination),
        )
        current_time = leg_duration_minutes * progress
        if current_time > 0:
            twin.env.run(until=current_time)
        return twin, ready_order, rider, active_order, leg_duration_minutes

    def test_busy_rider_projection_tracks_pickup_leg_progress(self) -> None:
        for progress in (0.0, 0.5, 1.0):
            with self.subTest(progress=progress):
                twin, ready_order, rider, active_order, leg_duration = (
                    self._context_with_busy_rider_at_leg_progress(
                        RiderStatus.TO_PICKUP,
                        progress,
                    )
                )

                context = twin._build_dispatch_context(ready_order)
                snapshot = next(
                    item for item in context.riders if item.id == rider.id
                )
                store = next(
                    item
                    for item in context.stores
                    if item.id == active_order.store_id
                )
                expected_position = (
                    rider.travel_leg_origin[0]
                    + (rider.travel_leg_destination[0] - rider.travel_leg_origin[0])
                    * progress,
                    rider.travel_leg_origin[1]
                    + (rider.travel_leg_destination[1] - rider.travel_leg_origin[1])
                    * progress,
                )
                delivery_minutes = (
                    twin._distance_km(store.position, active_order.customer_position)
                    / twin.config.rider_speed_kmph
                    * 60
                )
                remaining_pickup_minutes = leg_duration * (1 - progress)

                self.assertAlmostEqual(snapshot.position[0], expected_position[0])
                self.assertAlmostEqual(snapshot.position[1], expected_position[1])
                self.assertAlmostEqual(
                    snapshot.projected_available_at_minutes,
                    context.current_time_minutes
                    + remaining_pickup_minutes
                    + delivery_minutes,
                )
                self.assertEqual(
                    snapshot.projected_ending_position,
                    active_order.customer_position,
                )

    def test_busy_rider_projection_tracks_middle_of_delivery_leg(self) -> None:
        twin, ready_order, rider, active_order, leg_duration = (
            self._context_with_busy_rider_at_leg_progress(
                RiderStatus.DELIVERING,
                0.5,
            )
        )

        context = twin._build_dispatch_context(ready_order)
        snapshot = next(item for item in context.riders if item.id == rider.id)

        midpoint = (
            (rider.travel_leg_origin[0] + rider.travel_leg_destination[0]) / 2,
            (rider.travel_leg_origin[1] + rider.travel_leg_destination[1]) / 2,
        )
        self.assertAlmostEqual(snapshot.position[0], midpoint[0])
        self.assertAlmostEqual(snapshot.position[1], midpoint[1])
        self.assertAlmostEqual(
            snapshot.projected_available_at_minutes,
            context.current_time_minutes + leg_duration / 2,
        )
        self.assertEqual(
            snapshot.projected_ending_position,
            active_order.customer_position,
        )

    def test_move_rider_tracks_and_clears_active_travel_leg(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, arrival_rate_per_hour=0)
        )
        rider = twin.riders[0]
        origin = rider.position
        destination = (origin[0] + 0.01, origin[1] + 0.01)
        duration = (
            twin._distance_km(origin, destination)
            / twin.config.rider_speed_kmph
            * 60
        )
        twin.env.process(twin._move_rider(rider, destination))
        twin.env.step()

        self.assertEqual(rider.travel_leg_origin, origin)
        self.assertEqual(rider.travel_leg_destination, destination)
        self.assertEqual(rider.travel_leg_started_at_minutes, 0.0)
        twin.env.run(until=duration + 1e-6)

        self.assertEqual(rider.position, destination)
        self.assertIsNone(rider.travel_leg_origin)
        self.assertIsNone(rider.travel_leg_destination)
        self.assertIsNone(rider.travel_leg_started_at_minutes)

    def test_dispatch_context_does_not_expose_future_generated_orders(self) -> None:
        policy = ContextCapturingBaseline()
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=21,
                arrival_rate_per_hour=120,
            ),
            dispatch_policy=policy,
        ).run()

        context = policy.contexts[0]
        future_orders = [
            order
            for order in result.orders
            if order.created_at > context.current_time_minutes
        ]

        self.assertTrue(future_orders)
        self.assertLessEqual(
            context.ready_order.created_at,
            context.current_time_minutes,
        )
        self.assertFalse(hasattr(context, "orders"))
        self.assertFalse(hasattr(context, "events"))
        self.assertNotIn(future_orders[0].id, repr(context))

    def test_store_selection_context_is_immutable_and_contains_idle_fleet(self) -> None:
        policy = ContextCapturingStorePolicy()
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, arrival_rate_per_hour=0),
            store_selection_policy=policy,
        )
        store = twin.stores[0]
        inventory_before_selection = tuple(sorted(store.inventory.items()))
        order = OrderState(
            id="CONTEXT-ORDER",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=float(twin.env.now),
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)

        twin._select_and_reserve_store(order)
        context = policy.contexts[0]

        self.assertEqual(context.current_time_minutes, order.created_at)
        self.assertEqual(context.order.id, order.id)
        self.assertFalse(hasattr(context.order, "store_id"))
        self.assertEqual(len(context.candidate_stores), len(twin.stores))
        self.assertEqual(
            next(
                item.inventory
                for item in context.candidate_stores
                if item.id == store.id
            ),
            inventory_before_selection,
        )
        self.assertEqual(
            {item.store_id for item in context.picker_workloads},
            {item.id for item in twin.stores},
        )
        self.assertEqual(len(context.riders), len(twin.riders))
        self.assertEqual(len(context.available_riders), len(twin.riders))
        self.assertTrue(
            all(
                rider.projected_available_at_minutes == context.current_time_minutes
                and rider.projected_ending_position == rider.position
                for rider in context.riders
            )
        )

        with self.assertRaises(FrozenInstanceError):
            context.current_time_minutes = -1
        with self.assertRaises(FrozenInstanceError):
            context.order.id = "CHANGED"
        with self.assertRaises(FrozenInstanceError):
            context.candidate_stores[0].inventory = ()
        with self.assertRaises(FrozenInstanceError):
            context.picker_workloads[0].current_time_minutes = -1

    def test_store_selection_context_projects_busy_rider_in_flight(self) -> None:
        policy = ContextCapturingStorePolicy()
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=30, arrival_rate_per_hour=0),
            store_selection_policy=policy,
        )
        store = twin.stores[0]
        customer_position = (store.position[0] + 0.01, store.position[1] + 0.01)
        rider = twin.riders[0]
        origin = (store.position[0] - 0.02, store.position[1])
        rider.position = origin
        rider.status = RiderStatus.TO_PICKUP
        rider.active_order_id = "ACTIVE-ORDER"
        rider.travel_leg_origin = origin
        rider.travel_leg_destination = store.position
        rider.travel_leg_started_at_minutes = 0.0
        twin._available_riders.remove(rider)

        active_order = OrderState(
            id="ACTIVE-ORDER",
            store_id=store.id,
            customer_position=customer_position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0.0,
            status=OrderStatus.ASSIGNED,
        )
        twin.orders.append(active_order)
        pickup_duration = (
            twin._distance_km(origin, store.position)
            / twin.config.rider_speed_kmph
            * 60
        )
        twin.dispatch_metrics.record_assignment(
            active_order.id,
            rider.id,
            0.0,
            twin._distance_km(origin, store.position),
        )
        current_time = pickup_duration / 2
        twin.env.run(until=current_time)

        new_order = OrderState(
            id="NEW-ORDER",
            store_id=store.id,
            customer_position=customer_position,
            lines=(OrderLine("SKU-002", 1),),
            created_at=float(twin.env.now),
        )
        twin.orders.append(new_order)
        twin._transition_order(new_order, OrderStatus.QUEUED)
        twin._select_and_reserve_store(new_order)
        context = policy.contexts[0]
        busy_snapshot = next(
            item for item in context.riders if item.id == rider.id
        )
        expected_position = (
            (origin[0] + store.position[0]) / 2,
            (origin[1] + store.position[1]) / 2,
        )
        delivery_minutes = (
            twin._distance_km(store.position, customer_position)
            / twin.config.rider_speed_kmph
            * 60
        )

        self.assertAlmostEqual(context.current_time_minutes, current_time)
        self.assertEqual(context.order.id, new_order.id)
        self.assertNotIn(rider.id, {item.id for item in context.available_riders})
        self.assertEqual(busy_snapshot.status, RiderStatus.TO_PICKUP.value)
        self.assertAlmostEqual(busy_snapshot.position[0], expected_position[0])
        self.assertAlmostEqual(busy_snapshot.position[1], expected_position[1])
        self.assertAlmostEqual(
            busy_snapshot.projected_available_at_minutes,
            current_time + pickup_duration / 2 + delivery_minutes,
        )
        self.assertEqual(
            busy_snapshot.projected_ending_position,
            customer_position,
        )

    def test_store_selection_context_excludes_future_orders_and_configured_rate(self) -> None:
        policy = ContextCapturingStorePolicy()
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=29,
                arrival_rate_per_hour=600,
            ),
            store_selection_policy=policy,
        )
        store = twin.stores[0]
        future_order = OrderState(
            id="FUTURE-ORDER",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=10.0,
            status=OrderStatus.QUEUED,
            inventory_reserved=True,
            picker_request_submitted=True,
        )
        current_order = OrderState(
            id="CURRENT-ORDER",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-002", 1),),
            created_at=0.0,
        )
        twin.orders.extend((future_order, current_order))
        twin._transition_order(current_order, OrderStatus.QUEUED)

        twin._select_and_reserve_store(current_order)
        context = policy.contexts[0]
        known_picker_orders = {
            work.order_id
            for workload in context.picker_workloads
            for work in (*workload.active_work, *workload.queued_work)
        }

        self.assertEqual(context.current_time_minutes, 0)
        self.assertEqual(context.order.id, current_order.id)
        self.assertNotIn(future_order.id, known_picker_orders)
        self.assertFalse(hasattr(context, "arrival_rate_per_hour"))
        self.assertFalse(hasattr(context, "events"))

    def test_picking_reserves_product_inventory(self) -> None:
        result = run_simulation(
            SimulationConfig(
                duration_minutes=45,
                seed=23,
                arrival_rate_per_hour=48,
            )
        )
        reservations = [
            event for event in result.events if event.event_type == "reserved"
        ]
        store_ids = {store.id for store in result.stores}
        product_ids = {
            product_id
            for store in result.stores
            for product_id in store.inventory
        }

        self.assertTrue(reservations)
        for event in reservations:
            store_id, product_id = event.entity_id.split(":")
            self.assertIn(store_id, store_ids)
            self.assertIn(product_id, product_ids)
        self.assertTrue(
            all(
                quantity >= 0
                for store in result.stores
                for quantity in store.inventory.values()
            )
        )

    def test_stockout_orders_do_not_consume_partial_inventory(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=31,
                arrival_rate_per_hour=60,
            )
        )
        for store in twin.stores:
            for product_id in store.inventory:
                store.inventory[product_id] = 0

        store = twin.stores[0]
        store.inventory["SKU-001"] = 5
        order = OrderState(
            id="TEST-STOCKOUT",
            store_id=store.id,
            customer_position=store.position,
            lines=(
                OrderLine(product_id="SKU-001", quantity=2),
                OrderLine(product_id="SKU-002", quantity=1),
            ),
            created_at=0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))

        twin.env.run(until=twin.config.duration_minutes)

        self.assertEqual(order.status, OrderStatus.OUT_OF_STOCK)
        self.assertEqual(store.inventory["SKU-001"], 5)
        self.assertEqual(store.inventory["SKU-002"], 0)
        self.assertEqual(store.peak_picker_utilization, 1)
        self.assertTrue(
            any(
                event.entity_id == order.id
                and event.event_type == "state_changed"
                and event.details == "picking->out_of_stock"
                for event in twin.events
            )
        )
        self.assertFalse(any(event.event_type == "reserved" for event in twin.events))

    def test_picker_concurrency_respects_capacity_greater_than_one(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=1,
                arrival_rate_per_hour=0,
                pickers_per_store=2,
            )
        )
        orders = self._schedule_orders(twin, "DS-01", count=6)

        twin.env.run(until=twin.config.duration_minutes)

        store = twin.stores[0]
        self.assertEqual(store.peak_picker_utilization, 2)
        self.assertLessEqual(store.peak_picker_utilization, store.picker_capacity)
        self.assertEqual(
            sum(order.status is OrderStatus.PICKING for order in orders),
            store.picker_capacity,
        )

    def test_rider_is_not_assigned_multiple_simultaneous_orders(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=3,
                arrival_rate_per_hour=0,
                pickers_per_store=40,
            )
        )
        store = twin.stores[0]
        destination = (store.position[0] + 0.01, store.position[1])
        orders = self._schedule_orders(
            twin,
            store.id,
            count=40,
            customer_position=destination,
        )

        twin.env.run(until=twin.config.duration_minutes)

        active_orders = [
            order
            for order in orders
            if order.status in {OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT}
        ]
        assigned_rider_ids = [order.assigned_rider_id for order in active_orders]
        self.assertEqual(len(active_orders), len(twin.riders))
        self.assertEqual(len(set(assigned_rider_ids)), len(active_orders))
        self.assertEqual(
            sum(rider.active_order_id is not None for rider in twin.riders),
            len(active_orders),
        )

    def test_orders_can_remain_in_progress_at_simulation_cutoff(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=1, arrival_rate_per_hour=0)
        )
        orders = self._schedule_orders(twin, "DS-01", count=1)

        twin.env.run(until=twin.config.duration_minutes)

        self.assertEqual(twin.env.now, twin.config.duration_minutes)
        self.assertEqual(orders[0].status, OrderStatus.PICKING)
        self.assertIsNone(orders[0].delivered_at)
        self.assertTrue(all(event.time_minutes <= twin.config.duration_minutes for event in twin.events))

    def test_single_picker_capacity_and_duration_are_respected(self) -> None:
        duration_minutes = 30
        result = run_simulation(
            SimulationConfig(
                duration_minutes=duration_minutes,
                seed=11,
                arrival_rate_per_hour=120,
                pickers_per_store=1,
            )
        )

        self.assertTrue(all(order.created_at < duration_minutes for order in result.orders))
        self.assertTrue(all(event.time_minutes <= duration_minutes for event in result.events))
        self.assertTrue(
            all(
                store.peak_picker_utilization <= store.picker_capacity
                for store in result.stores
            )
        )
        self.assertTrue(
            all(
                store.peak_picker_utilization == 1
                for store in result.stores
            )
        )

    def test_zero_arrival_rate_generates_no_orders(self) -> None:
        result = run_simulation(
            SimulationConfig(duration_minutes=15, arrival_rate_per_hour=0)
        )

        self.assertEqual(result.orders, [])
        self.assertEqual(result.summary()["generated_orders"], 0)

    def test_twin_instance_cannot_be_run_twice(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=1, arrival_rate_per_hour=0)
        )
        twin.run()

        with self.assertRaises(RuntimeError):
            twin.run()

    def test_invalid_simulation_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            SimulationConfig(duration_minutes=0)

    def test_picker_capacity_must_be_a_positive_integer(self) -> None:
        for value in (0, -1, True, False, 1.0, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    SimulationConfig(pickers_per_store=value)

    def test_snapshot_capture_preserves_seeded_simulation_results(self) -> None:
        config = SimulationConfig(
            duration_minutes=45,
            seed=29,
            arrival_rate_per_hour=72,
        )
        expected_result = DigitalTwin(config).run()
        expected = expected_result.to_dict()
        snapshots: list[str] = []
        observed = DigitalTwin(config).run(
            snapshot_observer=snapshots.append,
            snapshot_interval_minutes=3,
        )

        self.assertEqual(observed.to_dict(), expected)
        expected_metrics, _, _ = _collect_metrics(expected_result, (), 30)
        observed_metrics, _, _ = _collect_metrics(observed, (), 30)
        self.assertEqual(observed_metrics, expected_metrics)
        self.assertGreater(len(snapshots), 2)
        decoded = [json.loads(snapshot) for snapshot in snapshots]
        self.assertEqual(
            [snapshot["sequence"] for snapshot in decoded],
            list(range(1, len(decoded) + 1)),
        )
        event_indexes = [
            event["index"]
            for snapshot in decoded
            for event in snapshot["events"]
        ]
        self.assertEqual(event_indexes, list(range(len(event_indexes))))
        captured_events = [
            {
                key: value
                for key, value in event.items()
                if key != "index"
            }
            for snapshot in decoded
            for event in snapshot["events"]
        ]
        self.assertEqual(captured_events, expected["events"])
        captured_assignments = [
            assignment
            for snapshot in decoded
            for assignment in snapshot["assignments"]
        ]
        self.assertEqual(
            captured_assignments,
            expected["dispatch"]["assignment_decisions"],
        )
        self.assertEqual(decoded[-1]["simulation_time_minutes"], 45)

    def test_snapshots_include_initial_periodic_and_final_cutoff_frames(self) -> None:
        snapshots: list[str] = []
        DigitalTwin(
            SimulationConfig(duration_minutes=2.5, arrival_rate_per_hour=0)
        ).run(
            snapshot_observer=snapshots.append,
            snapshot_interval_minutes=1,
        )

        decoded = [json.loads(snapshot) for snapshot in snapshots]
        self.assertEqual(
            [snapshot["simulation_time_minutes"] for snapshot in decoded],
            [0, 1, 2, 2.5],
        )
        self.assertEqual(
            [snapshot["sequence"] for snapshot in decoded],
            [1, 2, 3, 4],
        )

    def test_snapshot_interval_must_be_finite_and_positive(self) -> None:
        for interval in (0, -1, float("inf"), float("nan"), True):
            with self.subTest(interval=interval):
                with self.assertRaises(ValueError):
                    DigitalTwin(
                        SimulationConfig(duration_minutes=2, arrival_rate_per_hour=0)
                    ).run(
                        snapshot_observer=lambda payload: None,
                        snapshot_interval_minutes=interval,
                    )

    def test_snapshot_interpolates_pickup_and_customer_travel(self) -> None:
        for status in (RiderStatus.TO_PICKUP, RiderStatus.DELIVERING):
            with self.subTest(status=status):
                twin, _, rider, active_order, _ = (
                    self._context_with_busy_rider_at_leg_progress(status, 0.5)
                )
                snapshot = json.loads(
                    twin._build_snapshot_payload(
                        sequence=1,
                        event_cursor=0,
                        assignment_cursor=0,
                    )
                )
                rider_snapshot = next(
                    item for item in snapshot["riders"] if item["id"] == rider.id
                )
                midpoint = [
                    round(
                        (
                            rider.travel_leg_origin[index]
                            + rider.travel_leg_destination[index]
                        )
                        / 2,
                        6,
                    )
                    for index in range(2)
                ]

                self.assertEqual(rider_snapshot["state"], status.value)
                self.assertFalse(rider_snapshot["available"])
                self.assertEqual(
                    rider_snapshot["active_order_id"],
                    active_order.id,
                )
                self.assertEqual(rider_snapshot["position"], midpoint)
                self.assertEqual(rider_snapshot["travel_leg"]["progress"], 0.5)

    def test_snapshot_contains_picker_workload_and_detached_inventory(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=10, arrival_rate_per_hour=0)
        )
        store = twin.stores[0]
        store.inventory["SKU-001"] = 13
        picking_order = OrderState(
            id="PICKING-ORDER",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 2),),
            created_at=0,
            status=OrderStatus.PICKING,
            picking_started_at_minutes=0,
        )
        queued_order = OrderState(
            id="QUEUED-ORDER",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
            status=OrderStatus.QUEUED,
            picker_request_submitted=True,
        )
        twin.orders.extend((picking_order, queued_order))
        twin.env.run(until=2)

        payload = twin._build_snapshot_payload(
            sequence=1,
            event_cursor=0,
            assignment_cursor=0,
        )
        snapshot = json.loads(payload)
        store_snapshot = next(
            item for item in snapshot["stores"] if item["id"] == store.id
        )
        self.assertEqual(store_snapshot["position"], list(store.position))
        self.assertEqual(store_snapshot["inventory"]["SKU-001"], 13)
        self.assertEqual(
            store_snapshot["picker_workload"]["active_work"],
            [
                {
                    "order_id": "PICKING-ORDER",
                    "work_minutes": 2.75,
                    "started_at_minutes": 0,
                }
            ],
        )
        self.assertEqual(
            store_snapshot["picker_workload"]["queued_work"],
            [{"order_id": "QUEUED-ORDER", "work_minutes": 0.0}],
        )
        self.assertEqual(json.loads(json.dumps(snapshot)), snapshot)

        store.inventory["SKU-001"] = 99
        self.assertEqual(
            json.loads(payload)["stores"][0]["inventory"]["SKU-001"],
            13,
        )


if __name__ == "__main__":
    unittest.main()
