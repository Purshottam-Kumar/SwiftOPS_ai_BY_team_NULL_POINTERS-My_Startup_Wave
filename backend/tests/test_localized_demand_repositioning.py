import unittest
from statistics import mean

from app.benchmarking.localized_demand_repositioning_experiment import (
    DEFAULT_SURGE,
    LocalizedScenarioSpec,
    run_localized_demand_repositioning_experiment,
)
from app.simulation.engine import DemandSurgeConfig, DigitalTwin, SimulationConfig
from app.simulation.repositioning import RepositioningConfig


class LocalizedDemandRepositioningTests(unittest.TestCase):
    def test_demand_surge_config_validation_and_default_uniform(self) -> None:
        with self.assertRaises(ValueError):
            DemandSurgeConfig(enabled=True, start_minutes=50, end_minutes=50)
        with self.assertRaises(ValueError):
            DemandSurgeConfig(enabled=True, target_store_probability=1.2)

        config = SimulationConfig(duration_minutes=150, seed=42, arrival_rate_per_hour=24)
        base_orders = [
            (o.id, o.store_id, o.created_at, o.customer_position)
            for o in DigitalTwin(config).run().orders
        ]
        disabled_surge_orders = [
            (o.id, o.store_id, o.created_at, o.customer_position)
            for o in DigitalTwin(config, demand_surge=DemandSurgeConfig(enabled=False)).run().orders
        ]
        self.assertEqual(base_orders, disabled_surge_orders)

    def test_surge_concentrates_orders_at_target_store_within_window(self) -> None:
        config = SimulationConfig(duration_minutes=180, seed=10, arrival_rate_per_hour=60)
        result = DigitalTwin(
            config,
            demand_surge=DemandSurgeConfig(
                enabled=True,
                target_store_id="DS-01",
                start_minutes=60.0,
                end_minutes=120.0,
                target_store_probability=0.90,
            ),
        ).run()
        in_window = [o for o in result.orders if 60.0 <= o.created_at < 120.0]
        ds01_share = sum(1 for o in in_window if o.store_id == "DS-01") / len(in_window)
        self.assertGreater(ds01_share, 0.75)

    def test_paired_experiment_reproducibility_fingerprints_and_aggregation(self) -> None:
        scenarios = (
            LocalizedScenarioSpec("uniform", 30, 24.0, None),
            LocalizedScenarioSpec("surge_15", 15, 24.0, DEFAULT_SURGE),
        )
        first = run_localized_demand_repositioning_experiment(
            scenarios=scenarios,
            seeds=(1, 2),
        )
        second = run_localized_demand_repositioning_experiment(
            scenarios=scenarios,
            seeds=(1, 2),
        )
        self.assertEqual(first["scenarios"], second["scenarios"])

        for name in first["scenario_order"]:
            per_seed = first["scenarios"][name]["per_seed"]
            for entry in per_seed:
                self.assertEqual(len(entry["demand_fingerprint"]), 64)
                self.assertEqual(entry["repositioning_off"]["repositioning_count"], 0)
                self.assertEqual(entry["repositioning_off"]["repositioning_distance_km"], 0.0)
            agg_on = first["scenarios"][name]["aggregate"]["repositioning_on"]
            expected_mean_comp = mean(
                entry["repositioning_on"]["completed_orders"] for entry in per_seed
            )
            self.assertAlmostEqual(agg_on["completed_orders"]["mean"], expected_mean_comp, places=5)
