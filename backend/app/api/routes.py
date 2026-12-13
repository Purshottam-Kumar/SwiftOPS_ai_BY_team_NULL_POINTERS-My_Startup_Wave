from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.benchmarking.kpis import compare_baseline_vs_swiftops
from app.config import SERVICE_NAME
from app.schemas.simulations import (
    ComparisonAcceptedResponse,
    ComparisonResultsResponse,
    ComparisonStatusResponse,
    ComparisonSubmissionRequest,
    DisruptionInjectionRequest,
    DisruptionInjectionResponse,
    PresetScenarioName,
    SimulationAcceptedResponse,
    SimulationResultsResponse,
    SimulationSnapshotsResponse,
    SimulationStatusResponse,
    SimulationSubmissionRequest,
)
from app.simulation_jobs import (
    SimulationJobManager,
    SimulationQueueFullError,
    SimulationSubmissionError,
)

router = APIRouter()


def get_simulation_job_manager(request: Request) -> SimulationJobManager:
    manager = getattr(request.app.state, "simulation_jobs", None)
    if not isinstance(manager, SimulationJobManager):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Simulation service is unavailable",
        )
    return manager


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME}


@router.post(
    "/simulations",
    response_model=SimulationAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_simulation(
    request: SimulationSubmissionRequest,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> SimulationAcceptedResponse:
    try:
        job = manager.submit(request)
    except SimulationQueueFullError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            headers={"Retry-After": "5"},
        ) from exc
    except SimulationSubmissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return SimulationAcceptedResponse(job_id=job.job_id, status="queued")


@router.get(
    "/simulations/{job_id}",
    response_model=SimulationStatusResponse,
)
def get_simulation_status(
    job_id: str,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> SimulationStatusResponse:
    job = manager.get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation job not found",
        )
    return SimulationStatusResponse(
        job_id=job.job_id,
        status=job.status,
        submitted_at=job.submitted_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        summary=job.summary if job.status == "completed" else None,
        repositioning=job.repositioning,
        error=job.error,
    )


@router.get(
    "/simulations/{job_id}/snapshots",
    response_model=SimulationSnapshotsResponse,
)
def get_simulation_snapshots(
    job_id: str,
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> SimulationSnapshotsResponse:
    job = manager.get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation job not found",
        )
    page = manager.get_snapshot_page(job_id, after_sequence)
    return SimulationSnapshotsResponse(
        job_id=job.job_id,
        status=job.status,
        snapshots=list(page.snapshots),
        next_sequence=page.next_sequence,
        oldest_available_sequence=page.oldest_available_sequence,
        evicted_through_sequence=page.evicted_through_sequence,
        retention_gap=page.retention_gap,
    )


@router.get(
    "/simulations/{job_id}/results",
    response_model=SimulationResultsResponse,
)
def get_simulation_results(
    job_id: str,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> SimulationResultsResponse:
    job = manager.get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation job not found",
        )
    if job.status in {"queued", "running"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "status": job.status,
                "message": "Simulation results are not ready",
            },
        )
    if job.status == "failed":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"status": "failed", "error": job.error},
        )
    if job.result is None or job.metrics is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Completed simulation result is unavailable",
        )
    return SimulationResultsResponse(
        job_id=job.job_id,
        status="completed",
        result=job.result,
        metrics=job.metrics,
    )


@router.post(
    "/simulations/{job_id}/inject",
    response_model=DisruptionInjectionResponse,
)
def inject_simulation_disruption(
    job_id: str,
    request: DisruptionInjectionRequest,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> DisruptionInjectionResponse:
    try:
        outcome = manager.inject_disruption(job_id, request)
    except SimulationSubmissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if outcome is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation job not found",
        )
    return DisruptionInjectionResponse(**outcome)


@router.get("/benchmarks/compare")
def compare_preset_benchmark(
    scenario: PresetScenarioName = Query("A"),
    seed: int = Query(42),
) -> dict[str, object]:
    """Run lockstep Baseline vs SwiftOps comparison on Scenario A-D."""
    return compare_baseline_vs_swiftops(
        scenario,
        seed=seed,
        engine_name="swiftops",
        persist_db_path=None,
    )


@router.post(
    "/comparisons",
    response_model=ComparisonAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_comparison(
    request: ComparisonSubmissionRequest,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> ComparisonAcceptedResponse:
    try:
        job = manager.submit_comparison(request)
    except SimulationQueueFullError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            headers={"Retry-After": "5"},
        ) from exc
    except SimulationSubmissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return ComparisonAcceptedResponse(job_id=job.job_id, status="queued")


@router.get(
    "/comparisons/{job_id}",
    response_model=ComparisonStatusResponse,
)
def get_comparison_status(
    job_id: str,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> ComparisonStatusResponse:
    job = manager.get_comparison(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comparison job not found",
        )
    return ComparisonStatusResponse(
        job_id=job.job_id,
        status=job.status,
        submitted_at=job.submitted_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        policies=list(job.policies),
        error=job.error,
    )


@router.get(
    "/comparisons/{job_id}/results",
    response_model=ComparisonResultsResponse,
)
def get_comparison_results(
    job_id: str,
    manager: SimulationJobManager = Depends(get_simulation_job_manager),
) -> ComparisonResultsResponse:
    job = manager.get_comparison(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comparison job not found",
        )
    if job.status in {"queued", "running"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "status": job.status,
                "message": "Comparison results are not ready",
            },
        )
    if job.status == "failed":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"status": "failed", "error": job.error},
        )
    if job.comparison is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Completed comparison result is unavailable",
        )
    return ComparisonResultsResponse(
        job_id=job.job_id,
        status="completed",
        comparison=job.comparison,
    )
