from dataclasses import dataclass
import unittest

from app.optimization.baseline import haversine_distance_km
from app.optimization.dispatch_context import (
    CandidateStoreSnapshot,
    DispatchContext,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
    StoreSelectionContext,
    StoreSelectionOrderSnapshot,
)
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.store_selection import (
    InventoryRejection,
    StoreSelectionCandidate,
)
from app.simulation.picker_workload import (
    PickerWorkItemSnapshot,
    PickerWorkloadSnapshot,
)
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import OrderLine, OrderState, OrderStatus


@dataclass
class FakeStore:
    id: str
    inventory: dict[str, int]
    position: tuple[float, float]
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
    customer_position: tuple[float, float]


class JointStoreRiderPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = JointStoreRiderPolicy()
        self.order = FakeOrder(
            id="ORDER-1",
            store_id="STORE-A",
            lines=(FakeLine("SKU-001", 1),),
            customer_position=(0.0, 0.02),
        )

    def _workloads(self, stores, queued_work_by_store=None):
        queued_work_by_store = queued_work_by_store or {}
        return tuple(
            PickerWorkloadSnapshot(
                store_id=store.id,
                current_time_minutes=0,
                picker_capacity=store.picker_capacity,
                active_work=(),
                queued_work=queued_work_by_store.get(store.id, ()),
            )
            for store in stores
        )

    def _rider(
        self,
        rider_id,
        position,
        *,
        status="available",
        active_order_id=None,
        available_at=0,
        ending_position=None,
    ):
        return RiderSnapshot(
            id=rider_id,
            position=position,
            status=status,
            active_order_id=active_order_id,
            cumulative_busy_minutes=0,
            active_busy_minutes=0,
            projected_available_at_minutes=available_at,
            projected_ending_position=ending_position or position,
        )

    def _context(
        self,
        stores,
        workloads,
        riders,
        *,
        current_time=0,
        rider_speed=60,
    ):
        return StoreSelectionContext(
            current_time_minutes=current_time,
            order=StoreSelectionOrderSnapshot(
                id=self.order.id,
                created_at=current_time,
                customer_position=self.order.customer_position,
                lines=tuple(
                    OrderLineSnapshot(line.product_id, line.quantity)
                    for line in self.order.lines
                ),
                status="queued",
            ),
            candidate_stores=tuple(
                CandidateStoreSnapshot(
                    id=store.id,
                    name=store.id,
                    position=store.position,
                    inventory=tuple(sorted(store.inventory.items())),
                    picker_capacity=store.picker_capacity,
                )
                for store in stores
            ),
            picker_workloads=tuple(workloads),
            available_riders=tuple(
                rider for rider in riders if rider.status == "available"
            ),
            riders=tuple(riders),
            rider_speed_kmph=rider_speed,
        )

    def _select(self, stores, workloads, riders, *, current_time=0, rider_speed=60):
        context = self._context(
            stores,
            workloads,
            riders,
            current_time=current_time,
            rider_speed=rider_speed,
        )
        result = self.policy.select_store(
            self.order,
            stores,
            picker_workloads=workloads,
            rider_speed_kmph=rider_speed,
            context=context,
        )
        return result, context

    def test_inventory_rejection_excludes_infeasible_store(self) -> None:
        stores = (
            FakeStore("STORE-A", {"SKU-001": 0}, (0.0, 0.0)),
            FakeStore("STORE-B", {"SKU-001": 2}, (0.0, 0.1)),
        )
        workloads = self._workloads(stores)
        rider = self._rider("R-1", (0.0, 0.1))

        result, _ = self._select(stores, workloads, (rider,))

        self.assertEqual(result.selected_store_id, "STORE-B")
        self.assertEqual(
            result.rejection_reasons,
            (
                InventoryRejection(
                    store_id="STORE-A",
                    product_id="SKU-001",
                    requested_quantity=1,
                    available_quantity=0,
                    reason="insufficient_quantity",
                ),
            ),
        )
        rejected = next(
            item for item in result.candidates if item.store_id == "STORE-A"
        )
        self.assertFalse(rejected.feasible)
        self.assertIsNone(rejected.estimated_fulfillment_time_minutes)
        self.assertEqual(stores[1].inventory["SKU-001"], 2)

    def test_store_rider_and_picker_tradeoff_selects_jointly_faster_store(self) -> None:
        stores = (
            FakeStore("STORE-A", {"SKU-001": 5}, (0.0, 0.0)),
            FakeStore("STORE-B", {"SKU-001": 5}, (0.0, 0.1)),
        )
        workloads = self._workloads(
            stores,
            queued_work_by_store={
                "STORE-B": (
                    PickerWorkItemSnapshot(
                        order_id="QUEUED",
                        work_minutes=2,
                    ),
                )
            },
        )
        rider = self._rider("R-1", (0.0, 0.1))

        result, _ = self._select(stores, workloads, (rider,))

        store_a = next(
            item for item in result.candidates if item.store_id == "STORE-A"
        )
        store_b = next(
            item for item in result.candidates if item.store_id == "STORE-B"
        )
        self.assertEqual(result.selected_store_id, "STORE-B")
        self.assertEqual(store_b.estimated_picker_wait_minutes, 2)
        self.assertEqual(store_b.estimated_rider_response_minutes, 0)
        self.assertEqual(store_b.preferred_rider_id, "R-1")
        self.assertLess(
            store_b.estimated_fulfillment_time_minutes,
            store_a.estimated_fulfillment_time_minutes,
        )
        self.assertEqual(stores[1].inventory["SKU-001"], 5)

    def test_busy_rider_response_uses_projected_availability_and_ending_position(self) -> None:
        stores = (
            FakeStore("STORE-A", {"SKU-001": 5}, (0.0, 0.0)),
            FakeStore("STORE-B", {"SKU-001": 5}, (0.0, 0.1)),
        )
        workloads = self._workloads(stores)
        pick_duration = 1.5 + 0.75 + 0.25
        ready_at = 10 + pick_duration
        busy_rider = self._rider(
            "R-BUSY",
            (0.0, 0.05),
            status="delivering",
            active_order_id="ACTIVE",
            available_at=ready_at + 1.5,
            ending_position=stores[1].position,
        )
        idle_rider = self._rider("R-IDLE", stores[0].position, available_at=10)
        self.order.customer_position = stores[1].position

        result, _ = self._select(
            stores,
            workloads,
            (busy_rider, idle_rider),
            current_time=10,
        )

        store_b = next(
            item for item in result.candidates if item.store_id == "STORE-B"
        )
        self.assertEqual(result.selected_store_id, "STORE-B")
        self.assertEqual(store_b.preferred_rider_id, "R-BUSY")
        self.assertAlmostEqual(store_b.estimated_rider_response_minutes, 1.5)

    def test_dispatch_ignores_stale_preferred_rider_and_reselects_currently_available(self) -> None:
        store = FakeStore("STORE-A", {"SKU-001": 5}, (0.0, 0.0))
        workloads = self._workloads((store,))
        original_preferred = self._rider("R-1", store.position)
        alternate = self._rider("R-2", (0.0, 0.1))
        selection, _ = self._select(
            (store,),
            workloads,
            (original_preferred, alternate),
        )
        candidate = selection.candidates[0]
        self.assertEqual(candidate.preferred_rider_id, "R-1")

        busy_preferred = self._rider(
            "R-1",
            store.position,
            status="to_pickup",
            active_order_id="OTHER-ORDER",
            available_at=20,
        )
        fresh_rider = self._rider("R-2", (0.0, 0.001))
        store_location = StoreLocation(store.id, store.id, store.position)
        dispatch_context = DispatchContext(
            current_time_minutes=5,
            ready_order=ReadyOrderSnapshot(
                id=self.order.id,
                created_at=0,
                store=store_location,
                customer_position=self.order.customer_position,
                lines=(OrderLineSnapshot("SKU-001", 1),),
                status="ready",
            ),
            available_riders=(fresh_rider,),
            riders=(busy_preferred, fresh_rider),
            stores=(store_location,),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

        selected_rider = self.policy.select_rider_from_context(dispatch_context)

        self.assertIs(selected_rider, fresh_rider)

    def test_candidate_total_is_picker_wait_pick_rider_response_and_delivery(self) -> None:
        stores = (FakeStore("STORE-A", {"SKU-001": 5}, (0.0, 0.0)),)
        workloads = self._workloads(stores)
        rider = self._rider("R-1", (0.0, 0.01))

        result, context = self._select(stores, workloads, (rider,))
        candidate: StoreSelectionCandidate = result.candidates[0]
        pickup = candidate.estimated_rider_response_minutes
        delivery = (
            haversine_distance_km(
                stores[0].position,
                self.order.customer_position,
            )
            / context.rider_speed_kmph
            * 60
        )

        self.assertAlmostEqual(
            candidate.estimated_fulfillment_time_minutes,
            candidate.estimated_picker_wait_minutes + 2.5 + pickup + delivery,
            places=5,
        )

    def test_policy_is_separately_selectable_and_serializes_candidate_diagnostics(self) -> None:
        policy = JointStoreRiderPolicy()
        twin = DigitalTwin(
            SimulationConfig(
                duration_minutes=30,
                seed=41,
                arrival_rate_per_hour=0,
            ),
            dispatch_policy=policy,
            store_selection_policy=policy,
        )
        store = twin.stores[0]
        order = OrderState(
            id="JOINT-ORDER",
            store_id=store.id,
            customer_position=(
                store.position[0] + 0.005,
                store.position[1] + 0.005,
            ),
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))

        result = twin.run()
        decision = result.store_selection_decisions[0]
        serialized = result.to_dict()["store_selection_decisions"][0]["candidates"]

        self.assertEqual(decision.policy_name, "joint_store_rider")
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertEqual(len(serialized), len(decision.candidates))
        self.assertTrue(
            all(
                candidate.preferred_rider_id is not None
                and candidate.estimated_rider_response_minutes is not None
                and candidate.estimated_fulfillment_time_minutes is not None
                for candidate in decision.candidates
            )
        )
        self.assertTrue(
            all(
                "preferred_rider_id" in candidate
                and "estimated_rider_response_minutes" in candidate
                and "estimated_fulfillment_time_minutes" in candidate
                for candidate in serialized
            )
        )

