import asyncio
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.benchmarking.runner import _collect_metrics
from app.api.routes import (
    get_simulation_results,
    get_simulation_snapshots,
    get_simulation_status,
    health,
    submit_simulation,
)
from app.main import app, lifespan
from app.schemas.simulations import (
    SimulationConfigRequest,
    SimulationSubmissionRequest,
)
from app.simulation_jobs import (
    SimulationJobManager,
    SimulationSubmissionError,
)


def _request() -> SimulationSubmissionRequest:
    return SimulationSubmissionRequest(
        config=SimulationConfigRequest(
            duration_minutes=1,
            seed=7,
            arrival_rate_per_hour=0,
        )
    )


def _disruption_request() -> SimulationSubmissionRequest:
    return SimulationSubmissionRequest.model_validate(
        {
            "config": {
                "duration_minutes": 10,
                "seed": 23,
                "arrival_rate_per_hour": 0,
            },
            "snapshot_interval_minutes": 1,
            "rider_disruption": {
                "enabled": True,
                "affected_fleet_percentage": 20,
                "start_time_minutes": 2,
                "duration_minutes": 2,
            },
        }
    )


def _wait_for_status(
    manager: SimulationJobManager,
    job_id: str,
    expected_status: str,
    timeout_seconds: float = 10,
):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        job = manager.get_job(job_id)
        if job is not None and job.status == expected_status:
            return job
        time.sleep(0.01)
    raise AssertionError(f"Job {job_id} did not reach {expected_status}")


class SimulationApiTests(unittest.TestCase):
    def test_request_validation_and_joint_policy_pair(self) -> None:
        invalid_requests = (
            {"config": {"duration_minutes": 0}},
            {"config": {"arrival_rate_per_hour": -1}},
            {"config": {"pickers_per_store": 0}},
            {"config": {"rider_speed_kmph": float("inf")}},
            {"dispatch_policy": "unknown"},
            {"store_selection_policy": "unknown"},
            {"dispatch_policy": "joint_store_rider"},
            {"store_selection_policy": "joint_store_rider"},
            {"unexpected": True},
        )
        for payload in invalid_requests:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    SimulationSubmissionRequest.model_validate(payload)

        valid_joint_request = SimulationSubmissionRequest(
            dispatch_policy="joint_store_rider",
            store_selection_policy="joint_store_rider",
        )
        self.assertEqual(
            valid_joint_request.dispatch_policy,
            "joint_store_rider",
        )

    def test_rider_disruption_request_validation(self) -> None:
        invalid_disruptions = (
            {"enabled": "true"},
            {"enabled": True, "affected_fleet_percentage": 10},
            {"enabled": True, "affected_fleet_percentage": 20.5},
            {"enabled": True, "affected_fleet_percentage": float("inf")},
            {"enabled": True, "start_time_minutes": -1},
            {"enabled": True, "start_time_minutes": float("nan")},
            {"enabled": True, "duration_minutes": 0},
            {"enabled": True, "duration_minutes": float("inf")},
            {
                "enabled": True,
                "start_time_minutes": 8,
                "duration_minutes": 2,
            },
            {
                "enabled": True,
                "start_time_minutes": 9,
                "duration_minutes": 2,
            },
        )
        for disruption in invalid_disruptions:
            with self.subTest(disruption=disruption):
                with self.assertRaises(ValidationError):
                    SimulationSubmissionRequest.model_validate(
                        {
                            "config": {"duration_minutes": 10},
                            "rider_disruption": disruption,
                        }
                    )

        omitted = SimulationSubmissionRequest.model_validate({})
        disabled = SimulationSubmissionRequest.model_validate(
            {"rider_disruption": {"enabled": False}}
        )
        self.assertIsNone(omitted.rider_disruption)
        self.assertFalse(disabled.rider_disruption.enabled)

    def test_snapshot_interval_and_capture_count_are_validated(self) -> None:
        for interval in (0, -1, float("inf")):
            with self.subTest(interval=interval):
                with self.assertRaises(ValidationError):
                    SimulationSubmissionRequest.model_validate(
                        {"snapshot_interval_minutes": interval}
                    )

        with self.assertRaises(ValidationError):
            SimulationSubmissionRequest.model_validate(
                {
                    "config": {"duration_minutes": 240},
                    "snapshot_interval_minutes": 0.01,
                }
            )

    def test_real_process_pool_job_lifecycle_and_results(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        self.addCleanup(manager.shutdown)

        accepted = submit_simulation(_request(), manager)
        self.assertEqual(accepted.status, "queued")
        self.assertEqual(len(accepted.job_id), 32)

        completed = _wait_for_status(manager, accepted.job_id, "completed")
        status_response = get_simulation_status(accepted.job_id, manager)
        self.assertEqual(status_response.status, "completed")
        self.assertEqual(status_response.summary, completed.summary)
        self.assertIsNotNone(status_response.completed_at)

        results = get_simulation_results(accepted.job_id, manager)
        self.assertEqual(results.status, "completed")
        self.assertEqual(results.result["seed"], 7)
        self.assertEqual(results.metrics["generated_orders"], 0)
        self.assertIn("dispatch", results.result)
        self.assertNotIn("rider_availability", results.result)
        snapshot_page = get_simulation_snapshots(
            accepted.job_id,
            manager=manager,
        )
        self.assertEqual(snapshot_page.status, "completed")
        self.assertEqual(
            [snapshot.sequence for snapshot in snapshot_page.snapshots],
            [1, 2],
        )
        self.assertEqual(snapshot_page.next_sequence, 3)
        self.assertFalse(snapshot_page.retention_gap)
        self.assertTrue(
            all(
                not rider.outage_active
                and not rider.return_pending
                and rider.scheduled_return_time_minutes is None
                for frame in snapshot_page.snapshots
                for rider in frame.riders
            )
        )
        json.dumps(snapshot_page.model_dump(mode="json"))

    def test_disruption_reaches_process_worker_and_is_in_final_results(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        self.addCleanup(manager.shutdown)
        request = _disruption_request()

        first = submit_simulation(request, manager)
        _wait_for_status(manager, first.job_id, "completed")
        first_results = get_simulation_results(first.job_id, manager).result

        second = submit_simulation(request, manager)
        _wait_for_status(manager, second.job_id, "completed")
        second_results = get_simulation_results(second.job_id, manager).result

        first_availability = first_results["rider_availability"]
        second_availability = second_results["rider_availability"]
        self.assertEqual(
            first_availability["resolved_rider_ids"],
            second_availability["resolved_rider_ids"],
        )
        self.assertEqual(
            first_availability["schedule"],
            second_availability["schedule"],
        )
        self.assertEqual(len(first_availability["resolved_rider_ids"]), 6)
        self.assertEqual(
            first_availability["affected_fleet_percentage"],
            20,
        )
        self.assertTrue(
            any(
                transition["event"] == "became_unavailable"
                for transition in first_availability["transitions"]
            )
        )
        self.assertTrue(
            any(
                transition["event"] == "returned_to_available_fleet"
                for transition in first_availability["transitions"]
            )
        )
        self.assertEqual(first_results["seed"], 23)

    def test_disruption_outage_states_are_present_in_snapshot_pages(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        self.addCleanup(manager.shutdown)
        accepted = submit_simulation(_disruption_request(), manager)
        _wait_for_status(manager, accepted.job_id, "completed")

        page = get_simulation_snapshots(accepted.job_id, manager=manager)
        at_start = next(
            frame for frame in page.snapshots
            if frame.simulation_time_minutes == 2
        )
        at_return = next(
            frame for frame in page.snapshots
            if frame.simulation_time_minutes == 4
        )
        disrupted_ids = set(
            get_simulation_results(accepted.job_id, manager)
            .result["rider_availability"]["resolved_rider_ids"]
        )
        start_riders = {
            rider.id: rider for rider in at_start.riders
            if rider.id in disrupted_ids
        }
        returned_riders = {
            rider.id: rider for rider in at_return.riders
            if rider.id in disrupted_ids
        }
        self.assertEqual(len(start_riders), 6)
        self.assertTrue(
            all(
                not rider.available
                and rider.outage_active
                and not rider.return_pending
                and rider.scheduled_return_time_minutes == 4
                for rider in start_riders.values()
            )
        )
        self.assertTrue(
            all(
                rider.available
                and not rider.outage_active
                and not rider.return_pending
                and rider.scheduled_return_time_minutes is None
                for rider in returned_riders.values()
            )
        )

    def test_snapshot_cursor_and_per_job_retention_report_gaps(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            max_snapshot_frames=2,
            max_total_snapshot_frames=10,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        request = SimulationSubmissionRequest(
            config=SimulationConfigRequest(
                duration_minutes=2,
                seed=11,
                arrival_rate_per_hour=0,
            ),
            snapshot_interval_minutes=0.5,
        )
        accepted = submit_simulation(request, manager)
        _wait_for_status(manager, accepted.job_id, "completed")

        initial_page = get_simulation_snapshots(
            accepted.job_id,
            after_sequence=0,
            manager=manager,
        )
        self.assertEqual(
            [snapshot.sequence for snapshot in initial_page.snapshots],
            [4, 5],
        )
        self.assertEqual(initial_page.next_sequence, 6)
        self.assertEqual(initial_page.oldest_available_sequence, 4)
        self.assertEqual(initial_page.evicted_through_sequence, 3)
        self.assertTrue(initial_page.retention_gap)

        current_page = get_simulation_snapshots(
            accepted.job_id,
            after_sequence=4,
            manager=manager,
        )
        self.assertEqual(
            [snapshot.sequence for snapshot in current_page.snapshots],
            [5],
        )
        self.assertFalse(current_page.retention_gap)

        with self.assertRaises(ValueError):
            manager.get_snapshot_page(accepted.job_id, after_sequence=-1)

    def test_global_snapshot_retention_is_bounded_across_jobs(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            max_snapshot_frames=10,
            max_total_snapshot_frames=3,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        request = SimulationSubmissionRequest(
            config=SimulationConfigRequest(
                duration_minutes=3,
                arrival_rate_per_hour=0,
            ),
            snapshot_interval_minutes=1,
        )

        first = submit_simulation(request, manager)
        _wait_for_status(manager, first.job_id, "completed")
        second = submit_simulation(request, manager)
        _wait_for_status(manager, second.job_id, "completed")

        first_page = get_simulation_snapshots(first.job_id, manager=manager)
        self.assertEqual(first_page.snapshots, [])
        self.assertEqual(first_page.next_sequence, 5)
        self.assertEqual(first_page.evicted_through_sequence, 4)
        self.assertTrue(first_page.retention_gap)

        second_page = get_simulation_snapshots(second.job_id, manager=manager)
        self.assertEqual(
            [snapshot.sequence for snapshot in second_page.snapshots],
            [2, 3, 4],
        )
        self.assertEqual(second_page.evicted_through_sequence, 1)

    def test_process_pool_snapshot_frames_are_available_at_completion(self) -> None:
        manager = SimulationJobManager(max_workers=1, max_queued_jobs=1)
        self.addCleanup(manager.shutdown)
        request = SimulationSubmissionRequest(
            config=SimulationConfigRequest(
                duration_minutes=2,
                seed=17,
                arrival_rate_per_hour=0,
            ),
            snapshot_interval_minutes=0.5,
        )
        accepted = submit_simulation(request, manager)
        _wait_for_status(manager, accepted.job_id, "completed")

        page = get_simulation_snapshots(
            accepted.job_id,
            manager=manager,
        )
        self.assertEqual(
            [snapshot.sequence for snapshot in page.snapshots],
            [1, 2, 3, 4, 5],
        )
        self.assertEqual(
            [snapshot.simulation_time_minutes for snapshot in page.snapshots],
            [0, 0.5, 1, 1.5, 2],
        )
        self.assertTrue(all(snapshot.riders for snapshot in page.snapshots))
        json.dumps(page.model_dump(mode="json"))

        later_page = get_simulation_snapshots(
            accepted.job_id,
            after_sequence=2,
            manager=manager,
        )
        self.assertEqual(
            [snapshot.sequence for snapshot in later_page.snapshots],
            [3, 4, 5],
        )

    def test_snapshot_frames_can_be_retrieved_while_worker_is_running(self) -> None:
        entered_metrics = threading.Event()
        release_metrics = threading.Event()

        def wait_before_collecting_metrics(*args):
            entered_metrics.set()
            if not release_metrics.wait(timeout=5):
                raise TimeoutError("Test execution was not released")
            return _collect_metrics(*args)

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        self.addCleanup(release_metrics.set)
        with patch(
            "app.simulation_jobs._collect_metrics",
            side_effect=wait_before_collecting_metrics,
        ):
            accepted = submit_simulation(
                SimulationSubmissionRequest(
                    config=SimulationConfigRequest(
                        duration_minutes=2,
                        arrival_rate_per_hour=0,
                    ),
                    snapshot_interval_minutes=1,
                ),
                manager,
            )
            self.assertTrue(entered_metrics.wait(timeout=5))
            try:
                page = get_simulation_snapshots(
                    accepted.job_id,
                    manager=manager,
                )
                self.assertEqual(page.status, "running")
                self.assertEqual(
                    [snapshot.sequence for snapshot in page.snapshots],
                    [1, 2, 3],
                )
            finally:
                release_metrics.set()
            _wait_for_status(manager, accepted.job_id, "completed")

    def test_failed_worker_preserves_published_snapshots(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        with patch(
            "app.simulation_jobs._collect_metrics",
            side_effect=RuntimeError("controlled metrics failure"),
        ):
            accepted = submit_simulation(
                SimulationSubmissionRequest(
                    config=SimulationConfigRequest(
                        duration_minutes=2,
                        arrival_rate_per_hour=0,
                    ),
                    snapshot_interval_minutes=1,
                ),
                manager,
            )
            failed = _wait_for_status(manager, accepted.job_id, "failed")

        self.assertIn("controlled metrics failure", failed.error)
        page = get_simulation_snapshots(
            accepted.job_id,
            manager=manager,
        )
        self.assertEqual(page.status, "failed")
        self.assertEqual(
            [snapshot.sequence for snapshot in page.snapshots],
            [1, 2, 3],
        )

    def test_unknown_job_id_returns_404(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)

        for handler in (
            lambda: get_simulation_status("missing", manager),
            lambda: get_simulation_results("missing", manager),
            lambda: get_simulation_snapshots("missing", manager=manager),
        ):
            with self.assertRaises(HTTPException) as raised:
                handler()
            self.assertEqual(raised.exception.status_code, 404)

    def test_results_are_conflict_while_job_is_running(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def blocked_execution(execution):
            del execution
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError("Test execution was not released")
            return {
                "summary": {"generated_orders": 0},
                "result": {"orders": []},
                "metrics": {"generated_orders": 0},
            }

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        with patch(
            "app.simulation_jobs._execute_simulation",
            side_effect=blocked_execution,
        ):
            accepted = submit_simulation(_request(), manager)
            self.assertTrue(entered.wait(timeout=5))
            status_response = get_simulation_status(accepted.job_id, manager)
            self.assertEqual(status_response.status, "running")
            with self.assertRaises(HTTPException) as raised:
                get_simulation_results(accepted.job_id, manager)
            self.assertEqual(raised.exception.status_code, 409)
            release.set()
            self.assertEqual(
                _wait_for_status(manager, accepted.job_id, "completed").status,
                "completed",
            )

    def test_failed_simulation_is_reported_in_status_and_results(self) -> None:
        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=1,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        with patch(
            "app.simulation_jobs._execute_simulation",
            side_effect=RuntimeError("controlled simulation failure"),
        ):
            accepted = submit_simulation(_request(), manager)
            failed = _wait_for_status(manager, accepted.job_id, "failed")

        status_response = get_simulation_status(accepted.job_id, manager)
        self.assertEqual(status_response.status, "failed")
        self.assertIn("controlled simulation failure", failed.error)
        with self.assertRaises(HTTPException) as raised:
            get_simulation_results(accepted.job_id, manager)
        self.assertEqual(raised.exception.status_code, 500)

    def test_submission_is_rejected_when_bounded_capacity_is_full(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def blocked_execution(execution):
            del execution
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError("Test execution was not released")
            return {
                "summary": {},
                "result": {},
                "metrics": {},
            }

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=0,
            executor=ThreadPoolExecutor(max_workers=1),
        )
        self.addCleanup(manager.shutdown)
        with patch(
            "app.simulation_jobs._execute_simulation",
            side_effect=blocked_execution,
        ):
            submit_simulation(_request(), manager)
            self.assertTrue(entered.wait(timeout=5))
            with self.assertRaises(HTTPException) as raised:
                submit_simulation(_request(), manager)
            self.assertEqual(raised.exception.status_code, 503)
            release.set()

    def test_executor_submission_failure_returns_503(self) -> None:
        class FailingExecutor:
            def submit(self, *args, **kwargs):
                del args, kwargs
                raise RuntimeError("executor unavailable")

            def shutdown(self, *, wait=True, cancel_futures=False):
                del wait, cancel_futures
                return None

        manager = SimulationJobManager(
            max_workers=1,
            max_queued_jobs=0,
            executor=FailingExecutor(),
        )
        self.addCleanup(manager.shutdown)

        with self.assertRaises(HTTPException) as raised:
            submit_simulation(_request(), manager)
        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("executor unavailable", raised.exception.detail)

    def test_health_route_remains_available(self) -> None:
        self.assertEqual(
            health(),
            {"status": "ok", "service": "SwiftOps AI"},
        )

    def test_snapshot_cursor_is_non_negative_in_openapi(self) -> None:
        parameters = app.openapi()["paths"][
            "/api/simulations/{job_id}/snapshots"
        ]["get"]["parameters"]
        cursor = next(
            parameter
            for parameter in parameters
            if parameter["name"] == "after_sequence"
        )

        self.assertEqual(cursor["in"], "query")
        self.assertEqual(cursor["schema"]["minimum"], 0)
        self.assertEqual(cursor["schema"]["default"], 0)

    def test_application_lifespan_starts_and_shuts_down_executor(self) -> None:
        async def run_lifespan():
            async with lifespan(app):
                manager = app.state.simulation_jobs
                self.assertIsInstance(manager, SimulationJobManager)
                return manager

        manager = asyncio.run(run_lifespan())
        with self.assertRaises(SimulationSubmissionError):
            manager.submit(_request())


if __name__ == "__main__":
    unittest.main()
