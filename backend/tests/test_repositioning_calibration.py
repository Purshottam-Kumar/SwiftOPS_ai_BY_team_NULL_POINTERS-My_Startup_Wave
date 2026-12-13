import unittest

from app.benchmarking.localized_demand_repositioning_experiment import (
    DEFAULT_SURGE,
    LocalizedScenarioSpec,
)
from app.benchmarking.repositioning_calibration_experiment import (
    CANDIDATE_CONFIGS,
    run_repositioning_calibration,
)
from app.simulation.engine import DigitalTwin, OrderLine, OrderState, OrderStatus, SimulationConfig
from app.simulation.repositioning import RepositioningConfig


class RepositioningCalibrationTests(unittest.TestCase):
    def test_calibration_config_validation(self) -> None:
        with self.assertRaises(ValueError):
            RepositioningConfig(enabled=True, min_surge_ratio=-0.1)
        with self.assertRaises(ValueError):
            RepositioningConfig(enabled=True, max_moves_per_interval=0)
        with self.assertRaises(ValueError):
            RepositioningConfig(enabled=True, repositioning_cost_weight=-1.0)

    def test_cost_aware_gates_suppress_unjustified_moves(self) -> None:
        # High min_surge_ratio blocks repositioning when DS-01 has no surge above baseline.
        cfg = RepositioningConfig(
            enabled=True,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
            min_surge_ratio=1.8,
            cost_aware=True,
            repositioning_cost_weight=0.5,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=1, arrival_rate_per_hour=0),
            repositioning=cfg,
        )
        # Uniform 2 orders at each store in [0, 20] -> surge_ratio == 1.0 < 1.8.
        for store in twin.stores:
            for idx in range(2):
                twin.orders.append(
                    OrderState(
                        id=f"ORD-{store.id}-{idx}",
                        store_id=store.id,
                        customer_position=store.position,
                        lines=(OrderLine("SKU-001", 1),),
                        created_at=10.0 + idx,
                        status=OrderStatus.QUEUED,
                    )
                )
        twin.env.run(until=20.0)
        twin._schedule_repositioning_step(cfg)
        self.assertTrue(all(r.repositioning_count == 0 for r in twin.riders))

    def test_max_moves_per_interval_caps_simultaneous_repositioning(self) -> None:
        cfg = RepositioningConfig(
            enabled=True,
            min_observations=1,
            min_eta_improvement_minutes=0.0,
            max_moves_per_interval=1,
        )
        twin = DigitalTwin(
            SimulationConfig(duration_minutes=60, seed=1, arrival_rate_per_hour=0),
            repositioning=cfg,
        )
        for idx in range(6):
            twin.orders.append(
                OrderState(
                    id=f"ORD-M-{idx}",
                    store_id="DS-01",
                    customer_position=twin.stores[0].position,
                    lines=(OrderLine("SKU-001", 1),),
                    created_at=1.0,
                    status=OrderStatus.QUEUED,
                )
            )
        twin._schedule_repositioning_step(cfg)
        in_flight = [r for r in twin.riders if r.repositioning_target_store_id is not None]
        self.assertLessEqual(len(in_flight), 1)

    def test_calibration_runner_training_and_holdout_splits(self) -> None:
        report = run_repositioning_calibration(
            scenarios=(LocalizedScenarioSpec("surge_15", 15, 24.0, DEFAULT_SURGE),),
            training_seeds=(1, 2),
            holdout_seeds=(21,),
            candidates={
                "no_repositioning": CANDIDATE_CONFIGS["no_repositioning"],
                "balanced_surge": CANDIDATE_CONFIGS["balanced_surge"],
            },
        )
        self.assertEqual(report["training_seeds"], [1, 2])
        self.assertEqual(report["holdout_seeds"], [21])
        self.assertEqual(len(report["training"]["surge_15"]["per_seed"]), 2)
        self.assertEqual(len(report["holdout"]["surge_15"]["per_seed"]), 1)
