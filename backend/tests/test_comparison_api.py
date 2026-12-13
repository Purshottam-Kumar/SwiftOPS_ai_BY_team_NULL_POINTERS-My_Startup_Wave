import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import (
    get_comparison_results,
    get_comparison_status,
    submit_comparison,
    submit_simulation,
)
from app.schemas.simulations import (
    ComparisonSubmissionRequest,
    SimulationConfigRequest,
    SimulationSubmissionRequest,
)
from app.simulation_jobs import SimulationJobManager


def _comparison_request(
    policies: list[str] | None = None,
) -> ComparisonSubmissionRequest:
    return ComparisonSubmissionRequest.model_validate(
        {
            "config": {
                "duration_minutes": 15,
                "seed": 11,
                "arrival_rate_per_hour": 24,
            },
            "policies": policies or ["baseline", "adaptive"],
            "sla_minutes": 30,
        }
    )


def _wait_for_comparison_status(
    manager: SimulationJobManager,
    job_id: str,
    expected_status: str,
    timeout_seconds: float = 10,
):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        job = manager.get_comparison(job_id)
        if job is not None and job.status == expected_status:
            return job
        time.sleep(0.01)
    raise AssertionError(f"Comparison job {job_id} did not reach {expected_status}")


class ComparisonApiTests(unittest.TestCase):
    def test_request_schema_validation_policies_and_sla(self) -> None:
        invalid_payloads = (
            {"policies": []},
            {"policies": ["baseline"]},
            {"policies": ["baseline", "baseline"]},
            {"policies": ["baseline", "unknown_policy"]},
            {"policies": ["baseline", "adaptive"], "sla_minutes": 0},
            {"policies": ["baseline", "adaptive"], "sla_minutes": float("inf")},
            {"policies": ["baseline", "adaptive"], "config": {"duration_minutes": 0}},
            {"policies": ["baseline", "adaptive"], "unexpected": True},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    ComparisonSubmissionRequest.model_validate(payload)

        valid = ComparisonSubmissionRequest()
        self.assertEqual(
            valid.policies,
            ["baseline", "fairness_aware", "adaptive", "joint_store_rider"],
        )

    def test_real_process_pool_comparison_lifecycle_and_results(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        try:
            accepted = submit_comparison(
                _comparison_request(["baseline", "fairness_aware", "adaptive", "joint_store_rider"]),
                manager,
            )
            self.assertEqual(accepted.status, "queued")

            _wait_for_comparison_status(manager, accepted.job_id, "completed")
            status_response = get_comparison_status(accepted.job_id, manager)
            self.assertEqual(status_response.status, "completed")
            self.assertEqual(
                status_response.policies,
                ["baseline", "fairness_aware", "adaptive", "joint_store_rider"],
            )

            results_response = get_comparison_results(accepted.job_id, manager)
            self.assertEqual(results_response.status, "completed")
            self.assertEqual(results_response.job_id, accepted.job_id)
            self.assertIn("demand_fingerprint", results_response.comparison)
            self.assertIn("results", results_response.comparison)
            self.assertIn("differences_vs_baseline", results_response.comparison)
            self.assertEqual(
                set(results_response.comparison["results"].keys()),
                {"baseline", "fairness_aware", "adaptive", "joint_store_rider"},
            )
        finally:
            manager.shutdown()

    def test_results_conflict_while_queued_or_running(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def blocking_compare(*args, **kwargs):
            del args, kwargs
            started.set()
            release.wait(timeout=5)
            return {"policies": ["baseline", "adaptive"], "results": {}}

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        try:
            with patch(
                "app.simulation_jobs.compare_dispatch_policies",
                side_effect=blocking_compare,
            ):
                accepted = submit_comparison(_comparison_request(), manager)
                self.assertTrue(started.wait(timeout=2))

                status_response = get_comparison_status(accepted.job_id, manager)
                self.assertIn(status_response.status, {"queued", "running"})

                with self.assertRaises(HTTPException) as ctx:
                    get_comparison_results(accepted.job_id, manager)
                self.assertEqual(ctx.exception.status_code, 409)

                release.set()
                _wait_for_comparison_status(manager, accepted.job_id, "completed")
                results = get_comparison_results(accepted.job_id, manager)
                self.assertEqual(results.status, "completed")
        finally:
            release.set()
            manager.shutdown()

    def test_unknown_job_id_returns_404(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        try:
            with self.assertRaises(HTTPException) as status_ctx:
                get_comparison_status("missing-id", manager)
            self.assertEqual(status_ctx.exception.status_code, 404)

            with self.assertRaises(HTTPException) as results_ctx:
                get_comparison_results("missing-id", manager)
            self.assertEqual(results_ctx.exception.status_code, 404)
        finally:
            manager.shutdown()

    def test_failed_comparison_job_returns_500_with_error(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        try:
            with patch(
                "app.simulation_jobs.compare_dispatch_policies",
                side_effect=RuntimeError("comparison boom"),
            ):
                accepted = submit_comparison(_comparison_request(), manager)
                _wait_for_comparison_status(manager, accepted.job_id, "failed")

                status_response = get_comparison_status(accepted.job_id, manager)
                self.assertEqual(status_response.status, "failed")
                self.assertIn("comparison boom", status_response.error or "")

                with self.assertRaises(HTTPException) as ctx:
                    get_comparison_results(accepted.job_id, manager)
                self.assertEqual(ctx.exception.status_code, 500)
        finally:
            manager.shutdown()

    def test_worker_capacity_is_shared_and_enforced(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def blocking_compare(*args, **kwargs):
            del args, kwargs
            started.set()
            release.wait(timeout=5)
            return {"policies": ["baseline", "adaptive"], "results": {}}

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=0,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        try:
            with patch(
                "app.simulation_jobs.compare_dispatch_policies",
                side_effect=blocking_compare,
            ):
                accepted = submit_comparison(_comparison_request(), manager)
                self.assertTrue(started.wait(timeout=2))

                with self.assertRaises(HTTPException) as comp_ctx:
                    submit_comparison(_comparison_request(), manager)
                self.assertEqual(comp_ctx.exception.status_code, 503)
                self.assertEqual(comp_ctx.exception.headers, {"Retry-After": "5"})

                with self.assertRaises(HTTPException) as sim_ctx:
                    submit_simulation(
                        SimulationSubmissionRequest(
                            config=SimulationConfigRequest(duration_minutes=1)
                        ),
                        manager,
                    )
                self.assertEqual(sim_ctx.exception.status_code, 503)

                release.set()
                _wait_for_comparison_status(manager, accepted.job_id, "completed")
        finally:
            release.set()
            manager.shutdown()
