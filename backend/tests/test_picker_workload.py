from dataclasses import FrozenInstanceError
import unittest

from app.simulation import (
    DigitalTwin,
    PickerWorkItemSnapshot,
    PickerWorkloadSnapshot,
    SimulationConfig,
    calculate_pick_duration,
    estimate_picker_wait,
)
from app.simulation.engine import OrderLine, OrderState, OrderStatus


class PickerWorkloadTests(unittest.TestCase):
    def test_idle_picker_has_zero_wait(self) -> None:
        snapshot = PickerWorkloadSnapshot(
            store_id="DS-01",
            current_time_minutes=4,
            picker_capacity=2,
            active_work=(),
            queued_work=(),
        )

        estimate = estimate_picker_wait(snapshot)

        self.assertEqual(estimate.predicted_wait_minutes, 0)
        self.assertEqual(estimate.active_remaining_work_minutes, ())
        self.assertEqual(estimate.queued_work_minutes, ())
        self.assertEqual(estimate.picker_available_in_minutes, (0, 0))

    def test_busy_picker_wait_uses_remaining_active_work(self) -> None:
        snapshot = PickerWorkloadSnapshot(
            store_id="DS-01",
            current_time_minutes=6,
            picker_capacity=1,
            active_work=(
                PickerWorkItemSnapshot(
                    order_id="ACTIVE",
                    work_minutes=10,
                    started_at_minutes=2,
                ),
            ),
            queued_work=(),
        )

        estimate = estimate_picker_wait(snapshot)

        self.assertEqual(
            estimate.active_remaining_work_minutes,
            (("ACTIVE", 6),),
        )
        self.assertEqual(estimate.predicted_wait_minutes, 6)

    def test_wait_includes_work_already_queued(self) -> None:
        snapshot = PickerWorkloadSnapshot(
            store_id="DS-01",
            current_time_minutes=2,
            picker_capacity=1,
            active_work=(
                PickerWorkItemSnapshot(
                    order_id="ACTIVE",
                    work_minutes=4,
                    started_at_minutes=0,
                ),
            ),
            queued_work=(
                PickerWorkItemSnapshot(order_id="QUEUED", work_minutes=3),
            ),
        )

        estimate = estimate_picker_wait(snapshot)

        self.assertEqual(estimate.total_queued_work_minutes, 3)
        self.assertEqual(estimate.predicted_wait_minutes, 5)

    def test_multiple_pickers_schedule_queued_work_on_earliest_slot(self) -> None:
        snapshot = PickerWorkloadSnapshot(
            store_id="DS-01",
            current_time_minutes=3,
            picker_capacity=2,
            active_work=(
                PickerWorkItemSnapshot(
                    order_id="ACTIVE-1",
                    work_minutes=5,
                    started_at_minutes=0,
                ),
                PickerWorkItemSnapshot(
                    order_id="ACTIVE-2",
                    work_minutes=8,
                    started_at_minutes=0,
                ),
            ),
            queued_work=(
                PickerWorkItemSnapshot(order_id="QUEUED-1", work_minutes=3),
                PickerWorkItemSnapshot(order_id="QUEUED-2", work_minutes=4),
            ),
        )

        estimate = estimate_picker_wait(snapshot)

        self.assertEqual(estimate.picker_available_in_minutes, (5, 9))
        self.assertEqual(estimate.predicted_wait_minutes, 5)

    def test_estimation_reuses_pick_duration_and_snapshot_is_immutable(self) -> None:
        lines = (OrderLine("SKU-001", 2), OrderLine("SKU-002", 1))
        snapshot = PickerWorkloadSnapshot(
            store_id="DS-01",
            current_time_minutes=0,
            picker_capacity=1,
            active_work=(),
            queued_work=(
                PickerWorkItemSnapshot(
                    order_id="QUEUED",
                    work_minutes=calculate_pick_duration(lines),
                ),
            ),
        )

        self.assertEqual(calculate_pick_duration(lines), 3.75)
        with self.assertRaises(FrozenInstanceError):
            snapshot.current_time_minutes = 2
        self.assertEqual(estimate_picker_wait(snapshot).predicted_wait_minutes, 3.75)

    def test_simulation_cutoff_snapshot_uses_only_current_active_and_queued_work(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=1,
                arrival_rate_per_hour=0,
                pickers_per_store=1,
            )
        )
        store = twin.stores[0]
        store.inventory["SKU-001"] = 10
        orders = []
        for index in range(2):
            order = OrderState(
                id=f"TEST-{index}",
                store_id=store.id,
                customer_position=store.position,
                lines=(OrderLine("SKU-001", 1),),
                created_at=0,
            )
            twin.orders.append(order)
            twin._transition_order(order, OrderStatus.QUEUED)
            twin.env.process(twin._fulfil_order(order))
            orders.append(order)

        twin.env.run(until=twin.config.duration_minutes)

        snapshot = twin.picker_workload_snapshot(store.id)
        estimate = estimate_picker_wait(snapshot)

        self.assertEqual(snapshot.current_time_minutes, 1)
        self.assertEqual([item.order_id for item in snapshot.active_work], [orders[0].id])
        self.assertEqual([item.order_id for item in snapshot.queued_work], [orders[1].id])
        self.assertEqual(
            estimate.active_remaining_work_minutes,
            ((orders[0].id, 1.5),),
        )
        self.assertEqual(estimate.predicted_wait_minutes, 4)

        future_order = OrderState(
            id="FUTURE",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=2,
            status=OrderStatus.QUEUED,
            picker_request_submitted=True,
        )
        twin.orders.append(future_order)
        snapshot_without_future = twin.picker_workload_snapshot(store.id)

        self.assertNotIn(
            future_order.id,
            [item.order_id for item in snapshot_without_future.queued_work],
        )


if __name__ == "__main__":
    unittest.main()
