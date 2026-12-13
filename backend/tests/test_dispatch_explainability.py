import json
import unittest

from app.optimization.adaptive import AdaptiveDispatcher
from app.optimization.baseline import BaselineDispatcher
from app.optimization.explainability import (
    _find_decision_for_order,
    build_assignment_explanation,
)
from app.optimization.fairness_aware_dispatcher import (
    FairnessAwareCandidateETA,
    FairnessAwareDispatchDecision,
    FairnessAwareDispatcher,
)
from app.optimization.joint_store_rider import JointStoreRiderPolicy
from app.optimization.store_selection import InventoryAwareStoreSelectionPolicy
from app.simulation.engine import (
    DigitalTwin,
    OrderLine,
    OrderState,
    OrderStatus,
    RiderStatus,
    SimulationConfig,
)
from app.simulation.rider_availability import RiderDisruptionConfig


class CustomNeutralDispatcher:
    def select_rider(self, order_id, pickup_position, available_riders):
        del order_id, pickup_position
        return available_riders[0] if available_riders else None


class DispatchExplainabilityTests(unittest.TestCase):
    def test_preferred_store_preserved_and_inventory_rerouting_explained(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=42, arrival_rate_per_hour=0),
            dispatch_policy=BaselineDispatcher(),
            store_selection_policy=InventoryAwareStoreSelectionPolicy(),
        )
        # Deplete DS-01 SKU-001 so an order preferring DS-01 near DS-01 must reroute farther.
        ds01 = next(store for store in twin.stores if store.id == "DS-01")
        ds01.inventory["SKU-001"] = 0
        order = OrderState(
            id="ORD-REROUTE-1",
            store_id="DS-01",
            customer_position=ds01.position,
            lines=(OrderLine(product_id="SKU-001", quantity=1),),
            created_at=0.0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))
        twin.env.run(until=60.0)

        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertNotEqual(order.store_id, "DS-01")
        decision = twin.store_selection_decisions[0]
        self.assertEqual(decision.preferred_store_id, "DS-01")
        self.assertEqual(decision.selected_store_id, order.store_id)
        self.assertEqual(decision.preferred_delivery_distance_km, 0.0)
        self.assertGreater(decision.selected_delivery_distance_km, 0.0)

        explanation = twin.dispatch_metrics.assignments[0].explanation
        self.assertIsNotNone(explanation)
        self.assertEqual(explanation["preferred_store_id"], "DS-01")
        self.assertEqual(explanation["selected_store_id"], order.store_id)
        self.assertIn("preferred_store_insufficient_inventory", explanation["store_reason_codes"])
        self.assertIn("longer_delivery_distance_for_fulfillment", explanation["store_reason_codes"])
        self.assertIn("insufficient inventory", explanation["summary"])

    def test_order_to_decision_matching_uses_order_id_not_last_record(self) -> None:
        decisions = [
            FairnessAwareDispatchDecision(
                order_id="ORD-00001",
                time_minutes=10.0,
                minimum_pickup_eta_minutes=1.0,
                eligible_rider_ids=("R-001",),
                selected_rider_id="R-001",
                candidate_etas=(
                    FairnessAwareCandidateETA("R-001", 0.3, 1.0, 5.0, True),
                ),
            ),
            FairnessAwareDispatchDecision(
                order_id="ORD-00002",
                time_minutes=11.0,
                minimum_pickup_eta_minutes=2.0,
                eligible_rider_ids=("R-002",),
                selected_rider_id="R-002",
                candidate_etas=(
                    FairnessAwareCandidateETA("R-002", 0.6, 2.0, 8.0, True),
                ),
            ),
        ]
        matched = _find_decision_for_order(decisions, "ORD-00001", "R-001")
        self.assertIsNotNone(matched)
        self.assertEqual(matched.order_id, "ORD-00001")
        self.assertEqual(matched.selected_rider_id, "R-001")

    def test_baseline_nearest_rider_and_snapshot_serialization(self) -> None:
        snapshots: list[dict] = []
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=45, seed=7, arrival_rate_per_hour=24),
            dispatch_policy=BaselineDispatcher(),
        )
        result = twin.run(
            snapshot_observer=lambda payload: snapshots.append(json.loads(payload)),
            snapshot_interval_minutes=15.0,
        )
        self.assertGreater(len(result.dispatch_metrics.assignments), 0)
        first_assignment = result.dispatch_metrics.assignments[0]
        self.assertIsNotNone(first_assignment.explanation)
        self.assertEqual(first_assignment.explanation["policy_name"], "baseline")
        self.assertIn("lowest_pickup_distance", first_assignment.explanation["reason_codes"])

        snapshot_explanations = [
            item for snap in snapshots for item in snap["assignment_explanations"]
        ]
        self.assertEqual(len(snapshot_explanations), len(result.dispatch_metrics.assignments))
        self.assertEqual(
            snapshot_explanations[0]["order_id"],
            result.dispatch_metrics.assignments[0].order_id,
        )

    def test_fairness_aware_workload_override_explanation(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=1, arrival_rate_per_hour=0),
            dispatch_policy=FairnessAwareDispatcher(pickup_eta_eligibility_bound_minutes=2.0),
        )
        store = twin.stores[0]
        # Make all riders busy/far except R-001 (at store, high workload) and R-002 (slightly farther, 0 workload).
        for rider in twin.riders:
            rider.cumulative_busy_minutes = 100.0
        r1 = twin.riders[0]
        r2 = twin.riders[1]
        r1.position = store.position
        r1.cumulative_busy_minutes = 50.0
        r2.position = (store.position[0] + 0.002, store.position[1])
        r2.cumulative_busy_minutes = 0.0

        order = OrderState(
            id="ORD-FAIR-1",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine(product_id="SKU-001", quantity=1),),
            created_at=0.0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))
        twin.env.run(until=60.0)

        assignment = twin.dispatch_metrics.assignments[0]
        self.assertEqual(assignment.rider_id, r2.id)
        self.assertIn("lower_eligible_workload", assignment.explanation["reason_codes"])
        self.assertIn("workload was lower", assignment.explanation["summary"])

    def test_adaptive_score_based_explanation(self) -> None:
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=1, arrival_rate_per_hour=0),
            dispatch_policy=AdaptiveDispatcher(),
        )
        store = twin.stores[0]
        for rider in twin.riders:
            rider.cumulative_busy_minutes = 200.0
        twin.riders[0].position = store.position
        twin.riders[0].cumulative_busy_minutes = 180.0
        twin.riders[1].position = (store.position[0] + 0.001, store.position[1])
        twin.riders[1].cumulative_busy_minutes = 0.0

        order = OrderState(
            id="ORD-ADAPT-1",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine(product_id="SKU-001", quantity=1),),
            created_at=0.0,
        )
        twin.orders.append(order)
        twin._transition_order(order, OrderStatus.QUEUED)
        twin.env.process(twin._fulfil_order(order))
        twin.env.run(until=60.0)

        assignment = twin.dispatch_metrics.assignments[0]
        self.assertEqual(assignment.rider_id, twin.riders[1].id)
        self.assertEqual(assignment.explanation["policy_name"], "adaptive")
        self.assertIn("lowest_adaptive_cost", assignment.explanation["reason_codes"])
        self.assertIn("lower_rider_workload", assignment.explanation["reason_codes"])

    def test_unavailable_rider_states_and_neutral_fallback(self) -> None:
        disruption = RiderDisruptionConfig(
            affected_fraction=0.20,
            start_minutes=5.0,
            duration_minutes=15.0,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=7, arrival_rate_per_hour=0),
            dispatch_policy=CustomNeutralDispatcher(),
            rider_disruption=disruption,
        )
        # Advance to t=10 when outage is active, and mark one non-outage rider busy.
        twin.env.run(until=10.0)
        busy_rider = next(
            r for r in twin.riders if r.id not in twin.rider_availability.unavailable_rider_ids
        )
        busy_rider.status = RiderStatus.DELIVERING
        busy_rider.active_order_id = "ORD-BUSY"
        twin._available_riders.remove(busy_rider)

        # Also simulate a return_pending rider.
        rp_rider = next(
            r
            for r in twin.riders
            if r.id not in twin.rider_availability.unavailable_rider_ids and r.id != busy_rider.id
        )
        twin.rider_availability.return_pending_rider_ids.add(rp_rider.id)
        twin._available_riders.remove(rp_rider)

        selected = twin._available_riders[0]
        explanation = build_assignment_explanation(
            order_id="ORD-X",
            selected_rider_id=selected.id,
            pickup_position=twin.stores[0].position,
            pickup_distance_km=0.5,
            rider_speed_kmph=18.0,
            dispatch_policy=twin.dispatch_policy,
            available_riders=tuple(twin._available_riders),
            all_riders=twin.riders,
            rider_availability=twin.rider_availability,
            store_decision=None,
        )
        self.assertEqual(explanation.reason_codes, ("policy_selected",))
        self.assertEqual(
            explanation.summary,
            "Selected according to the active dispatch policy.",
        )
        self.assertEqual(explanation.unavailable_rider_counts["outage_active"], 6)
        self.assertEqual(explanation.unavailable_rider_counts["busy"], 1)
        self.assertEqual(explanation.unavailable_rider_counts["return_pending"], 1)
        self.assertIn(
            {"rider_id": busy_rider.id, "reason": "busy", "active_order_id": "ORD-BUSY"},
            explanation.unavailable_riders,
        )
