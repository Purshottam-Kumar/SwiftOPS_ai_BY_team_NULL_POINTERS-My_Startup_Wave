import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.benchmarking.runner import run_benchmark
from app.optimization.baseline import BaselineDispatcher, haversine_distance_km
from app.simulation import DigitalTwin, SimulationConfig
from app.simulation.engine import OrderStatus


class BenchmarkTests(unittest.TestCase):
    def test_policies_receive_same_scenarios_for_each_seed_and_aggregate(self) -> None:
        report = run_benchmark(
            config=SimulationConfig(
                duration_minutes=45,
                arrival_rate_per_hour=48,
            ),
            seeds=(3, 19),
            sla_minutes=25,
        )

        self.assertEqual([run["seed"] for run in report["per_seed"]], [3, 19])
        for run in report["per_seed"]:
            self.assertEqual(len(run["scenario_fingerprint"]), 64)
            self.assertEqual(
                run["baseline"]["generated_orders"],
                run["adaptive"]["generated_orders"],
            )
        self.assertEqual(
            report["aggregate"]["baseline"]["generated_orders"],
            sum(run["baseline"]["generated_orders"] for run in report["per_seed"]),
        )
        self.assertEqual(
            report["aggregate"]["adaptive"]["generated_orders"],
            sum(run["adaptive"]["generated_orders"] for run in report["per_seed"]),
        )
        pooled_delivery_times = []
        for seed in (3, 19):
            simulation = DigitalTwin(
                SimulationConfig(
                    duration_minutes=45,
                    seed=seed,
                    arrival_rate_per_hour=48,
                ),
                dispatch_policy=BaselineDispatcher(),
            ).run()
            pooled_delivery_times.extend(
                order.delivered_at - order.created_at
                for order in simulation.orders
                if order.status is OrderStatus.DELIVERED
            )
        expected_pooled_p95 = sorted(pooled_delivery_times)[
            math.ceil(0.95 * len(pooled_delivery_times)) - 1
        ]
        self.assertAlmostEqual(
            report["aggregate"]["baseline"]["p95_delivery_time_minutes"],
            expected_pooled_p95,
        )

    def test_metrics_and_improvements_match_independent_baseline_calculations(self) -> None:
        config = SimulationConfig(
            duration_minutes=90,
            seed=42,
            arrival_rate_per_hour=60,
        )
        sla_minutes = 30
        benchmark = run_benchmark(config=config, seeds=(42,), sla_minutes=sla_minutes)
        baseline_metrics = benchmark["per_seed"][0]["baseline"]
        simulation = DigitalTwin(config, dispatch_policy=BaselineDispatcher()).run()

        completed_orders = [
            order for order in simulation.orders if order.status is OrderStatus.DELIVERED
        ]
        on_time_orders = [
            order
            for order in completed_orders
            if order.delivered_at - order.created_at <= sla_minutes
        ]
        assignments = {
            assignment.order_id: assignment
            for assignment in simulation.dispatch_metrics.assignments
        }
        stores = {store.id: store for store in simulation.stores}
        total_distance = sum(
            assignments[order.id].pickup_distance_km
            + haversine_distance_km(stores[order.store_id].position, order.customer_position)
            for order in completed_orders
        )
        expected_average_delivery_time = sum(
            order.delivered_at - order.created_at for order in completed_orders
        ) / len(completed_orders)
        expected_p95_delivery_time = sorted(
            order.delivered_at - order.created_at for order in completed_orders
        )[math.ceil(0.95 * len(completed_orders)) - 1]
        expected_sla_rate = len(on_time_orders) / len(simulation.orders)
        expected_average_distance = total_distance / len(completed_orders)
        expected_utilization = simulation.dispatch_metrics.summary(
            config.duration_minutes,
            [rider.id for rider in simulation.riders],
        )["fleet_utilization"]

        self.assertEqual(baseline_metrics["completed_orders"], len(completed_orders))
        self.assertEqual(
            baseline_metrics["unfinished_orders"],
            len(simulation.orders) - len(completed_orders),
        )
        self.assertAlmostEqual(
            baseline_metrics["average_delivery_time_minutes"],
            expected_average_delivery_time,
        )
        self.assertAlmostEqual(
            baseline_metrics["p95_delivery_time_minutes"],
            expected_p95_delivery_time,
        )
        self.assertEqual(
            benchmark["aggregate"]["baseline"]["p95_delivery_time_minutes"],
            baseline_metrics["p95_delivery_time_minutes"],
        )
        self.assertAlmostEqual(
            baseline_metrics["sla_achievement_rate"],
            expected_sla_rate,
        )
        self.assertAlmostEqual(
            baseline_metrics["average_delivery_distance_km"],
            expected_average_distance,
        )
        self.assertEqual(baseline_metrics["rider_utilization"], expected_utilization)
        self.assertEqual(
            baseline_metrics["dispatch_decision_count"],
            len(simulation.dispatch_metrics.assignments),
        )
        self.assertEqual(
            benchmark["per_seed"][0]["improvement_percentages"][
                "average_delivery_time_minutes"
            ],
            round(
                (
                    baseline_metrics["average_delivery_time_minutes"]
                    - benchmark["per_seed"][0]["adaptive"]["average_delivery_time_minutes"]
                )
                / baseline_metrics["average_delivery_time_minutes"]
                * 100,
                4,
            ),
        )

    def test_benchmark_report_is_json_exportable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "benchmark.json"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "app.benchmarking",
                    "--duration-minutes",
                    "15",
                    "--arrival-rate-per-hour",
                    "0",
                    "--seeds",
                    "5",
                    "--output",
                    str(output_path),
                ],
                check=True,
                cwd=Path(__file__).parents[1],
                capture_output=True,
                text=True,
            )

            report = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(report["configuration"]["seeds"], [5])
        self.assertEqual(len(report["per_seed"]), 1)
        self.assertIn("aggregate", report)


if __name__ == "__main__":
    unittest.main()
