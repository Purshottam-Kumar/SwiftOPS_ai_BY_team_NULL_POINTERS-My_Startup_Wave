import time
import unittest

from pydantic import ValidationError

from app.api.routes import (
    get_simulation_results,
    get_simulation_snapshots,
    get_simulation_status,
    submit_simulation,
)
from app.schemas.simulations import (
    RepositioningRequest,
    SimulationConfigRequest,
    SimulationSubmissionRequest,
)
from app.simulation.repositioning import (
    CALIBRATED_REPOSITIONING_STRATEGIES,
    build_calibrated_repositioning_config,
)
from app.simulation_jobs import SimulationJobManager


def _wait_for_status(manager: SimulationJobManager, job_id: str, expected: str) -> None:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        job = manager.get_job(job_id)
        if job is not None and job.status == expected:
            return
        time.sleep(0.01)
    raise AssertionError(f"Job {job_id} did not reach {expected}")


class SimulationRepositioningApiTests(unittest.TestCase):
    def test_schema_defaults_and_validation(self) -> None:
        default_req = SimulationSubmissionRequest()
        self.assertIsNone(default_req.repositioning)

        repo_default = RepositioningRequest()
        self.assertFalse(repo_default.enabled)
        self.assertEqual(repo_default.strategy, "selective_surge")

        for invalid in (
            {"enabled": True, "strategy": "aggressive_ref"},
            {"enabled": True, "strategy": "unknown"},
            {"enabled": "yes"},
            {"enabled": True, "extra_field": 1},
        ):
            with self.subTest(payload=invalid):
                with self.assertRaises(ValidationError):
                    RepositioningRequest.model_validate(invalid)

    def test_strategy_mapping_to_calibrated_configs(self) -> None:
        self.assertEqual(
            build_calibrated_repositioning_config("selective_surge"),
            CALIBRATED_REPOSITIONING_STRATEGIES["selective_surge"],
        )
        self.assertEqual(
            build_calibrated_repositioning_config("balanced_surge"),
            CALIBRATED_REPOSITIONING_STRATEGIES["balanced_surge"],
        )
        with self.assertRaises(ValueError):
            build_calibrated_repositioning_config("aggressive_ref")

    def test_api_default_disabled_and_backward_compatibility(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        try:
            req = SimulationSubmissionRequest(
                config=SimulationConfigRequest(duration_minutes=30, seed=7, arrival_rate_per_hour=24),
            )
            accepted = submit_simulation(req, manager)
            _wait_for_status(manager, accepted.job_id, "completed")
            status = get_simulation_status(accepted.job_id, manager)
            self.assertIsNone(status.repositioning)
            results = get_simulation_results(accepted.job_id, manager)
            self.assertNotIn("repositioning", results.result)
        finally:
            manager.shutdown()

    def test_enabled_repositioning_snapshots_results_and_determinism(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=2)
        try:
            req = SimulationSubmissionRequest(
                config=SimulationConfigRequest(duration_minutes=120, seed=42, arrival_rate_per_hour=36),
                snapshot_interval_minutes=20,
                repositioning=RepositioningRequest(enabled=True, strategy="balanced_surge"),
            )
            first = submit_simulation(req, manager)
            second = submit_simulation(req, manager)
            _wait_for_status(manager, first.job_id, "completed")
            _wait_for_status(manager, second.job_id, "completed")

            status = get_simulation_status(first.job_id, manager)
            self.assertIsNotNone(status.repositioning)
            self.assertTrue(status.repositioning.enabled)
            self.assertEqual(status.repositioning.strategy, "balanced_surge")

            snaps = get_simulation_snapshots(first.job_id, after_sequence=0, manager=manager)
            self.assertGreater(len(snaps.snapshots), 0)
            for snap in snaps.snapshots:
                self.assertIsNotNone(snap.repositioning)
                self.assertTrue(snap.repositioning["enabled"])

            res1 = get_simulation_results(first.job_id, manager)
            res2 = get_simulation_results(second.job_id, manager)
            self.assertEqual(res1.metrics, res2.metrics)
            self.assertEqual(res1.result["repositioning"], res2.result["repositioning"])
            self.assertEqual(res1.result["repositioning"]["strategy"], "balanced_surge")
            self.assertIn("count", res1.result["repositioning"])
            self.assertIn("total_distance_km", res1.result["repositioning"])
            self.assertIn("events", res1.result["repositioning"])
            self.assertIn("active_riders", res1.result["repositioning"])
        finally:
            manager.shutdown()
