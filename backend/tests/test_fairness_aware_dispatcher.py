import math
import unittest

from app.optimization.dispatch_context import (
    DispatchContext,
    OrderLineSnapshot,
    ReadyOrderSnapshot,
    RiderSnapshot,
    StoreLocation,
)
from app.optimization.fairness_aware_dispatcher import FairnessAwareDispatcher
from app.simulation import DigitalTwin, SimulationConfig


class FairnessAwareDispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StoreLocation("DS-01", "Store", (0.0, 0.0))
        self.ready_order = ReadyOrderSnapshot(
            id="ORD-READY",
            created_at=10,
            store=self.store,
            customer_position=(0.0, 0.01),
            lines=(OrderLineSnapshot("SKU-001", 1),),
            status="ready",
        )

    def _rider(
        self,
        rider_id: str,
        pickup_eta_minutes: float,
        busy_minutes: float,
    ) -> RiderSnapshot:
        longitude = math.degrees(pickup_eta_minutes / 6371)
        position = (0.0, longitude)
        return RiderSnapshot(
            id=rider_id,
            position=position,
            status="available",
            active_order_id=None,
            cumulative_busy_minutes=busy_minutes,
            active_busy_minutes=0,
            projected_available_at_minutes=10,
            projected_ending_position=position,
        )

    def _context(
        self,
        riders: tuple[RiderSnapshot, ...],
        *,
        available_riders: tuple[RiderSnapshot, ...] | None = None,
    ) -> DispatchContext:
        return DispatchContext(
            current_time_minutes=10,
            ready_order=self.ready_order,
            available_riders=(
                riders if available_riders is None else available_riders
            ),
            riders=riders,
            stores=(self.store,),
            rider_speed_kmph=60,
            sla_minutes=30,
        )

    def test_excludes_rider_outside_one_minute_pickup_eta_bound(self) -> None:
        nearest = self._rider("R-NEAREST", 0.0, 100)
        inside_bound = self._rider("R-INSIDE", 0.9, 10)
        outside_bound = self._rider("R-OUTSIDE", 1.01, 0)
        dispatcher = FairnessAwareDispatcher()

        selected = dispatcher.select_rider_from_context(
            self._context((nearest, inside_bound, outside_bound))
        )
        decision = dispatcher.decisions[0]
        candidates = {item.rider_id: item for item in decision.candidate_etas}

        self.assertEqual(selected.id, inside_bound.id)
        self.assertEqual(
            set(decision.eligible_rider_ids),
            {nearest.id, inside_bound.id},
        )
        self.assertFalse(candidates[outside_bound.id].fairness_eligible)

    def test_selects_less_busy_rider_within_pickup_eta_bound(self) -> None:
        nearest = self._rider("R-NEAREST", 0.0, 80)
        less_busy = self._rider("R-LESS-BUSY", 0.75, 12)
        dispatcher = FairnessAwareDispatcher()

        selected = dispatcher.select_rider_from_context(
            self._context((nearest, less_busy))
        )

        self.assertEqual(selected.id, less_busy.id)

    def test_pickup_eta_breaks_ties_in_busy_time(self) -> None:
        farther = self._rider("R-FARTHER", 0.8, 30)
        nearer = self._rider("R-NEARER", 0.2, 30)
        dispatcher = FairnessAwareDispatcher()

        selected = dispatcher.select_rider_from_context(
            self._context((farther, nearer))
        )

        self.assertEqual(selected.id, nearer.id)

    def test_rider_id_breaks_complete_ties(self) -> None:
        higher_id = self._rider("R-002", 0.4, 30)
        lower_id = self._rider("R-001", 0.4, 30)
        dispatcher = FairnessAwareDispatcher()

        selected = dispatcher.select_rider_from_context(
            self._context((higher_id, lower_id))
        )

        self.assertEqual(selected.id, lower_id.id)

    def test_no_available_riders_returns_none_and_records_empty_decision(self) -> None:
        busy = RiderSnapshot(
            id="R-BUSY",
            position=(0.0, 0.0),
            status="delivering",
            active_order_id="ORD-ACTIVE",
            cumulative_busy_minutes=20,
            active_busy_minutes=5,
            projected_available_at_minutes=20,
            projected_ending_position=(0.0, 0.02),
        )
        dispatcher = FairnessAwareDispatcher()

        selected = dispatcher.select_rider_from_context(
            self._context((busy,), available_riders=())
        )
        decision = dispatcher.decisions[0]

        self.assertIsNone(selected)
        self.assertIsNone(decision.selected_rider_id)
        self.assertIsNone(decision.minimum_pickup_eta_minutes)
        self.assertEqual(decision.eligible_rider_ids, ())
        self.assertEqual(decision.candidate_etas, ())

    def test_decisions_are_deterministic_and_include_candidate_diagnostics(self) -> None:
        riders = (
            self._rider("R-003", 0.8, 20),
            self._rider("R-001", 0.0, 50),
            self._rider("R-002", 0.5, 10),
        )
        dispatcher = FairnessAwareDispatcher()
        context = self._context(riders)

        first = dispatcher.select_rider_from_context(context)
        second = dispatcher.select_rider_from_context(context)

        self.assertEqual(first.id, second.id)
        self.assertEqual(dispatcher.decisions[0], dispatcher.decisions[1])
        self.assertEqual(
            {item.rider_id for item in dispatcher.decisions[0].candidate_etas},
            {rider.id for rider in riders},
        )
        self.assertEqual(
            dispatcher.decisions[0].selected_rider_id,
            "R-002",
        )
        self.assertEqual(
            dispatcher.decisions[0].to_dict()["selected_rider_id"],
            "R-002",
        )

    def test_zero_minute_bound_matches_baseline_tie_breaking(self) -> None:
        higher_id = self._rider("R-002", 0.4, 0)
        lower_id = self._rider("R-001", 0.4, 50)
        dispatcher = FairnessAwareDispatcher(
            pickup_eta_eligibility_bound_minutes=0
        )

        selected = dispatcher.select_rider_from_context(
            self._context((higher_id, lower_id))
        )

        self.assertEqual(selected.id, lower_id.id)

    def test_rejects_invalid_pickup_eta_eligibility_bounds(self) -> None:
        for bound in (-0.1, math.nan, math.inf):
            with self.subTest(bound=bound):
                with self.assertRaises(ValueError):
                    FairnessAwareDispatcher(
                        pickup_eta_eligibility_bound_minutes=bound
                    )

    def test_dispatcher_integrates_with_digital_twin_context_path(self) -> None:
        dispatcher = FairnessAwareDispatcher()
        result = DigitalTwin(
            SimulationConfig(
                duration_minutes=45,
                seed=19,
                arrival_rate_per_hour=48,
            ),
            dispatch_policy=dispatcher,
        ).run()
        assignments = {
            item.order_id: item.rider_id
            for item in result.dispatch_metrics.assignments
        }

        self.assertTrue(dispatcher.decisions)
        for decision in dispatcher.decisions:
            self.assertEqual(
                decision.selected_rider_id,
                assignments[decision.order_id],
            )
            self.assertTrue(decision.candidate_etas)
            self.assertIn(
                decision.selected_rider_id,
                decision.eligible_rider_ids,
            )


if __name__ == "__main__":
    unittest.main()
