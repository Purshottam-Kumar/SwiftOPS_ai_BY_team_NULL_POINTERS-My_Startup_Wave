import json
import unittest

from app.benchmarking.store_selection_benchmark import (
    _collect_store_selection_metrics,
    run_store_selection_benchmark,
)
from app.optimization.baseline import DispatchMetrics
from app.simulation.engine import (
    OrderLine,
    OrderState,
    OrderStatus,
    RiderState,
    SimulationConfig,
    SimulationEvent,
    SimulationResult,
    StoreState,
)


class StoreSelectionBenchmarkTests(unittest.TestCase):
    def test_paired_runs_share_scenarios_and_report_per_seed_results(self) -> None:
        report = run_store_selection_benchmark(
            config=SimulationConfig(
                duration_minutes=45,
                seed=1,
                arrival_rate_per_hour=24,
            ),
            seeds=(3, 5),
            higher_load_arrival_rate_per_hour=48,
        )

        self.assertEqual(
            report["scenario_fairness"]["matched_exogenous_scenario_pairs"],
            4,
        )
        self.assertTrue(report["scenario_fairness"]["fingerprint_matches_required"])
        self.assertEqual(set(report["scenarios"]), {"normal", "higher_load"})
        for scenario in report["scenarios"].values():
            self.assertEqual(len(scenario["per_seed"]), 2)
            for result in scenario["per_seed"]:
                self.assertEqual(
                    result["baseline"]["generated_orders"],
                    result["workload_aware"]["generated_orders"],
                )
                self.assertEqual(
                    result["baseline"]["completed_orders"]
                    + result["baseline"]["unfinished_orders"],
                    result["baseline"]["generated_orders"],
                )
                self.assertIsInstance(result["scenario_fingerprint"], str)
                self.assertEqual(len(result["scenario_fingerprint"]), 64)
        json.dumps(report)

    def test_picker_wait_stockout_and_delivery_metrics_are_calculated(self) -> None:
        config = SimulationConfig(duration_minutes=20, arrival_rate_per_hour=0)
        store = StoreState(
            id="DS-01",
            name="Store",
            position=(0.0, 0.0),
            inventory={},
            picker_capacity=1,
        )
        rider = RiderState(
            id="R-001",
            home_store_id=store.id,
            position=store.position,
        )
        delivered = OrderState(
            id="ORD-DELIVERED",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=0,
            status=OrderStatus.DELIVERED,
            assigned_rider_id=rider.id,
            delivered_at=10,
        )
        stockout = OrderState(
            id="ORD-STOCKOUT",
            store_id=store.id,
            customer_position=store.position,
            lines=(OrderLine("SKU-001", 1),),
            created_at=2,
            status=OrderStatus.OUT_OF_STOCK,
        )
        dispatch_metrics = DispatchMetrics()
        dispatch_metrics.record_assignment(
            delivered.id,
            rider.id,
            time_minutes=2,
            pickup_distance_km=0,
        )
        dispatch_metrics.record_delivery(
            delivered.id,
            rider.id,
            created_at=0,
            delivered_at=10,
        )
        result = SimulationResult(
            config=config,
            stores=[store],
            riders=[rider],
            orders=[delivered, stockout],
            events=[
                SimulationEvent(1, "order", delivered.id, "state_changed", "queued->picking"),
                SimulationEvent(6, "order", stockout.id, "state_changed", "queued->picking"),
            ],
            dispatch_metrics=dispatch_metrics,
            store_selection_decisions=[],
        )

        metrics, _, _ = _collect_store_selection_metrics(result, sla_minutes=30)

        self.assertEqual(metrics["average_delivery_time_minutes"], 10)
        self.assertEqual(metrics["p95_delivery_time_minutes"], 10)
        self.assertEqual(metrics["completed_orders"], 1)
        self.assertEqual(metrics["unfinished_orders"], 1)
        self.assertEqual(metrics["stockout_rate"], 0.5)
        self.assertEqual(metrics["average_picker_wait_minutes"], 2.5)
        self.assertEqual(metrics["picker_wait_observations"], 2)


if __name__ == "__main__":
    unittest.main()
