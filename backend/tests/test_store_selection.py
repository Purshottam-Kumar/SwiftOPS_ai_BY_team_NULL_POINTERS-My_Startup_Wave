from dataclasses import dataclass
import unittest

from app.optimization.store_selection import (
    BaselineRandomStorePolicy,
    InventoryAwareStoreSelectionPolicy,
)
from app.simulation import (
    DigitalTwin,
    PickerWorkItemSnapshot,
    PickerWorkloadSnapshot,
    SimulationConfig,
)
from app.simulation.engine import OrderLine, OrderState, OrderStatus


@dataclass
class FakeStore:
    id: str
    inventory: dict[str, int]
    position: tuple[float, float] = (0.0, 0.0)
    picker_capacity: int = 1


@dataclass
class FakeLine:
    product_id: str
    quantity: int


@dataclass
class FakeOrder:
    id: str
    store_id: str | None
    lines: tuple[FakeLine, ...]
    customer_position: tuple[float, float] = (0.0, 0.0)


class StoreSelectionPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = InventoryAwareStoreSelectionPolicy()
        self.order = FakeOrder(
            id="ORD-1",
            store_id="DS-03",
            lines=(FakeLine("SKU-001", 2), FakeLine("SKU-002", 1)),
        )

    def _workloads(
        self,
        stores,
        *,
        current_time: float = 0,
        active_work_by_store=None,
        queued_work_by_store=None,
    ) -> tuple[PickerWorkloadSnapshot, ...]:
        active_work_by_store = active_work_by_store or {}
        queued_work_by_store = queued_work_by_store or {}
        return tuple(
            PickerWorkloadSnapshot(
                store_id=store.id,
                current_time_minutes=current_time,
                picker_capacity=store.picker_capacity,
                active_work=active_work_by_store.get(store.id, ()),
                queued_work=queued_work_by_store.get(store.id, ()),
            )
            for store in stores
        )

    def _select(self, stores, **kwargs):
        return self.policy.select_store(
            self.order,
            stores,
            picker_workloads=self._workloads(stores, **kwargs),
            rider_speed_kmph=60,
        )

    def test_missing_sku_rejects_store_and_selects_feasible_alternate(self) -> None:
        stores = (
            FakeStore("DS-01", {"SKU-001": 5}),
            FakeStore("DS-02", {"SKU-001": 5, "SKU-002": 1}),
        )

        result = self._select(stores)

        self.assertEqual(result.selected_store_id, "DS-02")
        self.assertEqual(
            [
                (item.store_id, item.product_id, item.reason)
                for item in result.rejection_reasons
            ],
            [("DS-01", "SKU-002", "missing_sku")],
        )
        rejected_candidate = next(
            candidate for candidate in result.candidates if candidate.store_id == "DS-01"
        )
        self.assertFalse(rejected_candidate.feasible)
        self.assertIsNotNone(rejected_candidate.estimated_picker_wait_minutes)
        self.assertIsNone(rejected_candidate.estimated_fulfillment_time_minutes)
        self.assertEqual(rejected_candidate.selection_reason, "inventory_infeasible")

    def test_insufficient_quantity_rejects_store_without_partial_selection(self) -> None:
        stores = (FakeStore("DS-01", {"SKU-001": 1, "SKU-002": 1}),)

        result = self._select(stores)

        self.assertIsNone(result.selected_store_id)
        self.assertEqual(
            [
                (
                    item.product_id,
                    item.requested_quantity,
                    item.available_quantity,
                    item.reason,
                )
                for item in result.rejection_reasons
            ],
            [("SKU-001", 2, 1, "insufficient_quantity")],
        )

    def test_feasible_alternate_store_is_selected(self) -> None:
        stores = (
            FakeStore("DS-01", {"SKU-001": 1, "SKU-002": 1}),
            FakeStore("DS-02", {"SKU-001": 2, "SKU-002": 1}),
        )

        result = self._select(stores)

        self.assertEqual(result.selected_store_id, "DS-02")
        self.assertEqual(result.rejection_reasons[0].store_id, "DS-01")

    def test_feasible_store_ties_are_broken_by_store_id(self) -> None:
        stores = (
            FakeStore("DS-02", {"SKU-001": 2, "SKU-002": 1}),
            FakeStore("DS-01", {"SKU-001": 2, "SKU-002": 1}),
        )

        result = self._select(stores)

        self.assertEqual(result.selected_store_id, "DS-01")
        self.assertEqual(
            next(
                candidate.selection_reason
                for candidate in result.candidates
                if candidate.store_id == "DS-01"
            ),
            "selected_by_store_id_tiebreak",
        )
        self.assertEqual(
            next(
                candidate.selection_reason
                for candidate in result.candidates
                if candidate.store_id == "DS-02"
            ),
            "tied_but_higher_store_id",
        )

    def test_picker_workload_changes_feasible_store_choice(self) -> None:
        stores = (
            FakeStore("DS-01", {"SKU-001": 2, "SKU-002": 1}),
            FakeStore("DS-02", {"SKU-001": 2, "SKU-002": 1}),
        )
        queued_work = {
            "DS-01": (
                PickerWorkItemSnapshot(
                    order_id="QUEUED",
                    work_minutes=10,
                ),
            )
        }

        result = self._select(
            stores,
            current_time=5,
            queued_work_by_store=queued_work,
        )

        self.assertEqual(result.selected_store_id, "DS-02")
        self.assertEqual(
            next(
                candidate.estimated_picker_wait_minutes
                for candidate in result.candidates
                if candidate.store_id == "DS-01"
            ),
            10,
        )
        self.assertEqual(
            next(
                candidate.estimated_picker_wait_minutes
                for candidate in result.candidates
                if candidate.store_id == "DS-02"
            ),
            0,
        )

    def test_delivery_travel_can_outweigh_picker_wait(self) -> None:
        stores = (
            FakeStore(
                "DS-01",
                {"SKU-001": 2, "SKU-002": 1},
                position=(0.0, 0.0),
            ),
            FakeStore(
                "DS-02",
                {"SKU-001": 2, "SKU-002": 1},
                position=(0.0, 0.1),
            ),
        )
        self.order.customer_position = (0.0, 0.0)
        active_work = {
            "DS-01": (
                PickerWorkItemSnapshot(
                    order_id="ACTIVE",
                    work_minutes=7,
                    started_at_minutes=0,
                ),
            )
        }

        result = self._select(
            stores,
            current_time=4,
            active_work_by_store=active_work,
        )

        self.assertEqual(result.selected_store_id, "DS-01")
        first_candidate = next(
            candidate for candidate in result.candidates if candidate.store_id == "DS-01"
        )
        second_candidate = next(
            candidate for candidate in result.candidates if candidate.store_id == "DS-02"
        )
        self.assertLess(
            first_candidate.estimated_fulfillment_time_minutes,
            second_candidate.estimated_fulfillment_time_minutes,
        )

    def test_reservation_is_atomic_for_simultaneous_orders(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=5,
                arrival_rate_per_hour=0,
                pickers_per_store=1,
            ),
            store_selection_policy=self.policy,
        )
        for store in twin.stores:
            store.inventory = {}
        only_feasible_store = twin.stores[1]
        only_feasible_store.inventory["SKU-001"] = 1

        orders = []
        for index in range(2):
            order = OrderState(
                id=f"TEST-{index}",
                store_id=twin.stores[0].id,
                customer_position=only_feasible_store.position,
                lines=(OrderLine("SKU-001", 1),),
                created_at=0,
            )
            twin.orders.append(order)
            twin._transition_order(order, OrderStatus.QUEUED)
            twin.env.process(twin._fulfil_order(order))
            orders.append(order)

        twin.env.run(until=twin.config.duration_minutes)

        self.assertEqual(only_feasible_store.inventory["SKU-001"], 0)
        self.assertEqual(
            sum(order.inventory_reserved for order in orders),
            1,
        )
        self.assertEqual(
            sum(order.status is OrderStatus.OUT_OF_STOCK for order in orders),
            1,
        )
        self.assertEqual(
            sum(
                decision.selected_store_id == only_feasible_store.id
                for decision in twin.store_selection_decisions
            ),
            1,
        )
        rejected_decision = next(
            decision
            for decision in twin.store_selection_decisions
            if decision.selected_store_id is None
        )
        self.assertTrue(rejected_decision.rejection_reasons)
        self.assertEqual(
            len(
                [
                    event
                    for event in twin.events
                    if event.event_type == "reserved"
                    and event.entity_id.endswith(":SKU-001")
                ]
            ),
            1,
        )

    def test_store_selection_decisions_are_serialized_for_benchmarking(self) -> None:
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=17,
                arrival_rate_per_hour=60,
            ),
            store_selection_policy=self.policy,
        ).run()
        serialized = result.to_dict()["store_selection_decisions"]

        self.assertTrue(result.store_selection_decisions)
        self.assertEqual(len(serialized), len(result.store_selection_decisions))
        self.assertEqual(
            serialized[0]["selected_store_id"],
            result.store_selection_decisions[0].selected_store_id,
        )
        self.assertEqual(serialized[0]["policy_name"], self.policy.name)
        candidates = serialized[0]["candidates"]
        self.assertEqual(
            {candidate["store_id"] for candidate in candidates},
            {store.id for store in result.stores},
        )
        self.assertTrue(
            all(
                candidate["feasible"] is not None
                and "estimated_picker_wait_minutes" in candidate
                and "estimated_fulfillment_time_minutes" in candidate
                and "selection_reason" in candidate
                for candidate in candidates
            )
        )

    def test_baseline_policy_preserves_seeded_random_store_selection(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=17,
                arrival_rate_per_hour=0,
            )
        )
        baseline_policy = BaselineRandomStorePolicy()
        expected = (
            ("DS-02", (("SKU-005", 2), ("SKU-003", 1))),
            ("DS-01", (("SKU-006", 1),)),
            ("DS-03", (("SKU-001", 1), ("SKU-003", 2), ("SKU-004", 1))),
        )

        for expected_store_id, expected_lines in expected:
            order = twin._new_order()
            self.assertEqual(order.store_id, expected_store_id)
            self.assertEqual(
                tuple((line.product_id, line.quantity) for line in order.lines),
                expected_lines,
            )
            self.assertEqual(
                baseline_policy.select_store(
                    order,
                    twin.stores,
                    picker_workloads=tuple(
                        twin.picker_workload_snapshot(store.id)
                        for store in twin.stores
                    ),
                    rider_speed_kmph=twin.config.rider_speed_kmph,
                ).selected_store_id,
                expected_store_id,
            )
            twin.orders.append(order)


if __name__ == "__main__":
    unittest.main()
